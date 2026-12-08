import { spawn } from "node:child_process";
import { access, mkdtemp, readFile, rm } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const baseUrl = process.argv[2];
if (!baseUrl) throw new Error("用法：node gallery_browser_smoke.mjs http://127.0.0.1:端口");
const canvasUrl = new URL("/canvas#starters", baseUrl).href;

async function findBrowser() {
  const candidates = [
    process.env.CHROME_BIN,
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
    join(homedir(), ".cache/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell"),
    join(homedir(), ".cache/ms-playwright/chromium-*/chrome-linux/chrome"),
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (candidate.includes("*")) continue;
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error("未找到 Chromium；请安装 Chromium 或通过 CHROME_BIN 指定浏览器路径");
}

async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    last = await read();
    if (last) return last;
    await delay(100);
  }
  throw new Error(`等待超时：${description}${last ? `（${last}）` : ""}`);
}

const profile = await mkdtemp(join(tmpdir(), "workflow-gallery-chrome-"));
let browser;
let socket;
try {
  browser = spawn(await findBrowser(), [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
    `--user-data-dir=${profile}`, "about:blank",
  ], { stdio: "ignore" });
  const activePortFile = join(profile, "DevToolsActivePort");
  const activePort = await waitFor(async () => {
    try { return (await readFile(activePortFile, "utf8")).split("\n")[0]; }
    catch { return ""; }
  }, "Chromium DevTools 启动", 10000);
  const target = await waitFor(async () => {
    try {
      const response = await fetch(`http://127.0.0.1:${activePort}/json/new?${encodeURIComponent(canvasUrl)}`, { method: "PUT" });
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
  await waitFor(() => evaluate(`Boolean(document.querySelector('#starterList .starter-card[data-id="support-ticket-triage"]'))`), "加载支持工单模板");
  await evaluate(`document.querySelector('#starterList .starter-card[data-id="support-ticket-triage"]').click()`);
  const preview = await waitFor(() => evaluate(`(() => { const p=document.querySelector('#starterPreview'); return p?.innerText.includes('输入示例') ? p.innerText : ''; })()`), "显示模板预览");
  if (!preview.includes("支持工单分类") || !preview.includes("Urgent outage")) {
    throw new Error(`模板预览缺少流程名称或输入示例：${preview}`);
  }

  await evaluate(`document.querySelector('#createStarter').click()`);
  const copy = await waitFor(() => evaluate(`(() => { const name=document.querySelector('#workflowName')?.value; return !document.querySelector('#starterDialog').open && name?.includes('（副本）') ? name : ''; })()`), "创建画布可编辑副本");
  const input = { text: "Urgent outage：模板副本输入验证，登录服务目前不可用。" };
  await evaluate(`(() => { const field=document.querySelector('#rootInputs'); field.value=${JSON.stringify(JSON.stringify(input, null, 2))}; field.dispatchEvent(new Event('input', {bubbles:true})); })()`);
  await evaluate(`document.querySelector('#runWorkflow').click()`);
  const summary = await waitFor(() => evaluate(`(() => { const text=document.querySelector('#runSummary')?.innerText || ''; return text.includes('已完成') || text.includes('失败') ? text : ''; })()`), "画布运行完成", 20000);
  if (!summary.includes("已完成")) throw new Error(`模板副本运行未完成：${summary}`);
  const result = await evaluate(`(() => ({cards:[...document.querySelectorAll('#runList .run-card')].map(card=>card.innerText).join(String.fromCharCode(10)), detail:document.querySelector('#runSummary a')?.innerText || '', detailUrl:document.querySelector('#runSummary a')?.href || ''}))()`);
  if (!result.cards.includes('technical') || !result.cards.includes('high') || !result.cards.includes('工单分类：技术支持')) {
    throw new Error(`画布结果未显示真实分类、优先级和摘要输出：${result.cards}`);
  }
  if (!result.detail.includes("查看运行详情页") || !result.detailUrl) throw new Error("画布结果缺少运行详情入口");

  await command("Page.navigate", { url: result.detailUrl });
  const detail = await waitFor(() => evaluate(`(() => { const title=document.querySelector('#title')?.innerText || ''; const status=document.querySelector('#status')?.innerText || ''; const content=document.querySelector('#content')?.innerText || ''; return title.includes('运行详情') && status.includes('已完成') ? {title,status,content} : null; })()`), "打开已完成运行详情", 15000);
  if (!detail.content.includes("technical") || !detail.content.includes("high") || !detail.content.includes("技术支持")) {
    throw new Error(`运行详情页未显示真实分类、优先级和摘要输出：${detail.content}`);
  }
  console.log(`浏览器 UI 冒烟验证通过：${copy}，${result.detail}，${detail.status}`);
} finally {
  if (socket) socket.close();
  if (browser && browser.exitCode === null) {
    browser.kill("SIGTERM");
    await new Promise(resolve => browser.once("exit", resolve));
  }
  await rm(profile, { recursive: true, force: true });
}
