import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { dirname, resolve, join } from "node:path";
import { tmpdir } from "node:os";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("..", import.meta.url));
const baseUrl = process.argv[2];
if (!baseUrl) throw new Error("用法：node workflow_favorites_browser_smoke.mjs http://127.0.0.1:端口");
const screenshotPath = process.argv[3] ? resolve(process.argv[3]) : "";

async function findBrowser() {
  const browserCache = process.env.PLAYWRIGHT_BROWSERS_PATH || join(tmpdir(), "ms-playwright");
  const installs = await readdir(browserCache, {withFileTypes: true}).catch(() => []);
  const windows = process.platform === "win32";
  const cachedExecutables = windows
    ? ["chrome-win64/chrome.exe", "chrome-win/chrome.exe", "chrome-win32/chrome.exe"]
    : ["chrome-linux64/chrome", "chrome-linux/chrome"];
  const cachedBrowsers = installs.filter(entry => entry.isDirectory() && entry.name.startsWith("chromium-"))
    .sort((left, right) => right.name.localeCompare(left.name, undefined, {numeric: true}))
    .flatMap(entry => cachedExecutables.map(executable => join(browserCache, entry.name, executable)));
  const windowsPrograms = windows ? [
    process.env.PROGRAMFILES && join(process.env.PROGRAMFILES, "Google", "Chrome", "Application", "chrome.exe"),
    process.env["PROGRAMFILES(X86)"] && join(process.env["PROGRAMFILES(X86)"], "Google", "Chrome", "Application", "chrome.exe"),
    process.env.LOCALAPPDATA && join(process.env.LOCALAPPDATA, "Google", "Chrome", "Application", "chrome.exe"),
    process.env.PROGRAMFILES && join(process.env.PROGRAMFILES, "Chromium", "Application", "chrome.exe"),
    process.env["PROGRAMFILES(X86)"] && join(process.env["PROGRAMFILES(X86)"], "Chromium", "Application", "chrome.exe"),
  ].filter(Boolean) : [];
  const candidates = [
    process.env.CHROME_BIN,
    ...cachedBrowsers,
    ...windowsPrograms,
    ...(windows ? [] : [
      "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
      "/opt/google/chrome/chrome", "/snap/bin/chromium",
    ]),
  ].filter(Boolean);
  for (const candidate of candidates) {
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error(`未找到 Chromium，请检查 PLAYWRIGHT_BROWSERS_PATH=${browserCache} 或 CHROME_BIN`);
}

let browser;
async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (browser && (browser.exitCode !== null || browser.signalCode !== null)) {
      throw new Error(`Chromium 在${description}前退出`);
    }
    const result = await read();
    if (result) return result;
    await delay(100);
  }
  throw new Error(`等待超时：${description}`);
}

const profileRoot = resolve(process.env.TMPDIR || process.env.TEMP || process.env.TMP || tmpdir());
await mkdir(profileRoot, {recursive: true});
const profile = await mkdtemp(join(profileRoot, "workflow-favorites-chrome-"));
const browserTemp = process.platform === "win32" ? profileRoot : ".";
let socket;
try {
  browser = spawn(await findBrowser(), [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
    `--user-data-dir=${profile}`, "about:blank",
  ], {cwd: profileRoot, stdio: "ignore", env: {...process.env, TMPDIR: browserTemp, TEMP: browserTemp, TMP: browserTemp}});
  const portFile = join(profile, "DevToolsActivePort");
  const activePort = await waitFor(async () => {
    try { return (await readFile(portFile, "utf8")).split("\n")[0]; } catch { return ""; }
  }, "Chromium DevTools 启动", 30000);
  const target = await waitFor(async () => {
    try {
      const response = await fetch(`http://127.0.0.1:${activePort}/json/new?${encodeURIComponent(baseUrl)}`, {method: "PUT"});
      return response.ok ? response.json() : null;
    } catch { return null; }
  }, "创建首页", 10000);
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, {once: true});
    socket.addEventListener("error", reject, {once: true});
  });
  let nextId = 0;
  const pending = new Map();
  socket.addEventListener("message", event => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const {resolve, reject} = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) reject(new Error(message.error.message));
    else resolve(message.result);
  });
  function command(method, params = {}) {
    const id = ++nextId;
    socket.send(JSON.stringify({id, method, params}));
    return new Promise((resolve, reject) => pending.set(id, {resolve, reject}));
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
  await waitFor(() => evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#saved"))`), "工作流首页载入", 30000);

  await waitFor(() => evaluate(`(() => {
    const values = [...document.querySelectorAll("#saved option")].map(option => option.value);
    return values.includes("daily-triage") && values.includes("other-triage");
  })()`), "首页工作流列表载入");
  await waitFor(() => evaluate(`document.querySelector("#workflow-favorites")?.textContent.includes("还没有收藏的工作流")`), "首页收藏状态载入");
  await evaluate(`(() => {
    const select = document.querySelector("#saved");
    select.value = "daily-triage";
    select.dispatchEvent(new Event("change", {bubbles: true}));
    document.querySelector("#favorite-selected").click();
  })()`);
  await waitFor(() => evaluate(`(() => {
    const card = [...document.querySelectorAll("#workflow-favorites .favorite-card")]
      .find(item => item.querySelector("h3")?.textContent === "daily-triage");
    return card && document.querySelector("#favorite-selected").textContent.includes("取消所选收藏");
  })()`), "从工作流列表添加收藏");

  await evaluate(`(() => {
    const filter = document.querySelector("#favorite-filter");
    filter.checked = true;
    filter.dispatchEvent(new Event("change", {bubbles: true}));
  })()`);
  const filtered = await waitFor(() => evaluate(`(() => {
    const values = [...document.querySelectorAll("#saved option")].map(option => option.value).filter(Boolean);
    return values.length === 1 && values[0] === "daily-triage" ? values : null;
  })()`), "按收藏筛选工作流列表");
  if (filtered.length !== 1) throw new Error(`收藏筛选结果错误：${filtered}`);

  await evaluate(`(() => [...document.querySelectorAll("#workflow-favorites a")]
    .find(link => link.textContent === "打开配置").click())()`);
  await waitFor(() => evaluate(`location.search.includes("workflow=daily-triage") &&
    document.querySelector("#workflow-name")?.value === "收藏首页烟测工作流" &&
    document.querySelector("#favorite-current")?.textContent.includes("取消当前收藏")`), "从首页打开已收藏配置", 20000);

  await command("Page.navigate", {url: baseUrl});
  await waitFor(() => evaluate(`document.readyState === "complete" &&
    [...document.querySelectorAll("#workflow-favorites h3")].some(item => item.textContent === "daily-triage")`), "返回首页收藏区", 20000);
  await evaluate(`(() => [...document.querySelectorAll("#workflow-favorites a")]
    .find(link => link.textContent === "直接运行").click())()`);
  await waitFor(() => evaluate(`location.search.includes("run=1") &&
    document.querySelector("#status")?.textContent.includes("工作流已完成")`), "从首页直接运行收藏工作流", 20000);
  const output = await evaluate(`document.querySelector("#outputs")?.innerText || ""`);
  if (!output.includes('"category": "billing"') || !output.includes('"priority": "high"')) {
    throw new Error(`收藏工作流运行结果不正确：${output}`);
  }

  const runsAfterDirectRun = await evaluate(`(async () => {
    const response = await fetch("/api/full-runs");
    return response.ok ? response.json() : null;
  })()`);
  if (!Array.isArray(runsAfterDirectRun) || runsAfterDirectRun.length !== 1 ||
      runsAfterDirectRun[0].workflow !== "收藏首页烟测工作流" || runsAfterDirectRun[0].status !== "complete") {
    throw new Error(`直接运行后记录数量或状态不正确：${JSON.stringify(runsAfterDirectRun)}`);
  }

  await command("Page.navigate", {url: baseUrl});
  await waitFor(() => evaluate(`document.readyState === "complete" &&
    [...document.querySelectorAll("#workflow-favorites h3")].some(item => item.textContent === "daily-triage")`), "返回无运行参数的首页", 20000);
  await command("Page.reload");
  await waitFor(() => evaluate(`document.readyState === "complete" &&
    [...document.querySelectorAll("#workflow-favorites h3")].some(item => item.textContent === "daily-triage")`), "刷新后恢复首页收藏", 20000);
  const runsAfterRefresh = await evaluate(`(async () => {
    const response = await fetch("/api/full-runs");
    return response.ok ? response.json() : null;
  })()`);
  if (!Array.isArray(runsAfterRefresh) || runsAfterRefresh.length !== 1 ||
      runsAfterRefresh[0].id !== runsAfterDirectRun[0].id) {
    throw new Error(`首页刷新意外重复运行了工作流：${JSON.stringify(runsAfterRefresh)}`);
  }
  const persisted = await evaluate(`(async () => {
    const response = await fetch("/api/workflow-favorites");
    return response.ok ? response.json() : null;
  })()`);
  if (!persisted?.some(item => item.kind === "workflow" && item.name === "daily-triage")) {
    throw new Error(`刷新后收藏数据未保留：${JSON.stringify(persisted)}`);
  }
  await evaluate(`(() => {
    const filter = document.querySelector("#favorite-filter");
    filter.checked = true;
    filter.dispatchEvent(new Event("change", {bubbles: true}));
    const select = document.querySelector("#saved");
    select.value = "daily-triage";
    select.dispatchEvent(new Event("change", {bubbles: true}));
  })()`);
  const recovered = await waitFor(() => evaluate(`(() => ({
    options: [...document.querySelectorAll("#saved option")].map(option => option.value).filter(Boolean),
    label: document.querySelector("#favorite-selected")?.textContent,
    pressed: document.querySelector("#favorite-selected")?.getAttribute("aria-pressed"),
  }))()`), "刷新后恢复收藏筛选和按钮状态");
  if (recovered.options.length !== 1 || recovered.options[0] !== "daily-triage" ||
      !recovered.label.includes("取消所选收藏") || recovered.pressed !== "true") {
    throw new Error(`刷新后的收藏状态不正确：${JSON.stringify(recovered)}`);
  }
  if (screenshotPath) {
    const screenshot = await command("Page.captureScreenshot", {format: "png", fromSurface: true});
    await mkdir(dirname(screenshotPath), {recursive: true});
    await writeFile(screenshotPath, Buffer.from(screenshot.data, "base64"));
  }
  await evaluate(`(() => [...document.querySelectorAll("#workflow-favorites a")]
    .find(link => link.textContent === "打开配置").click())()`);
  await waitFor(() => evaluate(`location.search.includes("workflow=daily-triage") &&
    document.querySelector("#workflow-name")?.value === "收藏首页烟测工作流"`), "从刷新恢复的收藏重新打开配置", 20000);
  console.log("Chromium 首页流程通过：列表收藏 → 收藏筛选 → 打开配置 → 直接运行 → 刷新恢复。");
} finally {
  socket?.close();
  if (browser && browser.exitCode === null) {
    const exited = new Promise(resolve => browser.once("exit", resolve));
    browser.kill("SIGTERM");
    await Promise.race([exited, delay(3000)]);
    if (browser.exitCode === null && browser.signalCode === null) {
      const forcedExit = new Promise(resolve => browser.once("exit", resolve));
      browser.kill("SIGKILL");
      await forcedExit;
    }
  }
  await rm(profile, {recursive: true, force: true, maxRetries: 5, retryDelay: 100});
}
