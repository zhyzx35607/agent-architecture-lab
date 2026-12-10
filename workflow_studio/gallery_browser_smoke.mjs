import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("..", import.meta.url));
const baseUrl = process.argv[2];
if (!baseUrl) throw new Error("用法：node gallery_browser_smoke.mjs http://127.0.0.1:端口");
const homeUrl = new URL("/", baseUrl).href;

async function findBrowser() {
  const browserCache = process.env.PLAYWRIGHT_BROWSERS_PATH || join(workspace, ".tmp", "ms-playwright");
  const installDirectories = await readdir(browserCache, { withFileTypes: true }).catch(() => []);
  const chromiumInstalls = installDirectories
    .filter(entry => entry.isDirectory() && entry.name.startsWith("chromium-"))
    .sort((left, right) => right.name.localeCompare(left.name, undefined, { numeric: true }));
  const executableLayouts = process.platform === "win32"
    ? [["chrome-win64", "chrome.exe"], ["chrome-win", "chrome.exe"]]
    : process.platform === "darwin"
      ? [["chrome-mac-arm64/Chromium.app/Contents/MacOS", "Chromium"],
        ["chrome-mac/Chromium.app/Contents/MacOS", "Chromium"]]
      : [["chrome-linux64", "chrome"], ["chrome-linux", "chrome"]];
  const candidates = [
    process.env.CHROME_BIN,
    ...chromiumInstalls.flatMap(install => executableLayouts.map(([directory, executable]) =>
      join(browserCache, install.name, directory, executable))),
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
  ].filter(Boolean);
  for (const candidate of candidates) {
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error(`未找到 Chromium；请安装 Chromium，或检查 PLAYWRIGHT_BROWSERS_PATH=${browserCache} 和 CHROME_BIN`);
}

async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    if (browser && (browser.exitCode !== null || browser.signalCode !== null)) {
      const reason = browser.exitCode === null ? `signal ${browser.signalCode}` : `exit code ${browser.exitCode}`;
      throw new Error(`Chromium exited with ${reason} before ${description}`);
    }
    last = await read();
    if (last) return last;
    await delay(100);
  }
  throw new Error(`等待超时：${description}${last ? `（${last}）` : ""}`);
}

const profileRoot = join(workspace, ".tmp");
await mkdir(profileRoot, { recursive: true });
const profile = await mkdtemp(join(profileRoot, "workflow-gallery-chrome-"));
let browser;
let socket;
try {
  browser = spawn(await findBrowser(), [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
    `--user-data-dir=${profile}`, "about:blank",
  ], {
    cwd: workspace,
    stdio: "ignore",
    env: {...process.env, TMPDIR: ".tmp", TEMP: ".tmp", TMP: ".tmp"},
  });
  const activePortFile = join(profile, "DevToolsActivePort");
  const activePort = await waitFor(async () => {
    try { return (await readFile(activePortFile, "utf8")).split("\n")[0]; }
    catch { return ""; }
  }, "Chromium DevTools 启动", 30000);
  const target = await waitFor(async () => {
    try {
      const response = await fetch(`http://127.0.0.1:${activePort}/json/new?${encodeURIComponent(homeUrl)}`, { method: "PUT" });
      return response.ok ? await response.json() : null;
    } catch { return null; }
  }, "创建浏览器页面", 10000);

  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  let nextId = 0;
  const pending = new Map();
  socket.addEventListener("message", event => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) reject(new Error(message.error.message));
      else resolve(message.result);
    }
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
  await command("Page.enable");
  await command("Runtime.enable");
  await waitFor(() => evaluate(`document.readyState === 'complete' && Boolean(document.querySelector('a[href="/canvas#starters"]'))`), "打开 Studio 首页", 30000);
  await evaluate(`document.querySelector('a[href="/canvas#starters"]').click()`);
  await waitFor(() => evaluate(`Boolean(document.querySelector('#openStarters')) && document.querySelector('#starterDialog')?.open`), "从首页打开画布示例库", 30000);
  await evaluate(`document.querySelector('#closeStarters').click()`);
  await evaluate(`document.querySelector('#openStarters').click()`);
  await waitFor(() => evaluate(`Boolean(document.querySelector('#starterList .starter-card[data-id="support-ticket-triage"]'))`), "加载支持工单模板", 30000);
  await evaluate(`document.querySelector('#starterList .starter-card[data-id="support-ticket-triage"]').click()`);
  const preview = await waitFor(() => evaluate(`(() => { const p=document.querySelector('#starterPreview'); return p?.innerText.includes('输入示例') ? p.innerText : ''; })()`), "显示模板预览");
  if (!preview.includes("支持工单分类") || !preview.includes("Urgent outage")) {
    throw new Error(`模板预览缺少流程名称或输入示例：${preview}`);
  }

  await evaluate(`document.querySelector('#createStarter').click()`);
  const copy = await waitFor(() => evaluate(`(() => { const name=document.querySelector('#workflowName')?.value; return !document.querySelector('#starterDialog').open && name?.includes('（副本）') ? name : ''; })()`), "创建画布可编辑副本");
  const savedCopy = await waitFor(() => evaluate(`(async () => {
    const response = await fetch('/api/canvas/workflows');
    if (!response.ok || !(await response.json()).includes(${JSON.stringify(copy)})) return null;
    const workflowResponse = await fetch('/api/canvas/workflows/' + encodeURIComponent(${JSON.stringify(copy)}));
    return workflowResponse.ok ? workflowResponse.json() : null;
  })()`), "确认模板副本已保存到工作流列表");
  if (savedCopy.name !== copy || !savedCopy.nodes.some(node => node.id === 'classify_ticket')) {
    throw new Error(`模板副本没有保存完整画布配置：${JSON.stringify(savedCopy)}`);
  }
  const input = await evaluate(`fetch('/api/workflow-starters').then(response => response.json())
    .then(entries => entries.find(entry => entry.id === 'support-ticket-triage')?.input_examples)`);
  if (!input || typeof input.text !== 'string') throw new Error("支持工单模板缺少可运行的输入示例");
  const canvasInput = await evaluate(`JSON.parse(document.querySelector('#rootInputs').value)`);
  if (JSON.stringify(canvasInput) !== JSON.stringify(input)) {
    throw new Error("创建副本后没有自动填入模板的输入示例");
  }
  await evaluate(`document.querySelector('#runWorkflow').click()`);
  const summary = await waitFor(() => evaluate(`(() => { const text=document.querySelector('#runSummary')?.innerText || ''; return text.includes('已完成') || text.includes('失败') ? text : ''; })()`), "画布运行完成", 20000);
  if (!summary.includes("已完成")) throw new Error(`模板副本运行未完成：${summary}`);
  const result = await evaluate(`(() => ({cards:[...document.querySelectorAll('#runList .timeline-step')].map(card=>{card.open=true;return card.innerText;}).join(String.fromCharCode(10)), detail:document.querySelector('#runSummary a')?.innerText || '', detailUrl:document.querySelector('#runSummary a')?.href || ''}))()`);
  if (!result.cards.includes('technical') || !result.cards.includes('high') || !result.cards.includes('工单分类：技术支持')) {
    throw new Error(`画布结果未显示真实分类、优先级和摘要输出：${result.cards}`);
  }
  if (!result.detail.includes("查看运行详情页") || !result.detailUrl) throw new Error("画布结果缺少运行详情入口");

  await command("Page.navigate", { url: result.detailUrl });
  const detail = await waitFor(() => evaluate(`(() => { const title=document.querySelector('#title')?.innerText || ''; const status=document.querySelector('#status')?.innerText || ''; document.querySelectorAll('#content .timeline-node').forEach(node=>node.open=true); const content=document.querySelector('#content')?.innerText || ''; return title.includes('运行详情') && status.includes('已完成') ? {title,status,content} : null; })()`), "打开已完成运行详情", 15000);
  if (!detail.content.includes("technical") || !detail.content.includes("high") || !detail.content.includes("技术支持")) {
    throw new Error(`运行详情页未显示真实分类、优先级和摘要输出：${detail.content}`);
  }

  console.log(`浏览器 UI 冒烟验证通过：首页和画布示例库入口 → 预览 → 创建并自动保存 ${copy} → 使用模板输入运行 → ${result.detail}（${detail.status}）`);
} finally {
  if (socket) socket.close();
  if (browser && browser.exitCode === null) {
    const exited = new Promise(resolve => {
      if (browser.exitCode !== null || browser.signalCode !== null) resolve(true);
      else browser.once("exit", () => resolve(true));
    });
    browser.kill("SIGTERM");
    const stopped = await Promise.race([exited, delay(3000).then(() => false)]);
    if (!stopped) {
      browser.kill("SIGKILL");
      await Promise.race([exited, delay(1000)]);
    }
  }
  await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
}
