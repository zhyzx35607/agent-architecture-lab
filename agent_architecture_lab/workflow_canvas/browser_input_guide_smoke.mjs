import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm, rmdir } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("../..", import.meta.url));
const baseUrl = process.argv[2];
if (!baseUrl) throw new Error("用法：node browser_input_guide_smoke.mjs 工作流工作台URL");

async function findBrowser() {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  const roots = [process.env.PLAYWRIGHT_BROWSERS_PATH, join(home, ".cache", "ms-playwright")].filter(Boolean);
  const candidates = [process.env.CHROME_BIN, "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"];
  for (const root of [...new Set(roots)]) {
    for (const install of await readdir(root, { withFileTypes: true }).catch(() => [])) {
      if (install.isDirectory() && install.name.startsWith("chromium-")) {
        candidates.push(join(root, install.name, "chrome-linux64", "chrome"));
        candidates.push(join(root, install.name, "chrome-linux", "chrome"));
        candidates.push(join(root, install.name, "chrome-win", "chrome.exe"));
        candidates.push(join(root, install.name, "chrome-win64", "chrome.exe"));
      }
    }
  }
  for (const candidate of candidates.filter(Boolean)) {
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error("未找到 Chromium，请检查 PLAYWRIGHT_BROWSERS_PATH 和 CHROME_BIN");
}

let browser;
const sockets = new Set();
const verifyRoot = join(workspace, ".verify-temp");
await mkdir(verifyRoot, { recursive: true });
const profile = await mkdtemp(join(verifyRoot, "p"));

async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (browser && (browser.exitCode !== null || browser.signalCode !== null)) {
      throw new Error(`Chromium 在${description}前退出`);
    }
    try {
      const result = await read();
      if (result) return result;
    } catch (error) {
      if (!/^(Uncaught\b|Execution context was destroyed|Cannot find context|Inspected target navigated)/i.test(error.message)) {
        throw error;
      }
    }
    await delay(100);
  }
  throw new Error(`等待超时：${description}`);
}

try {
  browser = spawn(await findBrowser(), [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
    `--user-data-dir=${profile}`, "about:blank",
  ], { cwd: profile, stdio: ["ignore", "ignore", "inherit"],
    env: { ...process.env, TMPDIR: ".", TEMP: ".", TMP: "." } });

  const activePortFile = join(profile, "DevToolsActivePort");
  const port = await waitFor(async () => {
    try { return (await readFile(activePortFile, "utf8")).split("\n")[0]; } catch { return ""; }
  }, "Chromium DevTools 启动", 30000);
  const debugUrl = `http://127.0.0.1:${port}`;
  const pageUrl = new URL("/canvas", baseUrl).href;
  const response = await fetch(`${debugUrl}/json/new?${encodeURIComponent(pageUrl)}`, { method: "PUT" });
  if (!response.ok) throw new Error(`无法创建浏览器页面：${response.status}`);
  const target = await response.json();
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  sockets.add(socket);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  let nextId = 0;
  const pending = new Map();
  socket.addEventListener("message", event => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const request = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) request.reject(new Error(message.error.message));
    else request.resolve(message.result);
  });
  function command(method, params = {}) {
    const id = ++nextId;
    socket.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
  }
  async function evaluate(expression) {
    const response = await command("Runtime.evaluate", {
      expression, awaitPromise: true, returnByValue: true, userGesture: true,
    });
    if (response.exceptionDetails) throw new Error(response.exceptionDetails.text);
    return response.result.value;
  }

  await command("Page.enable");
  await command("Runtime.enable");
  await waitFor(() => evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#loadListIterationSample"))`), "打开工作流画布", 30000);
  await evaluate(`document.querySelector("#loadListIterationSample").click()`);
  await waitFor(() => evaluate(`document.querySelectorAll("#workflowParameterFields textarea").length === 2`), "加载含名单输入的示例");

  const workflowName = "输入提示浏览器烟测";
  const description = "每行填写一位需要登记的姓名，工作流会逐项生成回执。";
  const example = "林晓\n周宁";
  await evaluate(`(() => {
    const setValue = (selector, value) => {
      const control = document.querySelector(selector);
      control.value = value;
      control.dispatchEvent(new Event("input", {bubbles:true}));
      control.dispatchEvent(new Event("change", {bubbles:true}));
    };
    const fields = [...document.querySelectorAll("#workflowParameterFields label")];
    const controlFor = suffix => fields.find(label => label.textContent.includes("names · " + suffix)).querySelector("textarea");
    const update = (control, value) => {
      control.value = value;
      control.dispatchEvent(new Event("input", {bubbles:true}));
      control.dispatchEvent(new Event("change", {bubbles:true}));
    };
    update(controlFor("用途说明"), ${JSON.stringify(description)});
    update(controlFor("填写示例"), ${JSON.stringify(example)});
    setValue("#workflowName", ${JSON.stringify(workflowName)});
    document.querySelector("#saveCanvasWorkflow").click();
  })()`);
  await waitFor(() => evaluate(`document.querySelector("#notice")?.textContent.includes("已保存工作流")`), "保存含输入提示的工作流");

  await command("Page.navigate", { url: pageUrl });
  await waitFor(() => evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#savedCanvasWorkflows"))`), "重新打开工作流画布", 30000);
  await waitFor(() => evaluate(`[...document.querySelectorAll("#savedCanvasWorkflows option")].some(option => option.value === ${JSON.stringify(workflowName)})`), "等待已保存工作流出现在列表");
  await evaluate(`(() => {
    document.querySelector("#savedCanvasWorkflows").value = ${JSON.stringify(workflowName)};
    document.querySelector("#openSavedCanvasWorkflow").click();
  })()`);
  const persisted = await waitFor(() => evaluate(`(() => {
    const fields = [...document.querySelectorAll("#workflowParameterFields label")];
    const read = suffix => fields.find(label => label.textContent.includes("names · " + suffix))?.querySelector("textarea")?.value;
    const description = read("用途说明");
    const example = read("填写示例");
    return description && example ? {description, example} : null;
  })()`), "重开工作流并恢复输入提示");
  if (persisted.description !== description || persisted.example !== example) {
    throw new Error(`工作流重开后的提示不一致：${JSON.stringify(persisted)}`);
  }

  const formUrl = await evaluate(`(() => {
    const link = document.querySelector("#openCanvasForm");
    if (link.hidden || !link.href) return "";
    link.target = "_self";
    link.click();
    return link.href;
  })()`);
  if (!formUrl) throw new Error("已保存工作流没有打开运行表单的入口");
  await waitFor(() => evaluate(`location.pathname.startsWith("/forms/") && Boolean(document.querySelector("#run-form"))`), "打开实际运行表单", 20000);
  const formHints = await waitFor(() => evaluate(`(() => {
    const input = document.querySelector("textarea[name='names']");
    if (!input) return null;
    const label = input.closest("label");
    return label?.textContent.includes(${JSON.stringify(description)}) && label.textContent.includes("填写示例：" + ${JSON.stringify(example)})
      ? label.textContent : null;
  })()`), "表单展示说明与填写示例");

  await evaluate(`(() => {
    const input = document.querySelector("textarea[name='names']");
    input.value = ${JSON.stringify(example)};
    input.dispatchEvent(new Event("input", {bubbles:true}));
    document.querySelector("#run-form button[type='submit']").click();
  })()`);
  const result = await waitFor(() => evaluate(`(() => {
    if (!location.pathname.startsWith("/runs/") || !document.body.innerText.includes("已完成")) return null;
    const steps = [...document.querySelectorAll("#content details.timeline-node")];
    if (!steps.length) return null;
    steps.forEach(step => { step.open = true; });
    const text = document.body.innerText;
    return text.includes("林晓") && text.includes("周宁") && text.includes("已收到") ? text : null;
  })()`), "按提示填写并成功运行名单工作流", 30000);
  if (!result.includes("林晓") || !result.includes("周宁") || !result.includes("已收到")) {
    throw new Error(`工作流结果没有包含预期回执：${result}`);
  }
  process.stdout.write(`${JSON.stringify({workflowName, description, example, formHints, result: result.slice(0, 500)})}\n`);
} finally {
  for (const socket of sockets) socket.close();
  if (browser) {
    browser.kill("SIGTERM");
    await new Promise(resolve => {
      if (browser.exitCode !== null || browser.signalCode !== null) resolve();
      else browser.once("exit", resolve);
    });
  }
  await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  await rmdir(verifyRoot).catch(() => {});
}
