import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("..", import.meta.url));
const baseUrl = process.argv[2];
if (!baseUrl) throw new Error("用法：node gallery_browser_smoke.mjs http://127.0.0.1:端口 工作流名称");
const canvasUrl = new URL("/canvas", baseUrl).href;
const homeUrl = new URL("/", baseUrl).href;
const favoriteWorkflowName = process.argv[3];
if (!favoriteWorkflowName) throw new Error("用法：node gallery_browser_smoke.mjs http://127.0.0.1:端口 工作流名称");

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
  async function toggleWorkflowFavorite(buttonId, favorite, label, description) {
    await evaluate(`document.querySelector(${JSON.stringify(buttonId)}).click()`);
    const name = JSON.stringify(favoriteWorkflowName);
    await waitFor(() => evaluate(`(async () => {
      const references = await fetch('/api/workflow-favorites').then(response => response.json());
      const present = references.some(item => item.kind === 'workflow' && item.name === ${name});
      const cardPresent = [...document.querySelectorAll('#workflow-favorites article')]
        .some(card => card.querySelector('h3')?.innerText === ${name});
      const button = document.querySelector(${JSON.stringify(buttonId)});
      return present === ${favorite} && cardPresent === ${favorite}
        && button?.textContent.trim() === ${JSON.stringify(label)}
        && button?.getAttribute('aria-pressed') === '${favorite}';
    })()`), description);
  }
  await command("Page.enable");
  await command("Runtime.enable");
  await waitFor(() => evaluate(`document.readyState === 'complete' && Boolean(document.querySelector('#openStarters'))`), "打开工作流画布", 30000);

  const canvasTemplateName = "浏览器冒烟工单模板";
  const renamedCanvasTemplate = "重命名浏览器冒烟工单模板";
  const canvasTemplateCopyName = "浏览器冒烟模板副本";
  const canvasTemplateInputs = {ticket: "Urgent outage: customers cannot sign in because the service is down."};
  await evaluate(`document.querySelector('#loadSample').click()`);
  const loadedGraph = await waitFor(() => evaluate(`(() => {
    const nodes = [...document.querySelectorAll('#canvas .node')].map(node => node.dataset.id);
    const edges = document.querySelectorAll('#edges .edge').length;
    return nodes.includes('triage_result') && edges > 0 ? {nodes, edges} : null;
  })()`), "从画布加载多节点示例工作流");
  await evaluate(`(() => {
    const field = document.querySelector('#workflowTemplateName');
    field.value = ${JSON.stringify(canvasTemplateName)};
    field.dispatchEvent(new Event('input', {bubbles:true}));
    document.querySelector('#saveWorkflowTemplate').click();
  })()`);
  await waitFor(() => evaluate(`document.querySelector('#savedWorkflowTemplates')?.value === ${JSON.stringify(canvasTemplateName)}`), "从画布保存工作流模板");
  await evaluate(`document.querySelector('#viewWorkflowTemplate').click()`);
  const viewedGraph = await waitFor(() => evaluate(`(() => {
    const dialog = document.querySelector('#workflowTemplateDialog');
    const summary = document.querySelector('#workflowTemplateSummary')?.innerText || '';
    if (!dialog?.open || !summary.includes('${loadedGraph.nodes.length} 个节点') || !summary.includes('${loadedGraph.edges} 条连接')) return null;
    return JSON.parse(document.querySelector('#workflowTemplateDefinition').textContent);
  })()`), "查看已保存的工作流模板");
  if (viewedGraph.nodes.length !== loadedGraph.nodes.length || viewedGraph.edges.length !== loadedGraph.edges
      || !viewedGraph.nodes.some(node => node.id === "triage_result")) {
    throw new Error(`模板详情未保留画布节点及连接：${JSON.stringify(viewedGraph)}`);
  }
  await evaluate(`document.querySelector('#closeWorkflowTemplateDialog').click()`);
  await evaluate(`(() => {
    const field = document.querySelector('#renameWorkflowTemplateName');
    field.value = ${JSON.stringify(renamedCanvasTemplate)};
    field.dispatchEvent(new Event('input', {bubbles:true}));
    document.querySelector('#renameWorkflowTemplate').click();
  })()`);
  await waitFor(() => evaluate(`document.querySelector('#savedWorkflowTemplates')?.value === ${JSON.stringify(renamedCanvasTemplate)}`), "通过画布重命名工作流模板");
  await evaluate(`(() => {
    const field = document.querySelector('#templateWorkflowName');
    field.value = ${JSON.stringify(canvasTemplateCopyName)};
    field.dispatchEvent(new Event('input', {bubbles:true}));
    document.querySelector('#createWorkflowFromTemplate').click();
  })()`);
  const createdCanvasCopy = await waitFor(() => evaluate(`(() => {
    const name = document.querySelector('#workflowName')?.value;
    const nodes = [...document.querySelectorAll('#canvas .node')].map(node => node.dataset.id);
    const edges = document.querySelectorAll('#edges .edge').length;
    return name === ${JSON.stringify(canvasTemplateCopyName)} && nodes.length === ${loadedGraph.nodes.length} && edges === ${loadedGraph.edges}
      ? {name, nodes, edges} : null;
  })()`), "从工作流模板创建可编辑副本");
  await evaluate(`(() => {
    const node = document.querySelector('#canvas .node[data-id="triage_result"]');
    node.focus();
    node.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true}));
  })()`);
  const editedTemplateOutput = "模板副本编辑：浏览器冒烟验证";
  await waitFor(() => evaluate(`Boolean(document.querySelector('#field-template'))`), "打开副本结果节点配置");
  await evaluate(`(() => {
    const field = document.querySelector('#field-template');
    field.value += '\\n${editedTemplateOutput}';
    field.dispatchEvent(new Event('input', {bubbles:true}));
  })()`);
  await evaluate(`(() => {
    const field = document.querySelector('#rootInputs');
    field.value = ${JSON.stringify(JSON.stringify(canvasTemplateInputs, null, 2))};
    field.dispatchEvent(new Event('input', {bubbles:true}));
  })()`);
  await evaluate(`document.querySelector('#runWorkflow').click()`);
  const canvasTemplateRun = await waitFor(() => evaluate(`(() => {
    const summary = document.querySelector('#runSummary')?.innerText || '';
    if (!summary.includes('已完成')) return null;
    const cards = [...document.querySelectorAll('#runList .timeline-step')];
    for (const card of cards) card.open = true;
    return {summary, cards:cards.map(card => card.innerText).join(String.fromCharCode(10))};
  })()`), "运行编辑后的工作流模板副本", 20000);
  if (!canvasTemplateRun.cards.includes("technical") || !canvasTemplateRun.cards.includes("high")
      || !canvasTemplateRun.cards.includes(editedTemplateOutput)
      || (canvasTemplateRun.cards.match(/已完成/g) || []).length < createdCanvasCopy.nodes.length) {
    throw new Error(`模板副本没有显示所有节点的实际运行结果或副本编辑：${canvasTemplateRun.cards}`);
  }
  await evaluate(`document.querySelector('#deleteWorkflowTemplate').click()`);
  await waitFor(() => evaluate(`![...document.querySelectorAll('#savedWorkflowTemplates option')]
    .some(option => option.value === ${JSON.stringify(renamedCanvasTemplate)})`), "通过画布删除工作流模板");

  await evaluate(`document.querySelector('#openStarters').click()`);
  await waitFor(() => evaluate(`Boolean(document.querySelector('#starterList .starter-card[data-id="support-ticket-triage"]'))`), "加载支持工单模板", 30000);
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

  await command("Page.navigate", { url: homeUrl });
  const favoriteName = JSON.stringify(favoriteWorkflowName);
  await waitFor(() => evaluate(`(() => [...document.querySelectorAll('#workflow-favorites article')]
    .some(card => card.querySelector('h3')?.innerText === ${favoriteName}))()`), "首页显示已收藏工作流");
  await waitFor(() => evaluate(`[...document.querySelectorAll('#saved option')].some(option => option.value === ${favoriteName})`), "工作流列表加载收藏项");
  await evaluate(`(() => {
    const select = document.querySelector('#saved');
    select.value = ${favoriteName};
    select.dispatchEvent(new Event('change', {bubbles:true}));
  })()`);
  await waitFor(() => evaluate(`document.querySelector('#favorite-selected')?.getAttribute('aria-pressed') === 'true'`), "列表收藏状态同步");
  await toggleWorkflowFavorite("#favorite-selected", false, "收藏所选工作流", "从工作流列表取消收藏");
  await toggleWorkflowFavorite("#favorite-selected", true, "取消所选收藏", "从工作流列表重新收藏");
  await evaluate(`document.querySelector('#load').click()`);
  await waitFor(() => evaluate(`document.querySelector('#favorite-current')?.getAttribute('aria-pressed') === 'true'
    && document.querySelector('#workflow-name')?.value === 'Offline support ticket triage'`), "载入工作流并同步当前收藏状态");
  await toggleWorkflowFavorite("#favorite-current", false, "收藏当前工作流", "从当前工作流配置取消收藏");
  await toggleWorkflowFavorite("#favorite-current", true, "取消当前收藏", "从当前工作流配置重新收藏");
  await waitFor(() => evaluate(`(() => [...document.querySelectorAll('#workflow-favorites article')]
    .some(card => card.querySelector('h3')?.innerText === ${favoriteName}))()`), "首页显示已收藏工作流");
  await evaluate(`(() => {
    const card = [...document.querySelectorAll('#workflow-favorites article')]
      .find(item => item.querySelector('h3')?.innerText === ${favoriteName});
    const open = [...(card?.querySelectorAll('a') || [])].find(link => link.innerText.trim() === '打开配置');
    open?.click();
    return Boolean(open);
  })()`);
  const favoriteConfiguration = await waitFor(() => evaluate(`(() => {
    const query = new URLSearchParams(window.location.search);
    const workflowName = document.querySelector('#workflow-name')?.value || '';
    const savedName = document.querySelector('#save-name')?.value || '';
    const firstStep = document.querySelector('#steps .step-name')?.innerText || '';
    return query.get('workflow') === ${favoriteName} && savedName === ${favoriteName} && workflowName && firstStep
      ? {workflowName, savedName, firstStep} : null;
  })()`), "从首页收藏打开工作流配置");
  if (favoriteConfiguration.workflowName !== "Offline support ticket triage"
      || favoriteConfiguration.firstStep !== "triage_ticket") {
    throw new Error(`首页收藏未加载正确配置：${JSON.stringify(favoriteConfiguration)}`);
  }

  await command("Page.navigate", { url: homeUrl });
  await waitFor(() => evaluate(`(() => [...document.querySelectorAll('#workflow-favorites article')]
    .some(card => card.querySelector('h3')?.innerText === ${favoriteName}))()`), "首页重新显示已收藏工作流");
  await evaluate(`(() => {
    const card = [...document.querySelectorAll('#workflow-favorites article')]
      .find(item => item.querySelector('h3')?.innerText === ${favoriteName});
    const run = [...(card?.querySelectorAll('a') || [])].find(link => link.innerText.trim() === '直接运行');
    run?.click();
    return Boolean(run);
  })()`);
  const favoriteRun = await waitFor(() => evaluate(`(() => {
    const params = new URLSearchParams(window.location.search);
    const card = document.querySelector('#outputs article[data-step="triage_ticket"]');
    const status = document.querySelector('#status')?.innerText || '';
    if (params.get('workflow') !== ${favoriteName} || params.get('run') !== '1'
        || !status.includes('工作流已完成') || !card || card.querySelector('.badge')?.innerText !== '已完成') return null;
    return {status, output: card.querySelector('pre')?.innerText || ''};
  })()`), "从首页直接运行收藏工作流", 20000);
  const favoriteOutput = JSON.parse(favoriteRun.output);
  if (favoriteOutput.category !== "general support" || favoriteOutput.priority !== "normal") {
    throw new Error(`首页直接运行收藏工作流产生了意外输出：${JSON.stringify(favoriteOutput)}`);
  }
  console.log(`浏览器 UI 冒烟验证通过：画布模板已保存、查看、重命名、创建副本、编辑、运行并删除（${createdCanvasCopy.nodes.length} 个节点）；${copy}，${result.detail}，${detail.status}，首页收藏配置 ${favoriteConfiguration.savedName}，收藏工作流直接运行成功`);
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
