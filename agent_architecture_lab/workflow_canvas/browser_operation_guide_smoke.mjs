import { spawn } from "node:child_process";
import { once } from "node:events";
import { access, mkdir, mkdtemp, readFile, readdir, rm, rmdir } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("../..", import.meta.url));
const baseUrl = process.argv[2];
if (!baseUrl) throw new Error("用法：node browser_operation_guide_smoke.mjs 工作流工作台URL");

async function findBrowser() {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  const roots = [process.env.PLAYWRIGHT_BROWSERS_PATH, join(home, ".cache", "ms-playwright")].filter(Boolean);
  const candidates = [process.env.CHROME_BIN, "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"];
  for (const root of [...new Set(roots)]) {
    for (const install of await readdir(root, { withFileTypes: true }).catch(() => [])) {
      if (!install.isDirectory() || !install.name.startsWith("chromium-")) continue;
      candidates.push(join(root, install.name.replace("chromium-", "chromium_headless_shell-"), "chrome-headless-shell-linux64", "chrome-headless-shell"));
      candidates.push(join(root, install.name, "chrome-linux64", "chrome"));
      candidates.push(join(root, install.name, "chrome-linux", "chrome"));
      candidates.push(join(root, install.name, "chrome-win", "chrome.exe"));
      candidates.push(join(root, install.name, "chrome-win64", "chrome.exe"));
    }
  }
  for (const candidate of candidates.filter(Boolean)) {
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error("未找到 Chromium，请检查 PLAYWRIGHT_BROWSERS_PATH 和 CHROME_BIN");
}

let browser;
let browserStderr = "";
let socket;
// Keep Chromium's profile path below Linux's Unix-socket path limit.
const verifyRoot = join(workspace, ".verify-temp");
await mkdir(verifyRoot, { recursive: true });
const profile = await mkdtemp(join(verifyRoot, "op-"));

async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (browser && (browser.exitCode !== null || browser.signalCode !== null)) {
      throw new Error(`Chromium 在${description}前退出${browserStderr ? `：${browserStderr.trim()}` : ""}`);
    }
    try {
      const result = await read();
      if (result) return result;
    } catch (error) {
      if (!/^(Uncaught\b|Execution context was destroyed|Cannot find context|Inspected target navigated)/i.test(error.message)) throw error;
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
  ], {
    cwd: profile,
    stdio: ["ignore", "ignore", "pipe"],
    env: {
      ...process.env,
      HOME: profile,
      USERPROFILE: profile,
      TMPDIR: ".",
      TEMP: ".",
      TMP: ".",
    },
  });
  browser.stderr.setEncoding("utf8");
  browser.stderr.on("data", chunk => { browserStderr += chunk; });

  const activePortFile = join(profile, "DevToolsActivePort");
  const port = await waitFor(async () => {
    try { return (await readFile(activePortFile, "utf8")).split("\n")[0]; } catch { return ""; }
  }, "Chromium DevTools 启动", 30000);
  const debugUrl = `http://127.0.0.1:${port}`;
  const pageUrl = new URL("/canvas", baseUrl).href;
  const target = await waitFor(async () => {
    try {
      const response = await fetch(`${debugUrl}/json/new?${encodeURIComponent(pageUrl)}`, { method: "PUT" });
      return response.ok ? await response.json() : null;
    } catch { return null; }
  }, "创建画布页面", 10000);

  socket = new WebSocket(target.webSocketDebuggerUrl);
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
    const response = await command("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true });
    if (response.exceptionDetails) throw new Error(response.exceptionDetails.text);
    return response.result.value;
  }
  async function setValue(selector, value) {
    await evaluate(`(() => {
      const field = document.querySelector(${JSON.stringify(selector)});
      if (!field) throw new Error('找不到输入项：' + ${JSON.stringify(selector)});
      field.value = ${JSON.stringify(value)};
      field.dispatchEvent(new Event('input', {bubbles:true}));
      field.dispatchEvent(new Event('change', {bubbles:true}));
    })()`);
  }

  await command("Page.enable");
  await command("Runtime.enable");
  await waitFor(() => evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#loadListIterationSample"))`), "打开工作流画布", 30000);

  const workflowName = "步骤说明浏览器烟测";
  const guidance = {
    operation_note: "烟测操作说明：核对每位成员的登记信息并生成回执。",
    preparation: "烟测准备事项：准备完整姓名名单，每行填写一位成员。",
    expected_result: "烟测预期结果：每位成员都收到一条按原顺序编号的回执。",
  };
  await evaluate(`document.querySelector("#loadListIterationSample").click()`);
  const stepId = await waitFor(() => evaluate(`(() => {
    const summary = document.querySelector("#runSummary")?.innerText || "";
    const node = document.querySelector("#canvas .node.kind-list_iteration");
    return summary.includes("已加载名单循环示例") && node ? node.dataset.id : "";
  })()`), "加载免密钥名单示例");
  await evaluate(`(() => {
    const node = [...document.querySelectorAll("#canvas .node")].find(item => item.dataset.id === ${JSON.stringify(stepId)});
    if (!node) throw new Error("找不到要编辑的工作流步骤");
    node.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
  })()`);
  await waitFor(() => evaluate(`Boolean(document.querySelector("#field-operation_note") && document.querySelector("#field-preparation") && document.querySelector("#field-expected_result"))`), "打开步骤说明编辑器");
  await setValue("#workflowName", workflowName);
  await setValue("#field-operation_note", guidance.operation_note);
  await setValue("#field-preparation", guidance.preparation);
  await setValue("#field-expected_result", guidance.expected_result);
  await evaluate(`document.querySelector("#saveCanvasWorkflow").click()`);
  await waitFor(() => evaluate(`document.querySelector("#notice")?.textContent.includes("已保存工作流")`), "保存步骤说明");
  const savedWorkflow = await waitFor(() => evaluate(`(async () => {
    const response = await fetch("/api/canvas/workflows/" + encodeURIComponent(${JSON.stringify(workflowName)}));
    return response.ok ? await response.json() : null;
  })()`), "读取刚保存的工作流");
  const savedStep = savedWorkflow.nodes?.find(node => node.id === stepId);
  if (savedWorkflow.name !== workflowName || !savedStep || savedStep.type !== "list_iteration") {
    throw new Error(`刚保存的工作流中找不到名单循环步骤 ${stepId}`);
  }
  const savedGuidance = {
    operation_note: savedStep.operation_note || "",
    preparation: savedStep.preparation || "",
    expected_result: savedStep.expected_result || "",
  };
  if (JSON.stringify(savedGuidance) !== JSON.stringify(guidance)) {
    throw new Error(`保存后的步骤说明不一致：${JSON.stringify(savedGuidance)}`);
  }
  const savedNodeIdentity = savedWorkflow.nodes.map(({id, type}) => ({id, type}));

  await command("Page.navigate", { url: pageUrl });
  await waitFor(() => evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#savedCanvasWorkflows"))`), "重开工作流画布", 30000);
  await waitFor(() => evaluate(`[...document.querySelectorAll("#savedCanvasWorkflows option")].some(option => option.value === ${JSON.stringify(workflowName)})`), "恢复已保存工作流");
  await evaluate(`(() => {
    const select = document.querySelector("#savedCanvasWorkflows");
    const option = [...select.options].find(item => item.value === ${JSON.stringify(workflowName)});
    if (!option) throw new Error("已保存工作流不在选择列表中");
    select.value = ${JSON.stringify(workflowName)};
    select.dispatchEvent(new Event("change", {bubbles:true}));
    if (select.value !== ${JSON.stringify(workflowName)}) throw new Error("没有选中刚保存的工作流");
    document.querySelector("#openSavedCanvasWorkflow").click();
  })()`);
  const reopenedNodeIdentity = await waitFor(() => evaluate(`(() => {
    const expectedName = ${JSON.stringify(workflowName)};
    const summary = document.querySelector("#runSummary")?.innerText || "";
    const notice = document.querySelector("#notice")?.textContent || "";
    if (document.querySelector("#workflowName")?.value !== expectedName
      || !summary.includes("已打开工作流") || !notice.includes("已打开工作流")) return null;
    return [...document.querySelectorAll("#canvas .node")].map(item => ({
      id: item.dataset.id,
      type: [...item.classList].find(name => name.startsWith("kind-"))?.slice(5) || "",
    }));
  })()`), "打开刚保存的工作流");
  if (JSON.stringify(reopenedNodeIdentity) !== JSON.stringify(savedNodeIdentity)) {
    throw new Error(`重开工作流与刚保存的配置不一致：${JSON.stringify(reopenedNodeIdentity)}`);
  }
  if (!reopenedNodeIdentity.some(node => node.id === stepId && node.type === "list_iteration")) {
    throw new Error(`重开工作流后找不到原名单循环步骤 ${stepId}`);
  }
  await evaluate(`(() => {
    const node = [...document.querySelectorAll("#canvas .node")].find(item => item.dataset.id === ${JSON.stringify(stepId)});
    if (!node) throw new Error("找不到要检查的工作流步骤");
    node.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
  })()`);
  const restored = await waitFor(() => evaluate(`(() => {
    const values = {
      operation_note:document.querySelector("#field-operation_note")?.value || "",
      preparation:document.querySelector("#field-preparation")?.value || "",
      expected_result:document.querySelector("#field-expected_result")?.value || "",
    };
    return Object.values(values).every(Boolean) ? values : null;
  })()`), "确认重开后说明仍已保存");
  if (JSON.stringify(restored) !== JSON.stringify(guidance)) throw new Error(`重开工作流后的说明不一致：${JSON.stringify(restored)}`);

  await setValue("#rootInputs", JSON.stringify({names:"林澄\n周可\n陈晓"}, null, 2));
  await evaluate(`document.querySelector("#runWorkflow").click()`);
  let canvasRun;
  try {
    canvasRun = await waitFor(() => evaluate(`(() => {
      const summary = document.querySelector("#runSummary")?.innerText || "";
      const card = [...document.querySelectorAll("#runList .timeline-step")]
        .find(item => item.querySelector("summary")?.innerText.includes(${JSON.stringify(stepId)}));
      if (!summary.includes("已完成") || !card) return null;
      card.open = true;
      const step = card.innerText;
      return step.includes(${JSON.stringify(guidance.operation_note)}) ? {summary, step} : null;
    })()`), "运行示例并在画布详情查看步骤说明", 30000);
  } catch (error) {
    const runState = await evaluate(`JSON.stringify({
      summary:document.querySelector("#runSummary")?.innerText || "",
      notice:document.querySelector("#notice")?.innerText || "",
      history:[...document.querySelectorAll("#runHistory .history-item")].map(item => item.innerText),
      steps:[...document.querySelectorAll("#runList .timeline-step")].map(item => item.innerText),
    })`);
    throw new Error(`${error.message}；运行状态：${runState}`);
  }
  if (!Object.values(guidance).every(value => canvasRun.step.includes(value))) throw new Error(`画布运行步骤缺少说明：${canvasRun.step}`);

  await waitFor(() => evaluate(`document.querySelectorAll("#runHistory .history-item").length > 0`), "等待运行历史记录");
  await evaluate(`document.querySelector("#runHistory .history-item").click()`);
  const detailUrl = await waitFor(() => evaluate(`document.querySelector("#runSummary a")?.href || ""`), "从运行历史打开运行记录");
  const historyOpened = await evaluate(`Boolean(document.querySelector("#runHistory .history-entry.active"))`);
  if (!historyOpened) throw new Error("运行历史没有选中本次运行记录");
  await evaluate(`(() => { const link = document.querySelector("#runSummary a"); link.target = "_self"; link.click(); })()`);
  await waitFor(() => evaluate(`location.pathname.startsWith("/runs/") && Boolean(document.querySelector("#title"))`), "打开运行详情页", 20000);
  const detail = await waitFor(() => evaluate(`(() => {
    const nodes = [...document.querySelectorAll("#content .timeline-node")];
    const step = nodes.find(item => item.querySelector("summary")?.innerText.includes(${JSON.stringify(stepId)}));
    if (step) step.open = true;
    const guidanceText = step?.querySelector(".step-guidance")?.innerText || "";
    return nodes.length && step && Object.values(${JSON.stringify(guidance)}).every(value => guidanceText.includes(value))
      ? {title:document.querySelector("#title")?.innerText || "", step:step.innerText, nodeCount:nodes.length} : null;
  })()`), "确认运行详情页按步骤展示完整说明", 20000);
  process.stdout.write(`${JSON.stringify({workflowName, stepId, guidance, canvasRun:canvasRun.summary, detail:detail.title, detailNodeCount:detail.nodeCount})}\n`);
} finally {
  if (socket) socket.close();
  if (browser) {
    browser.kill("SIGTERM");
    await Promise.race([once(browser, "exit"), delay(5000)]);
    if (browser.exitCode === null) {
      browser.kill("SIGKILL");
      await Promise.race([once(browser, "exit"), delay(1000)]);
    }
  }
  await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  await rmdir(verifyRoot).catch(() => {});
}
