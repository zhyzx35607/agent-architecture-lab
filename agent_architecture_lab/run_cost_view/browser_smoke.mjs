import { spawn } from "node:child_process";
import { access, mkdir, mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const workspace = fileURLToPath(new URL("../..", import.meta.url));
const [baseUrl, pricedId, unpricedId, expectedJson] = process.argv.slice(2);
if (!baseUrl || !pricedId || !unpricedId || !expectedJson) {
  throw new Error("用法：node browser_smoke.mjs 工作流工作台URL 已定价运行编号 未定价运行编号 排序预期JSON");
}
const expected = JSON.parse(expectedJson);

async function findBrowser() {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  const roots = [process.env.PLAYWRIGHT_BROWSERS_PATH, join(home, ".cache", "ms-playwright")].filter(Boolean);
  const candidates = [process.env.CHROME_BIN, "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"];
  for (const root of [...new Set(roots)]) {
    for (const install of await readdir(root, { withFileTypes: true }).catch(() => [])) {
      if (!install.isDirectory() || !install.name.startsWith("chromium-")) continue;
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
let profile;
const workspaceRoot = join(workspace, ".verify-temp");
await mkdir(workspaceRoot, { recursive: true });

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

async function main() {
  profile = await mkdtemp(join(workspaceRoot, "cost-view-"));
  browser = spawn(await findBrowser(), [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
    `--user-data-dir=${profile}`, "about:blank",
  ], { cwd: profile, stdio: ["ignore", "ignore", "pipe"],
    detached: process.platform !== "win32",
    env: { ...process.env, HOME: profile, USERPROFILE: profile, TMPDIR: ".", TEMP: ".", TMP: "." } });
  browser.stderr.setEncoding("utf8");
  browser.stderr.on("data", chunk => { browserStderr += chunk; });

  const activePortFile = join(profile, "DevToolsActivePort");
  const port = await waitFor(async () => {
    try { return (await readFile(activePortFile, "utf8")).split("\n")[0]; } catch { return ""; }
  }, "Chromium DevTools 启动", 30000);
  const debugUrl = `http://127.0.0.1:${port}`;
  const response = await fetch(`${debugUrl}/json/new?${encodeURIComponent("about:blank")}`, { method: "PUT" });
  if (!response.ok) throw new Error(`无法创建浏览器页面：${response.status}`);
  const target = await response.json();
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
    const result = await command("Runtime.evaluate", {
      expression, awaitPromise: true, returnByValue: true, userGesture: true,
    });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  }
  async function openRun(runId) {
    const path = `/runs/${runId}`;
    await command("Page.navigate", { url: new URL(path, baseUrl).href });
    await waitFor(() => evaluate(
      `location.pathname === ${JSON.stringify(path)} && Boolean(document.querySelector("#stepUsageSummary"))`,
    ), `打开运行详情 ${runId}`, 20000);
  }

  await command("Page.enable");
  await command("Runtime.enable");
  await openRun(pricedId);
  const pricedPage = await evaluate(`(() => {
    const section = document.querySelector("#stepUsageSummary");
    const total = section.querySelector(".usage-total")?.textContent || "";
    const rows = [...section.querySelectorAll("#usageRows tbody tr")].map(row => [...row.cells].map(cell => cell.innerText));
    return {title:section.querySelector("h2")?.textContent,total,rows};
  })()`);
  if (pricedPage.title !== "步骤用量与费用" || !pricedPage.total.includes("预计总费用：")
      || !/\$\d+\.\d+/.test(pricedPage.total) || pricedPage.total.includes("无法估价")) {
    throw new Error(`详情页没有展示完整的预计总费用：${JSON.stringify(pricedPage)}`);
  }
  const sourceText = pricedPage.rows.flat().join(" ");
  if (pricedPage.rows.length !== 2 || !sourceText.includes("按内容估算用量")
      || !sourceText.includes("离线预览") || !sourceText.includes("内置 OpenAI 公开标准价目")) {
    throw new Error(`详情页没有展示步骤用量来源和价目来源：${JSON.stringify(pricedPage.rows)}`);
  }

  for (const [sort, order] of [["cost", expected.cost], ["tokens", expected.tokens], ["step", expected.step]]) {
    const actual = await evaluate(`(() => {
      const select = document.querySelector("#usageSort");
      select.value = ${JSON.stringify(sort)};
      select.dispatchEvent(new Event("change", {bubbles:true}));
      return [...document.querySelectorAll("#usageRows tbody tr")].map(row => row.cells[0].innerText);
    })()`);
    if (JSON.stringify(actual) !== JSON.stringify(order)) {
      throw new Error(`${sort} 排序与步骤汇总不一致：实际 ${actual.join("、")}，预期 ${order.join("、")}`);
    }
  }

  await openRun(unpricedId);
  const unpricedPage = await evaluate(`(() => {
    const section = document.querySelector("#stepUsageSummary");
    return {text:section.innerText, rows:[...section.querySelectorAll("#usageRows tbody tr")].map(row=>row.innerText)};
  })()`);
  if (!unpricedPage.text.includes("部分步骤缺少价格，无法完整汇总")
      || !unpricedPage.text.includes("无法估价的步骤：unknown_model")
      || !unpricedPage.rows.join(" ").includes("未找到该模型的价格")
      || !unpricedPage.rows.join(" ").includes("按内容估算用量")) {
    throw new Error(`详情页没有解释未知价目模型的费用限制：${JSON.stringify(unpricedPage)}`);
  }
  console.log("Chromium 详情页检查通过：步骤用量来源、费用总计、三种排序及未知价目提示均可见。");
}

try {
  await main();
} catch (error) {
  throw new Error(`${error.message}${browserStderr ? `；Chromium：${browserStderr.trim().slice(-1000)}` : ""}`);
} finally {
  if (socket) socket.close();
  if (browser) {
    const signalBrowser = signal => {
      try {
        if (process.platform === "win32") browser.kill(signal);
        else process.kill(-browser.pid, signal);
      } catch (error) {
        if (error.code !== "ESRCH") throw error;
      }
    };
    const browserGroupRunning = () => {
      if (process.platform === "win32") return browser.exitCode === null && browser.signalCode === null;
      try { process.kill(-browser.pid, 0); return true; }
      catch (error) { if (error.code === "ESRCH") return false; throw error; }
    };
    const waitForBrowserGroup = async timeout => {
      const deadline = Date.now() + timeout;
      while (browserGroupRunning() && Date.now() < deadline) await delay(50);
      return !browserGroupRunning();
    };
    signalBrowser("SIGTERM");
    if (!await waitForBrowserGroup(3000)) {
      signalBrowser("SIGKILL");
      await waitForBrowserGroup(3000);
    }
  }
  if (profile) await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
}
