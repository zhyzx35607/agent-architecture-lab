import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("../..", import.meta.url));
const [baseUrl, firstId, secondId, failedId] = process.argv.slice(2);
if (!baseUrl || !firstId || !secondId || !failedId) {
  throw new Error("用法：node browser_run_notes_smoke.mjs 工作流工作台URL 成功运行1 成功运行2 失败运行");
}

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
let browserStderr = "";
const sockets = new Set();
const verifyRoot = join(workspace, ".verify-temp");
await mkdir(verifyRoot, { recursive: true });
const profile = await mkdtemp(join(verifyRoot, "rn-"));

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

async function navigate(command, evaluate, path) {
  await command("Page.navigate", { url: new URL(path, baseUrl).href });
  await waitFor(() => evaluate(`location.pathname === ${JSON.stringify(path)}`), `打开 ${path}`);
}

try {
  browser = spawn(await findBrowser(), [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
    `--user-data-dir=${profile}`, "about:blank",
  ], { cwd: profile, stdio: ["ignore", "ignore", "pipe"],
    env: { ...process.env, HOME: profile, USERPROFILE: profile, TMPDIR: ".", TEMP: ".", TMP: "." } });
  browser.stderr.setEncoding("utf8");
  browser.stderr.on("data", chunk => { browserStderr += chunk; });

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
    const result = await command("Runtime.evaluate", {
      expression, awaitPromise: true, returnByValue: true, userGesture: true,
    });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  }

  await command("Page.enable");
  await command("Runtime.enable");
  try {
    await waitFor(() => evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#starredRunsOnly"))`), "打开运行历史", 30000);
  } catch (error) {
    const state = await evaluate(`JSON.stringify({url:location.href,readyState:document.readyState,title:document.title,body:document.body?.innerText?.slice(0,300)})`).catch(() => "无法读取页面状态");
    throw new Error(`${error.message}；页面状态：${state}${browserStderr ? `；Chromium：${browserStderr.trim().slice(-1000)}` : ""}`);
  }
  await waitFor(() => evaluate(`document.querySelector("#historySummary")?.textContent === "显示 3 / 3 条记录"`), "加载三条运行记录");

  await evaluate(`(() => {
    for (const id of [${JSON.stringify(firstId)}, ${JSON.stringify(secondId)}]) {
      const choice = document.querySelector('input[aria-label="选择运行 ' + id + ' 进行对比"]');
      if (!choice) throw new Error('找不到对比记录 ' + id);
      choice.click();
    }
    const button = document.querySelector("#compareSelectedRuns");
    if (button.disabled) throw new Error("选择两条记录后对比按钮仍不可用");
    button.click();
  })()`);
  await waitFor(() => evaluate(`location.pathname === "/run-compare" && document.body.innerText.includes("两次运行对比")`), "打开运行对比页", 20000);
  await waitFor(() => evaluate(`document.querySelector("#page-status")?.textContent === "共比较 2 个步骤。"`), "加载两次运行结果");
  const comparison = await evaluate(`document.body.innerText`);
  if (!comparison.includes("第一条成功结果") || !comparison.includes("第二条成功结果")) {
    throw new Error("对比页面没有显示两条成功运行的结果");
  }

  await navigate(command, evaluate, "/canvas");
  await waitFor(() => evaluate(`document.querySelector("#historySummary")?.textContent === "显示 3 / 3 条记录"`), "恢复运行历史");
  await evaluate(`(() => {
    const id = ${JSON.stringify(firstId)};
    const link = document.querySelector('[aria-label="查看运行详情 ' + id + '"]');
    if (!link) throw new Error("找不到成功运行详情入口");
    link.click();
  })()`);
  await waitFor(() => evaluate(`location.pathname === ${JSON.stringify(`/runs/${firstId}`)} && Boolean(document.querySelector("#favoriteToggle"))`), "打开真实运行详情页", 20000);
  const note = "这个版本效果最好，优先留作对比样本。";
  await evaluate(`(() => {
    const input = document.querySelector("#runNote");
    input.value = ${JSON.stringify(note)};
    input.dispatchEvent(new Event("input", {bubbles:true}));
    document.querySelector("#favoriteToggle").click();
  })()`);
  await waitFor(() => evaluate(`document.querySelector("#notesStatus")?.textContent === "已保存。" && document.querySelector("#favoriteToggle")?.getAttribute("aria-pressed") === "true"`), "保存星标和中文备注");

  await navigate(command, evaluate, `/runs/${firstId}`);
  await waitFor(() => evaluate(`document.querySelector("#favoriteToggle")?.getAttribute("aria-pressed") === "true" && document.querySelector("#runNote")?.value === ${JSON.stringify(note)}`), "恢复星标和中文备注");
  const persisted = await evaluate(`({favorite:document.querySelector("#favoriteToggle")?.getAttribute("aria-pressed"),note:document.querySelector("#runNote")?.value})`);
  if (persisted.favorite !== "true" || persisted.note !== note) throw new Error("刷新详情页后星标或中文备注没有恢复");

  await navigate(command, evaluate, "/canvas");
  await waitFor(() => evaluate(`document.querySelector("#historySummary")?.textContent === "显示 3 / 3 条记录"`), "刷新运行历史备注摘要");
  const historyNote = await evaluate(`(() => {
    const row = document.querySelector('.history-entry input[aria-label="选择运行 ' + ${JSON.stringify(firstId)} + ' 进行对比"]')?.closest(".history-entry");
    return row?.querySelector(".history-note")?.textContent || "";
  })()`);
  if (!historyNote.includes(note)) throw new Error(`历史摘要未显示已保存备注：${historyNote}`);

  await evaluate(`document.querySelector("#starredRunsOnly").click()`);
  await waitFor(() => evaluate(`document.querySelector("#historySummary")?.textContent === "显示 1 / 3 条记录"`), "筛选星标运行");
  const filtered = await evaluate(`({count:document.querySelectorAll("#runHistory .history-entry").length,first:document.querySelector("#runHistory .history-item")?.title||""})`);
  if (filtered.count !== 1 || !filtered.first.includes(firstId)) throw new Error("星标筛选没有只显示已标记记录");

  await evaluate(`document.querySelector("#starredRunsOnly").click()`);
  await waitFor(() => evaluate(`document.querySelector("#historySummary")?.textContent === "显示 3 / 3 条记录"`), "恢复全部运行记录");
  await evaluate(`(() => {
    const id = ${JSON.stringify(failedId)};
    const link = document.querySelector('[aria-label="查看运行详情并从失败步骤重跑 ' + id + '"]');
    if (!link) throw new Error("找不到失败运行详情和重跑入口");
    link.click();
  })()`);
  await waitFor(() => evaluate(`location.pathname === ${JSON.stringify(`/runs/${failedId}`)} && Boolean(document.querySelector("#retryInputs"))`), "打开失败运行详情", 20000);
  await evaluate(`(() => {
    const input = document.querySelector("#retryInputs");
    const values = JSON.parse(input.value);
    if (!("target" in values)) throw new Error("失败步骤输入没有 target 字段");
    values.target = "retry-result.md";
    input.value = JSON.stringify(values, null, 2);
    input.dispatchEvent(new Event("input", {bubbles:true}));
    const button = [...document.querySelectorAll("#content button")].find(item => item.textContent.includes("从此步骤重新运行"));
    if (!button) throw new Error("失败详情没有步骤重跑按钮");
    button.click();
  })()`);
  await waitFor(() => evaluate(`location.pathname.startsWith("/runs/") && location.pathname !== ${JSON.stringify(`/runs/${failedId}`)} && Boolean(document.querySelector("#favoriteToggle"))`), "跳转到新建的重跑记录", 30000);
  await waitFor(() => evaluate(`document.querySelector("#status")?.textContent.includes("状态：已完成")`), "等待浏览器触发的重跑完成", 30000);
  const retryId = await evaluate(`decodeURIComponent(location.pathname.split("/").pop())`);
  const retry = await evaluate(`fetch(${JSON.stringify("/api/canvas/runs/")} + ${JSON.stringify(retryId)}).then(response => response.json())`);
  if (retry.retryOf !== failedId || retry.outputs?.write_result !== "上游结果：失败后保留的上游结果") {
    throw new Error("重跑详情没有指向原失败记录或复用其上游结果");
  }

  process.stdout.write("浏览器已完成运行对比、星标和备注保存/刷新、历史筛选与摘要、失败详情重跑跳转。\n");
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
}
