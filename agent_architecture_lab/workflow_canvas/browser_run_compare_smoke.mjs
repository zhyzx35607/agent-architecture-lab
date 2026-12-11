import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("../..", import.meta.url));
const [baseUrl, firstId, secondId, revisedId] = process.argv.slice(2);
if (!baseUrl || !firstId || !secondId || !revisedId) {
  throw new Error("用法：node browser_run_compare_smoke.mjs 工作流工作台URL 第一次运行 第二次运行 修订版运行");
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
      }
    }
  }
  for (const candidate of candidates.filter(Boolean)) {
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error("未找到 Chromium，请运行 npx --yes playwright install chromium");
}

function check(condition, message) {
  if (!condition) throw new Error(message);
}

function formattedValue(value) {
  if (value === undefined) return "无记录";
  if (value === null) return "无输出";
  if (typeof value === "string") return value || "（空）";
  return JSON.stringify(value, null, 2);
}

const comparisonUrl = new URL("/api/run-comparison", baseUrl);
comparisonUrl.search = new URLSearchParams({ first: firstId, second: secondId });
const response = await fetch(comparisonUrl);
const comparison = await response.json();
if (!response.ok) throw new Error(comparison.error || "无法读取运行对比记录");

let browser;
let browserStderr = "";
const sockets = new Set();
const verifyRoot = join(workspace, ".verify-temp");
await mkdir(verifyRoot, { recursive: true });
const profile = await mkdtemp(join(verifyRoot, "rc-"));

async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (browser && (browser.exitCode !== null || browser.signalCode !== null)) {
      throw new Error(`Chromium 在${description}前退出：${browserStderr.slice(-800)}`);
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
  ], { cwd: profile, stdio: ["ignore", "ignore", "pipe"],
    env: { ...process.env, HOME: profile, USERPROFILE: profile, TMPDIR: ".", TEMP: ".", TMP: "." } });
  browser.stderr.setEncoding("utf8");
  browser.stderr.on("data", chunk => { browserStderr += chunk; });

  const activePortFile = join(profile, "DevToolsActivePort");
  const port = await waitFor(async () => {
    try { return (await readFile(activePortFile, "utf8")).split("\n")[0]; } catch { return ""; }
  }, "Chromium DevTools 启动", 30000);
  const debugUrl = `http://127.0.0.1:${port}`;
  const pageUrl = new URL("/", baseUrl).href;
  const targetResponse = await fetch(`${debugUrl}/json/new?${encodeURIComponent(pageUrl)}`, { method: "PUT" });
  if (!targetResponse.ok) throw new Error(`无法创建浏览器页面：${targetResponse.status}`);
  const target = await targetResponse.json();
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
    const result = await command("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text || "浏览器页面脚本出错");
    return result.result.value;
  }

  await command("Page.enable");
  await command("Runtime.enable");
  await waitFor(() => evaluate(`document.readyState === "complete"`), "工作台打开");
  await waitFor(() => evaluate(`document.querySelector("#run-history-status")?.textContent.includes("完整运行记录")`), "加载运行历史");

  const firstAvailable = await evaluate(`Array.from(document.querySelector("#compare-first").options).some(option => option.value === ${JSON.stringify(firstId)})`);
  check(firstAvailable, "第一次运行没有出现在工作台历史选择框中");
  await evaluate(`(() => {
    const select = document.querySelector("#compare-first");
    select.value = ${JSON.stringify(firstId)};
    select.dispatchEvent(new Event("change", {bubbles:true}));
  })()`);
  await waitFor(() => evaluate(`Array.from(document.querySelector("#compare-second").options).some(option => option.value === ${JSON.stringify(secondId)})`), "筛选同一工作流的第二次运行");
  await evaluate(`(() => {
    const select = document.querySelector("#compare-second");
    select.value = ${JSON.stringify(secondId)};
    select.dispatchEvent(new Event("change", {bubbles:true}));
  })()`);
  const buttonEnabled = await evaluate(`!document.querySelector("#compare-runs").disabled`);
  check(buttonEnabled, "选择两次同一工作流运行后比较按钮仍不可用");
  await evaluate(`document.querySelector("#compare-runs").click()`);
  await waitFor(() => evaluate(`location.pathname === "/run-compare" && new URLSearchParams(location.search).get("first") === ${JSON.stringify(firstId)} && new URLSearchParams(location.search).get("second") === ${JSON.stringify(secondId)}`), "打开所选运行的对比页");
  await waitFor(() => evaluate(`!document.querySelector("#comparison")?.classList.contains("hidden") && document.querySelectorAll("#step-list .step-row").length === ${comparison.steps.length}`), "渲染运行与步骤对比");

  const rendered = await evaluate(`(() => {
    const cards = Array.from(document.querySelectorAll("#run-grid .run-card"));
    const fieldValue = (parent, label) => {
      const field = Array.from(parent.querySelectorAll(".field")).find(item => item.querySelector(".field-label")?.textContent === label);
      return field?.querySelector("pre")?.textContent ?? field?.querySelector(".duration")?.textContent ?? field?.textContent ?? "";
    };
    const runs = cards.map(card => ({
      status: card.querySelector(".badge")?.textContent,
      elapsedLabel: card.querySelector(".field-label")?.textContent,
      elapsedText: card.querySelector(".field")?.textContent.trim(),
      inputs: fieldValue(card, "运行输入"),
      outputs: fieldValue(card, "最终结果"),
    }));
    const steps = Array.from(document.querySelectorAll("#step-list .step-row")).map(row => ({
      id: row.querySelector(".step-row-head strong")?.textContent,
      change: row.querySelector(".step-row-head .change")?.textContent,
      sides: Array.from(row.querySelectorAll(".step-side")).map(side => ({
        status: side.querySelector(".badge")?.textContent,
        duration: side.querySelector(".duration")?.textContent,
        input: fieldValue(side, "步骤输入"),
        output: fieldValue(side, "输出摘要"),
      })),
    }));
    return {status: document.querySelector("#page-status")?.textContent, runs, steps};
  })()`);

  check(rendered.runs.length === 2 && rendered.steps.length === comparison.steps.length, "对比页没有并排显示两次运行和全部步骤");
  for (let index = 0; index < 2; index += 1) {
    const expected = comparison[index === 0 ? "first" : "second"];
    const actual = rendered.runs[index];
    check(actual.status === "已完成", `第 ${index + 1} 次运行状态显示不正确`);
    check(JSON.stringify(JSON.parse(actual.inputs)) === JSON.stringify(expected.inputs), `第 ${index + 1} 次运行输入显示不正确`);
    check(JSON.stringify(JSON.parse(actual.outputs)) === JSON.stringify(expected.outputs), `第 ${index + 1} 次运行最终结果显示不正确`);
    const duration = actual.elapsedText.match(/([0-9.]+) 毫秒/);
    const side = index === 0 ? "first" : "second";
    const stepDurations = comparison.steps.map(step => step[side]?.duration_ms).filter(value => typeof value === "number");
    const expectedDuration = typeof expected.duration_ms === "number"
      ? expected.duration_ms
      : Math.round(stepDurations.reduce((sum, value) => sum + value, 0) * 100) / 100;
    check(duration && Number(duration[1]) === expectedDuration, `第 ${index + 1} 次运行耗时显示不正确`);
  }

  for (let index = 0; index < comparison.steps.length; index += 1) {
    const expected = comparison.steps[index];
    const actual = rendered.steps[index];
    check(actual.id === expected.id && actual.change === "结果变化", `步骤差异标记不正确：${expected.id}`);
    check(actual.sides.length === 2, `步骤没有并排显示两次结果：${expected.id}`);
    for (const [sideIndex, key] of ["first", "second"].entries()) {
      const sideExpected = expected[key];
      const sideActual = actual.sides[sideIndex];
      check(sideActual.status === "已完成", `步骤状态显示不正确：${expected.id}`);
      check(JSON.stringify(JSON.parse(sideActual.input)) === JSON.stringify(sideExpected.input), `步骤输入显示不正确：${expected.id}`);
      check(sideActual.output === formattedValue(sideExpected.output), `步骤输出显示不正确：${expected.id}`);
      check(sideActual.duration === `${sideExpected.duration_ms} 毫秒`, `步骤耗时显示不正确：${expected.id}`);
    }
  }

  await command("Page.navigate", {url: pageUrl});
  await waitFor(() => evaluate(`location.pathname === "/" && document.readyState === "complete"`), "返回工作台验证步骤增删标记");
  await waitFor(() => evaluate(`document.querySelector("#run-history-status")?.textContent.includes("完整运行记录")`), "重新加载运行历史");
  const revisedAvailable = await evaluate(`Array.from(document.querySelector("#compare-first").options).some(option => option.value === ${JSON.stringify(revisedId)})`);
  check(revisedAvailable, "修订版运行没有出现在工作台历史选择框中");
  await evaluate(`(() => {
    const first = document.querySelector("#compare-first");
    first.value = ${JSON.stringify(firstId)};
    first.dispatchEvent(new Event("change", {bubbles:true}));
  })()`);
  await waitFor(() => evaluate(`Array.from(document.querySelector("#compare-second").options).some(option => option.value === ${JSON.stringify(revisedId)})`), "筛选同一工作流的修订版运行");
  await evaluate(`(() => {
    const second = document.querySelector("#compare-second");
    second.value = ${JSON.stringify(revisedId)};
    second.dispatchEvent(new Event("change", {bubbles:true}));
    document.querySelector("#compare-runs").click();
  })()`);
  await waitFor(() => evaluate(`location.pathname === "/run-compare" && new URLSearchParams(location.search).get("second") === ${JSON.stringify(revisedId)}`), "打开修订版运行对比页");
  const revisionMarkers = await waitFor(() => evaluate(`!document.querySelector("#comparison")?.classList.contains("hidden") && Array.from(document.querySelectorAll("#step-list .step-row")).map(row => ({id:row.querySelector(".step-row-head strong")?.textContent, marker:row.querySelector(".change")?.textContent}))`), "显示步骤新增和删除标记");
  check(revisionMarkers.some(row => row.id === "save_handoff" && row.marker === "已删除"), "对比页没有显示已删除步骤标记");
  check(revisionMarkers.some(row => row.id === "added_probe" && row.marker === "新增步骤"), "对比页没有显示新增步骤标记");
  process.stdout.write("浏览器已从工作台历史选择两次不同输入的运行并核对结果字段，同时验证结果变化、新增步骤和已删除步骤标记。\n");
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
