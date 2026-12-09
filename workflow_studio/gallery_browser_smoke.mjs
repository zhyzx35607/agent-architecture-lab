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
  async function setValue(selector, value) {
    await evaluate(`(() => {
      const field = document.querySelector(${JSON.stringify(selector)});
      field.value = ${JSON.stringify(value)};
      field.dispatchEvent(new Event('input', {bubbles:true}));
      field.dispatchEvent(new Event('change', {bubbles:true}));
    })()`);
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

  const sourceWorkflowName = "模板UI烟测原工作流";
  const templateName = "模板UI烟测模板";
  const renamedTemplateName = "模板UI烟测已重命名模板";
  const copyWorkflowName = "模板UI烟测独立副本";
  const editMarker = "模板副本编辑：UI 冒烟验证";
  await evaluate(`document.querySelector('#loadSample').click()`);
  await waitFor(() => evaluate(`Boolean(document.querySelector('.node[data-id="triage_result"]'))`), "加载支持工单画布示例");
  await setValue("#workflowName", sourceWorkflowName);
  await evaluate(`document.querySelector('#saveCanvasWorkflow').click()`);
  const sourceSnapshot = await waitFor(() => evaluate(`(async () => {
    const names = await fetch('/api/canvas/workflows').then(response => response.json());
    if (!names.includes(${JSON.stringify(sourceWorkflowName)})) return null;
    return fetch('/api/canvas/workflows/' + encodeURIComponent(${JSON.stringify(sourceWorkflowName)})).then(response => response.json());
  })()`), "保存原始画布工作流");
  await setValue("#workflowTemplateName", templateName);
  await evaluate(`document.querySelector('#saveWorkflowTemplate').click()`);
  await waitFor(() => evaluate(`(async () => {
    const names = await fetch('/api/canvas/templates').then(response => response.json());
    return names.includes(${JSON.stringify(templateName)})
      && document.querySelector('#savedWorkflowTemplates').value === ${JSON.stringify(templateName)};
  })()`), "从画布保存并选中模板");
  await evaluate(`document.querySelector('#viewWorkflowTemplate').click()`);
  const viewedTemplate = await waitFor(() => evaluate(`(() => {
    const dialog = document.querySelector('#workflowTemplateDialog');
    if (!dialog.open) return null;
    return {title:document.querySelector('#workflowTemplateDialogTitle').innerText,
      graph:JSON.parse(document.querySelector('#workflowTemplateDefinition').innerText)};
  })()`), "浏览已保存模板");
  if (viewedTemplate.title !== `模板：${templateName}`
      || JSON.stringify(viewedTemplate.graph) !== JSON.stringify(sourceSnapshot)) {
    throw new Error(`模板浏览未显示原工作流配置：${JSON.stringify(viewedTemplate)}`);
  }
  await evaluate(`document.querySelector('#closeWorkflowTemplateDialog').click()`);
  await setValue("#renameWorkflowTemplateName", renamedTemplateName);
  await evaluate(`document.querySelector('#renameWorkflowTemplate').click()`);
  await waitFor(() => evaluate(`(async () => {
    const names = await fetch('/api/canvas/templates').then(response => response.json());
    return names.includes(${JSON.stringify(renamedTemplateName)})
      && !names.includes(${JSON.stringify(templateName)})
      && document.querySelector('#savedWorkflowTemplates').value === ${JSON.stringify(renamedTemplateName)};
  })()`), "重命名并重新浏览模板");
  const templateSnapshot = await evaluate(`fetch('/api/canvas/templates/' + encodeURIComponent(${JSON.stringify(renamedTemplateName)})).then(response => response.json())`);
  await setValue("#templateWorkflowName", copyWorkflowName);
  await evaluate(`document.querySelector('#createWorkflowFromTemplate').click()`);
  await waitFor(() => evaluate(`document.querySelector('#workflowName')?.value === ${JSON.stringify(copyWorkflowName)}
    && document.querySelector('#runSummary')?.innerText.includes('已创建模板副本')
    && Boolean(document.querySelector('.node[data-id="triage_result"]'))`), "从模板创建独立画布副本");
  await evaluate(`(() => {
    const node = document.querySelector('.node[data-id="triage_result"]');
    node.focus();
    node.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true}));
  })()`);
  const outputTemplate = await waitFor(() => evaluate(`document.querySelector('#field-template')?.value || ''`), "选中副本的输出节点并打开编辑器");
  await setValue("#field-template", `${outputTemplate}\n${editMarker}`);
  const templateWorkflow = { ticket: "Urgent outage：模板副本输入验证，登录服务目前不可用。" };
  await setValue("#rootInputs", JSON.stringify(templateWorkflow, null, 2));
  await evaluate(`document.querySelector('#saveCanvasWorkflow').click()`);
  const editedCopySnapshot = await waitFor(() => evaluate(`(async () => {
    const response = await fetch('/api/canvas/workflows/' + encodeURIComponent(${JSON.stringify(copyWorkflowName)}));
    if (!response.ok) return null;
    const workflow = await response.json();
    return workflow.nodes.some(node => node.id === 'triage_result' && node.template.includes(${JSON.stringify(editMarker)}))
      ? workflow : null;
  })()`), "保存已编辑的独立副本");
  await evaluate(`document.querySelector('#runWorkflow').click()`);
  const templateRunSummary = await waitFor(() => evaluate(`(() => {
    const summary = document.querySelector('#runSummary')?.innerText || '';
    return summary.includes('已完成') || summary.includes('失败') ? summary : '';
  })()`), "运行已编辑的模板副本", 20000);
  if (!templateRunSummary.includes("已完成")) throw new Error(`模板副本运行未完成：${templateRunSummary}`);
  const templateRun = await evaluate(`(() => ({cards:[...document.querySelectorAll('#runList .timeline-step')]
    .map(card=>{card.open=true;return card.innerText;}).join(String.fromCharCode(10)),
    detail:document.querySelector('#runSummary a')?.innerText || ''}))()`);
  if (!templateRun.cards.includes("technical") || !templateRun.cards.includes("high")
      || !templateRun.cards.includes(editMarker) || !templateRun.detail.includes("查看运行详情页")) {
    throw new Error(`模板副本运行结果缺少预期分类、编辑内容或详情入口：${templateRun.cards}`);
  }
  const preserved = await evaluate(`(async () => {
    const [sourceResponse, templateResponse] = await Promise.all([
      fetch('/api/canvas/workflows/' + encodeURIComponent(${JSON.stringify(sourceWorkflowName)})),
      fetch('/api/canvas/templates/' + encodeURIComponent(${JSON.stringify(renamedTemplateName)})),
    ]);
    const source = await sourceResponse.json();
    const template = await templateResponse.json();
    return {sourceUnchanged:JSON.stringify(source) === ${JSON.stringify(JSON.stringify(sourceSnapshot))},
      templateUnchanged:JSON.stringify(template.workflow) === ${JSON.stringify(JSON.stringify(templateSnapshot.workflow))},
      copySaved:JSON.stringify(await fetch('/api/canvas/workflows/' + encodeURIComponent(${JSON.stringify(copyWorkflowName)})).then(response => response.json()))
        === ${JSON.stringify(JSON.stringify(editedCopySnapshot))}};
  })()`);
  if (!preserved.sourceUnchanged || !preserved.templateUnchanged || !preserved.copySaved) {
    throw new Error(`模板副本运行后原工作流、模板或副本保存状态不正确：${JSON.stringify(preserved)}`);
  }
  await evaluate(`document.querySelector('#deleteWorkflowTemplate').click()`);
  await waitFor(() => evaluate(`fetch('/api/canvas/templates').then(response => response.json())
    .then(names => !names.includes(${JSON.stringify(renamedTemplateName)}))`), "删除已验证的工作流模板");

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
  console.log(`浏览器 UI 冒烟验证通过：${sourceWorkflowName} → ${renamedTemplateName} → ${copyWorkflowName}（保存、浏览、重命名、编辑并运行，原工作流与模板保持不变），${copy}，${result.detail}，${detail.status}，首页收藏配置 ${favoriteConfiguration.savedName}，收藏工作流直接运行成功`);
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
