import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("../..", import.meta.url));
const sourceBaseUrl = process.argv[2];
const targetBaseUrl = process.argv[3];
if (!sourceBaseUrl || !targetBaseUrl) {
  throw new Error("用法：node browser_export_import_smoke.mjs 源项目URL 目标项目URL");
}
const sourceUrl = new URL("/canvas", sourceBaseUrl).href;
const targetUrl = new URL("/canvas", targetBaseUrl).href;

async function findBrowser() {
  const userHomePath = process.env.HOME || process.env.USERPROFILE || "";
  const cacheRoots = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    join(userHomePath, ".cache", "ms-playwright"),
    join(workspace, ".tmp", "ms-playwright"),
  ].filter(Boolean);
  const executableLayouts = process.platform === "win32"
    ? [["chrome-win64", "chrome.exe"], ["chrome-win", "chrome.exe"]]
    : process.platform === "darwin"
      ? [["chrome-mac-arm64/Chromium.app/Contents/MacOS", "Chromium"],
        ["chrome-mac/Chromium.app/Contents/MacOS", "Chromium"]]
      : [["chrome-linux64", "chrome"], ["chrome-linux", "chrome"]];
  const candidates = [process.env.CHROME_BIN];
  for (const cacheRoot of [...new Set(cacheRoots)]) {
    const installs = await readdir(cacheRoot, { withFileTypes: true }).catch(() => []);
    const chromiumInstalls = installs
      .filter(entry => entry.isDirectory() && entry.name.startsWith("chromium-"))
      .sort((left, right) => right.name.localeCompare(left.name, undefined, { numeric: true }));
    candidates.push(...chromiumInstalls.flatMap(install => executableLayouts.map(([directory, executable]) =>
      join(cacheRoot, install.name, directory, executable))));
  }
  candidates.push("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome");
  for (const candidate of candidates.filter(Boolean)) {
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error(`未找到 Chromium；请检查 PLAYWRIGHT_BROWSERS_PATH 和 CHROME_BIN`);
}

let browser;
const sockets = new Set();
async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (browser && (browser.exitCode !== null || browser.signalCode !== null)) {
      const reason = browser.exitCode === null ? `signal ${browser.signalCode}` : `exit code ${browser.exitCode}`;
      throw new Error(`Chromium exited with ${reason} before ${description}`);
    }
    const value = await read();
    if (value) return value;
    await delay(100);
  }
  throw new Error(`等待超时：${description}`);
}

// Chromium creates Unix-domain sockets inside its profile. Use POSIX /tmp even
// when TMPDIR points into a deeply nested checkout; Windows has no such limit.
const profileRoot = process.platform === "win32" ? tmpdir() : "/tmp";
const profile = await mkdtemp(join(profileRoot, "cxi-"));
const downloadDirectory = join(profile, "downloads");
await mkdir(downloadDirectory);

try {
  browser = spawn(await findBrowser(), [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
    `--user-data-dir=${join(profile, "profile")}`, "about:blank",
  ], {
    cwd: workspace,
    stdio: ["ignore", "ignore", "inherit"],
    env: { ...process.env, TMPDIR: profile, TEMP: profile, TMP: profile },
  });

  const activePortFile = join(profile, "profile", "DevToolsActivePort");
  const activePort = await waitFor(async () => {
    try { return (await readFile(activePortFile, "utf8")).split("\n")[0]; }
    catch { return ""; }
  }, "Chromium DevTools 启动", 30000);
  const portUrl = `http://127.0.0.1:${activePort}`;

  async function connect(url) {
    const response = await fetch(`${portUrl}/json/new?${encodeURIComponent(url)}`, { method: "PUT" });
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
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) reject(new Error(message.error.message));
      else resolve(message.result);
    });
    function command(method, params = {}) {
      const id = ++nextId;
      socket.send(JSON.stringify({ id, method, params }));
      return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
    }
    async function evaluate(expression) {
      const response = await command("Runtime.evaluate", {
        expression,
        awaitPromise: true,
        returnByValue: true,
        userGesture: true,
      });
      if (response.exceptionDetails) throw new Error(response.exceptionDetails.text);
      return response.result.value;
    }
    return { command, evaluate };
  }

  const source = await connect(sourceUrl);
  await source.command("Page.enable");
  await source.command("Runtime.enable");
  await source.command("Page.setDownloadBehavior", { behavior: "allow", downloadPath: downloadDirectory });
  await waitFor(() => source.evaluate(`document.readyState === 'complete' && Boolean(document.querySelector('#loadSample'))`), "打开源项目画布", 30000);
  await source.evaluate(`document.querySelector('#loadSample').click()`);
  await waitFor(() => source.evaluate(`document.querySelectorAll('.canvas .node').length === 5`), "加载源工作流示例");
  await source.evaluate(`(() => {
    const field = document.querySelector('#workflowName');
    field.value = '导出导入浏览器冒烟源工作流';
    field.dispatchEvent(new Event('input', {bubbles:true}));
    field.dispatchEvent(new Event('change', {bubbles:true}));
  })()`);
  const sourceName = "导出导入浏览器冒烟源工作流";
  await source.evaluate(`document.querySelector('#saveCanvasWorkflow').click()`);
  await waitFor(() => source.evaluate(`(() => {
    const list = document.querySelector('#savedCanvasWorkflows');
    return list?.value === ${JSON.stringify(sourceName)}
      && [...list.options].some(option => option.value === ${JSON.stringify(sourceName)});
  })()`), "保存示例工作流到源项目", 20000);
  await source.evaluate(`document.querySelector('#exportCanvasWorkflow').click()`);
  const downloadedPath = await waitFor(async () => {
    const files = await readdir(downloadDirectory).catch(() => []);
    const candidates = files.filter(name => name.endsWith(".yaml"));
    if (!candidates.length) return null;
    const filePath = join(downloadDirectory, candidates[0]);
    const fileStat = await stat(filePath).catch(() => null);
    if (!fileStat || fileStat.size === 0) return null;
    await delay(150);
    const stableStat = await stat(filePath).catch(() => null);
    return stableStat?.size === fileStat.size ? filePath : null;
  }, "等待源项目下载 YAML 配置", 20000);
  const yaml = await readFile(downloadedPath, "utf8");
  for (const fragment of ["prepare_ticket", "classify_ticket", "triage_result", "from: prepare_ticket", "to: triage_result", "field: priority", "criteria:"]) {
    if (!yaml.includes(fragment)) throw new Error(`下载的 YAML 缺少工作流节点、连接或参数：${fragment}`);
  }
  // yaml.safe_dump may emit a multiline quoted string instead of a block
  // scalar. Preserve line endings and remove the value through the next node
  // field, independent of the YAML scalar style.
  const yamlLines = yaml.split(/(?<=\n)/);
  const lineText = line => line.replace(/\r?\n$/, "");
  const nodeStart = yamlLines.findIndex(line =>
    /^([ \t]*)-[ \t]+id:[ \t]*triage_result[ \t]*$/.test(lineText(line)));
  if (nodeStart < 0) throw new Error("导出文件中没有找到 triage_result 节点");
  const nodeHeader = /^([ \t]*)-[ \t]+id:/.exec(lineText(yamlLines[nodeStart]));
  const listIndent = nodeHeader[1];
  let nodeEnd = yamlLines.length;
  for (let index = nodeStart + 1; index < yamlLines.length; index += 1) {
    const content = lineText(yamlLines[index]);
    const nextSequenceItem = content.startsWith(listIndent)
      && /^-[ \t]+/.test(content.slice(listIndent.length));
    if (nextSequenceItem || /^[A-Za-z_][\w-]*:[ \t]*/.test(content)) {
      nodeEnd = index;
      break;
    }
  }
  const templateIndex = yamlLines.findIndex((line, index) => {
    if (index <= nodeStart || index >= nodeEnd) return false;
    return /^[ \t]+template:/.test(lineText(line));
  });
  if (templateIndex < 0) throw new Error("无法从导出文件构造缺少输出模板的预览案例");
  const templateIndent = /^([ \t]+)template:/.exec(lineText(yamlLines[templateIndex]))[1].length;
  let templateEnd = templateIndex + 1;
  while (templateEnd < nodeEnd) {
    const content = lineText(yamlLines[templateEnd]);
    const indentation = /^[ \t]*/.exec(content)[0].length;
    if (content.trim() && indentation <= templateIndent) break;
    templateEnd += 1;
  }
  const incompleteYaml = yamlLines.slice(0, templateIndex).concat(yamlLines.slice(templateEnd)).join("");
  const incompletePath = join(downloadDirectory, "workflow-missing-required.yaml");
  await writeFile(incompletePath, incompleteYaml, "utf8");

  const target = await connect(targetUrl);
  await target.command("Page.enable");
  await target.command("Runtime.enable");
  await target.command("DOM.enable");
  await waitFor(() => target.evaluate(`document.readyState === 'complete' && Boolean(document.querySelector('#importCanvasWorkflow'))`), "打开目标项目画布", 30000);
  await target.evaluate(`document.querySelector('#importCanvasWorkflow').click()`);
  const documentNodeId = await target.command("DOM.getDocument", { depth: -1 });
  const fileInput = await target.command("DOM.querySelector", {
    nodeId: documentNodeId.root.nodeId,
    selector: "#workflowImportFile",
  });
  if (!fileInput.nodeId) throw new Error("目标项目没有工作流文件输入框");
  await target.command("DOM.setFileInputFiles", { files: [incompletePath], nodeId: fileInput.nodeId });

  const preview = await waitFor(() => target.evaluate(`(() => {
    const dialog = document.querySelector('#workflowImportDialog');
    const summary = document.querySelector('#workflowImportSummary')?.textContent || '';
    const nodes = document.querySelectorAll('#workflowImportPreview .workflow-import-node').length;
    const edges = document.querySelectorAll('#workflowImportPreview svg.edges path.edge').length;
    const missing = document.querySelector('#workflowImportMissing')?.textContent || '';
    return dialog?.open && summary.includes('5 个步骤') && summary.includes('4 条连接') && nodes === 5 && edges === 4
      && missing.includes('缺少 1 项必填配置') && missing.includes('triage_result') && missing.includes('输出模板')
      ? { summary, missing, nodes, edges } : null;
  })()`), "目标项目显示完整导入预览", 20000);

  const copyName = "跨项目导入副本-浏览器冒烟";
  await target.evaluate(`(() => {
    const field = document.querySelector('#workflowImportName');
    field.value = ${JSON.stringify(copyName)};
    field.dispatchEvent(new Event('input', {bubbles:true}));
    field.dispatchEvent(new Event('change', {bubbles:true}));
  })()`);
  const nodeSelector = `(() => [...document.querySelectorAll('#workflowImportPreview .workflow-import-node')]
    .find(node => node.querySelector('.node-id')?.textContent === 'triage_result'))()`;
  await target.evaluate(`${nodeSelector}?.click()`);
  await waitFor(() => target.evaluate(`(() => {
    try { return JSON.parse(document.querySelector('#workflowImportNodeConfig').value).id === 'triage_result'; }
    catch { return false; }
  })()`), "选择导入预览中的 triage_result 节点");
  const editMarker = "Import preview edit marker: browser-smoke-adjusted";
  await target.evaluate(`(() => {
    const editor = document.querySelector('#workflowImportNodeConfig');
    const node = JSON.parse(editor.value);
    node.template = 'Support triage\\n==============\\n{{review_triage}}\\n${editMarker}';
    editor.value = JSON.stringify(node, null, 2);
    editor.dispatchEvent(new Event('input', {bubbles:true}));
    document.querySelector('#applyWorkflowImportNode').click();
  })()`);
  const applied = await target.evaluate(`(() => {
    const node = ${nodeSelector};
    if (!node) return null;
    node.click();
    return JSON.parse(document.querySelector('#workflowImportNodeConfig').value);
  })()`);
  if (applied?.id !== "triage_result" || !applied.template?.includes(editMarker)) {
    throw new Error(`导入预览中的节点参数编辑未能保存：${JSON.stringify(applied)}`);
  }
  const requirements = await waitFor(() => target.evaluate(`(() => {
    const missing = document.querySelector('#workflowImportMissing')?.textContent || '';
    return missing.includes('必填配置检查通过') ? missing : null;
  })()`), "补齐输出模板后更新必填配置检查");
  await target.evaluate(`document.querySelector('#confirmWorkflowImport').click()`);
  const importedGraph = await waitFor(() => target.evaluate(`(() => {
    const dialog = document.querySelector('#workflowImportDialog');
    const nodes = document.querySelectorAll('.canvas .node').length;
    const edges = document.querySelectorAll('.canvas svg.edges path.edge').length;
    const name = document.querySelector('#workflowName')?.value || '';
    return !dialog?.open && name === ${JSON.stringify(copyName)} && nodes === 5 && edges === 4 ? { name, nodes, edges } : null;
  })()`), "确认导入并还原画布节点与连线", 20000);

  const sourceWorkflow = await source.evaluate(`fetch('/api/canvas/workflows/' + encodeURIComponent(${JSON.stringify(sourceName)}))
    .then(response => response.ok ? response.json() : Promise.reject(new Error('无法读取源工作流')))`);
  const savedCopy = await target.evaluate(`fetch('/api/canvas/workflows/' + encodeURIComponent(${JSON.stringify(copyName)}))
    .then(response => response.ok ? response.json() : Promise.reject(new Error('无法读取导入副本')))`);
  if (sourceWorkflow.name !== sourceName || savedCopy.name !== copyName
      || sourceWorkflow.nodes.length !== 5 || savedCopy.nodes.length !== 5
      || sourceWorkflow.edges.length !== 4 || savedCopy.edges.length !== 4
      || !savedCopy.nodes.find(node => node.id === "triage_result")?.template?.includes(editMarker)
      || sourceWorkflow.nodes.find(node => node.id === "triage_result")?.template?.includes(editMarker)) {
    throw new Error("源项目与目标副本的保存内容未保持独立：" + JSON.stringify({
      source: sourceWorkflow,
      copy: savedCopy,
    }));
  }

  await target.evaluate(`(() => {
    const field = document.querySelector('#rootInputs');
    field.value = JSON.stringify({ticket:'Urgent production outage: the API is down and blocking customers.'}, null, 2);
    field.dispatchEvent(new Event('input', {bubbles:true}));
    field.dispatchEvent(new Event('change', {bubbles:true}));
    document.querySelector('#runWorkflow').click();
  })()`);
  const run = await waitFor(() => target.evaluate(`(() => {
    const summary = document.querySelector('#runSummary')?.textContent || '';
    const step = [...document.querySelectorAll('#runList .timeline-step')]
      .find(card => card.querySelector('.timeline-title strong')?.textContent.includes('triage_result'));
    const outputSection = [...(step?.querySelectorAll('.timeline-section') || [])]
      .find(section => section.querySelector('h3')?.textContent === '节点输出');
    const result = outputSection?.querySelector('pre')?.textContent || '';
    return summary.includes('已完成') && result.includes('technical') && result.includes('high') && result.includes(${JSON.stringify(editMarker)})
      ? { summary, result } : null;
  })()`), "现有执行器完成并输出编辑后的工单分类", 30000);

  process.stdout.write(`${JSON.stringify({
    sourceUrl,
    targetUrl,
    downloadedFilename: downloadedPath.split(/[\\/]/).at(-1),
    downloadedBytes: Buffer.byteLength(yaml),
    missingRequiredPreview: preview.missing,
    requirementsAfterEdit: requirements,
    previewNodeCount: preview.nodes,
    previewConnectionCount: preview.edges,
    copiedName: importedGraph.name,
    importedNodeCount: importedGraph.nodes,
    importedConnectionCount: importedGraph.edges,
    editedField: "triage_result.template",
    runSummary: run.summary,
    result: run.result,
  })}\n`);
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
