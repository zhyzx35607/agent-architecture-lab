import { spawn } from "node:child_process";
import { access, mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { join } from "node:path";

const [baseUrl, runId, temporaryRoot] = process.argv.slice(2);
if (!baseUrl || !runId || !temporaryRoot) {
  throw new Error("用法：node smoke_run_cost_view_browser.mjs 工作台URL 运行编号 临时目录");
}

async function findBrowser() {
  const home = process.env.HOME || "";
  const roots = [process.env.PLAYWRIGHT_BROWSERS_PATH, join(home, ".cache", "ms-playwright")].filter(Boolean);
  const candidates = [process.env.CHROME_BIN, "/usr/bin/chromium", "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome"];
  for (const root of [...new Set(roots)]) {
    for (const install of await readdir(root, { withFileTypes: true }).catch(() => [])) {
      if (!install.isDirectory() || !install.name.startsWith("chromium-")) continue;
      candidates.push(join(root, install.name, "chrome-linux64", "chrome"));
      candidates.push(join(root, install.name, "chrome-linux", "chrome"));
      candidates.push(join(root, install.name, "chrome-headless-shell-linux64", "chrome-headless-shell"));
    }
  }
  for (const candidate of candidates.filter(Boolean)) {
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error("未找到 Chromium，请设置 PLAYWRIGHT_BROWSERS_PATH 或 CHROME_BIN");
}

const profile = await mkdtemp(join(temporaryRoot, "run-cost-browser-"));
const sockets = new Set();
let browser;
let browserError = "";

function waitForBrowserExit(timeoutMs) {
  return new Promise(resolve => {
    if (browser.exitCode !== null || browser.signalCode !== null) {
      resolve(true);
      return;
    }
    const finish = exited => {
      clearTimeout(timer);
      browser.removeListener("exit", onExit);
      resolve(exited);
    };
    const onExit = () => finish(true);
    const timer = setTimeout(() => finish(false), timeoutMs);
    timer.unref();
    browser.once("exit", onExit);
    if (browser.exitCode !== null || browser.signalCode !== null) finish(true);
  });
}

async function waitFor(read, description, timeout = 15000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (browser && (browser.exitCode !== null || browser.signalCode !== null)) {
      throw new Error(`Chromium 在${description}前退出：${browserError.trim().slice(-800)}`);
    }
    try {
      const result = await read();
      if (result) return result;
    } catch (error) {
      if (!/Execution context was destroyed|Cannot find context|Inspected target navigated/i.test(error.message)) {
        throw error;
      }
    }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`等待超时：${description}`);
}

try {
  browser = spawn(await findBrowser(), ["--headless=new", "--no-sandbox", "--disable-gpu",
    "--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check",
    "--remote-debugging-port=0", "--user-data-dir=.", "about:blank"], {
    cwd: profile,
    stdio: ["ignore", "ignore", "pipe"],
    detached: process.platform !== "win32",
  });
  browser.stderr.setEncoding("utf8");
  browser.stderr.on("data", chunk => { browserError += chunk; });

  const portFile = join(profile, "DevToolsActivePort");
  const port = await waitFor(async () => {
    try { return (await readFile(portFile, "utf8")).split("\n")[0]; } catch { return ""; }
  }, "DevTools 启动", 30000);
  const debugUrl = `http://127.0.0.1:${port}`;
  const detailUrl = new URL(`/runs/${encodeURIComponent(runId)}`, baseUrl).href;
  const response = await fetch(`${debugUrl}/json/new?${encodeURIComponent(detailUrl)}`, { method: "PUT" });
  if (!response.ok) throw new Error(`无法创建运行详情浏览器页：HTTP ${response.status}`);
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
  await waitFor(() => evaluate(`(() => {
    const rows = document.querySelectorAll("#runCostRows tr[data-step]");
    return document.readyState === "complete" && document.querySelector("#runCostSummary") && rows.length >= 3;
  })()`), "加载步骤费用汇总");
  const detail = await (await fetch(new URL(`/api/canvas/runs/${encodeURIComponent(runId)}`, baseUrl))).json();
  const expected = {
    execution: detail.cost_summary.rows.map(row => row.step),
    step: [...detail.cost_summary.rows].sort((a, b) => a.step.localeCompare(b.step, "zh-CN")).map(row => row.step),
    cost: [...detail.cost_summary.rows].sort((a, b) => b.estimated_cost_usd - a.estimated_cost_usd).map(row => row.step),
    tokens: [...detail.cost_summary.rows].sort((a, b) => b.total_tokens - a.total_tokens).map(row => row.step),
  };
  const renderedSummary = await evaluate(`document.querySelector("#runCostSummary").innerText`);
  if (!renderedSummary.includes("总费用") || !renderedSummary.includes("USD")) {
    throw new Error("浏览器中没有显示运行总费用及币种");
  }
  for (const sortBy of ["execution", "step", "cost", "tokens"]) {
    const order = await evaluate(`(() => {
      const select = document.querySelector("#runCostSort");
      if (!select) throw new Error("找不到步骤排序控件");
      select.value = ${JSON.stringify(sortBy)};
      select.dispatchEvent(new Event("change", { bubbles: true }));
      return Array.from(document.querySelectorAll("#runCostRows tr[data-step]"), row => row.dataset.step);
    })()`);
    if (JSON.stringify(order) !== JSON.stringify(expected[sortBy])) {
      throw new Error(`${sortBy} 排序结果不正确：${JSON.stringify(order)}`);
    }
  }
  const explanation = await evaluate(`(() => {
    const row = document.querySelector('#runCostRows tr[data-step="z_draft"]');
    const disclosure = row?.querySelector("details");
    if (!disclosure) throw new Error("步骤行没有用量来源说明");
    disclosure.open = true;
    return disclosure.innerText;
  })()`);
  if (!explanation.includes("本地文本估算") || !explanation.includes("公开单价")) {
    throw new Error("步骤展开内容缺少用量来源或单价说明");
  }
  console.log("运行费用浏览器冒烟检查通过：费用总额已渲染，四种步骤排序和估算来源说明均可查看。");
} finally {
  for (const socket of sockets) socket.close();
  if (browser) {
    if (browser.exitCode === null && browser.signalCode === null) {
      const exit = waitForBrowserExit(5000);
      browser.kill("SIGTERM");
      if (!(await exit)) {
        const forcedExit = waitForBrowserExit(2000);
        browser.kill("SIGKILL");
        await forcedExit;
      }
    }
    if (process.platform !== "win32" && browser.pid) {
      try { process.kill(-browser.pid, "SIGKILL"); }
      catch (error) { if (error.code !== "ESRCH") throw error; }
    }
  }
  await rm(profile, { recursive: true, force: true });
}
