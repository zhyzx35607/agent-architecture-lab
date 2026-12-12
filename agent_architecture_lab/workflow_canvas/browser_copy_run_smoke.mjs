import { spawn } from "node:child_process";
import { access, mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { isDeepStrictEqual } from "node:util";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const [baseUrl, sourceId] = process.argv.slice(2);
if (!baseUrl || !sourceId) {
  throw new Error("用法：node browser_copy_run_smoke.mjs 工作流工作台URL 原运行");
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
const browserErrors = [];
const serverErrors = [];
const profile = await mkdtemp(join(tmpdir(), "copy-run-"));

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

function assertNoBrowserErrors() {
  if (browserErrors.length) {
    throw new Error(`浏览器控制台或运行时异常：\n${browserErrors.join("\n")}`);
  }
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
  const response = await fetch(`${debugUrl}/json/new?about:blank`, { method: "PUT" });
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
    if (message.method === "Runtime.consoleAPICalled" && message.params.type === "error") {
      const details = (message.params.args || []).map(argument => argument.value ?? argument.description ?? "").join(" ");
      browserErrors.push(`console.error: ${details || message.params.type}`);
    }
    if (message.method === "Runtime.exceptionThrown") {
      const details = message.params.exceptionDetails;
      browserErrors.push(`exception: ${details?.exception?.description || details?.text || "未知运行时异常"}`);
    }
    if (message.method === "Network.responseReceived" && message.params.response.status >= 500) {
      serverErrors.push(`HTTP ${message.params.response.status}: ${message.params.response.url}`);
    }
    if (!message.id || !pending.has(message.id)) return;
    const request = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) request.reject(new Error(message.error.message));
    else request.resolve(message.result);
  });
  function command(method, params = {}) {
    const id = ++nextId;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      socket.send(JSON.stringify({ id, method, params }));
    });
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
  await command("Network.enable");
  const pageUrl = new URL(`/runs/${encodeURIComponent(sourceId)}`, baseUrl).href;
  await command("Page.navigate", { url: pageUrl });
  try {
    await waitFor(() => evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#replayInputs"))`), "打开原运行详情", 30000);
  } catch (error) {
    const state = await evaluate(`JSON.stringify({url:location.href,readyState:document.readyState,title:document.title,body:document.body?.innerText?.slice(0,300)})`).catch(() => "无法读取页面状态");
    throw new Error(`${error.message}；页面状态：${state}${browserStderr ? `；Chromium：${browserStderr.trim().slice(-1000)}` : ""}`);
  }

  const expectedOriginalInputs = {
    name: "Original Customer",
    order: "ORD-1001",
    context: { priority: "normal", labels: ["smoke", "replay"] },
  };
  const expectedReplayInputs = {
    name: "Updated Customer",
    order: "ORD-2048",
    context: { priority: "normal", labels: ["smoke", "replay"] },
    note: "replayed from the browser",
  };
  const initialInputs = await evaluate(`JSON.parse(document.querySelector("#replayInputs").value)`);
  if (!isDeepStrictEqual(initialInputs, expectedOriginalInputs)) {
    throw new Error(`详情页未预填完整原输入：${JSON.stringify(initialInputs)}`);
  }

  await evaluate(`(() => {
    const input = document.querySelector("#replayInputs");
    input.value = ${JSON.stringify(JSON.stringify(expectedReplayInputs, null, 2))};
    input.dispatchEvent(new Event("input", {bubbles:true}));
    const button = [...document.querySelectorAll("#content button")].find(item => item.textContent.includes("检查输入并重新运行"));
    if (!button) throw new Error("找不到完整重新运行按钮");
    button.click();
  })()`);

  await waitFor(() => evaluate(`Boolean([...document.querySelectorAll("#content a")].find(link => link.textContent.includes("查看新运行")))`), "创建完整重跑记录", 30000);
  const newRunLink = await evaluate(`(() => [...document.querySelectorAll("#content a")].find(link => link.textContent.includes("查看新运行"))?.href || "")()`);
  if (!newRunLink) throw new Error("完整重跑后没有提供新运行详情链接");
  const newRunUrl = new URL(newRunLink, baseUrl);
  const replayId = decodeURIComponent(newRunUrl.pathname.split("/").pop());
  if (!replayId || replayId === sourceId) throw new Error(`重跑没有创建独立运行编号：${replayId}`);

  await evaluate(`(() => {
    const link = [...document.querySelectorAll("#content a")].find(item => item.textContent.includes("查看新运行"));
    if (!link) throw new Error("找不到新运行详情链接");
    link.click();
  })()`);
  const replayPath = `/runs/${encodeURIComponent(replayId)}`;
  await waitFor(() => evaluate(`location.pathname === ${JSON.stringify(replayPath)} && Boolean(document.querySelector("#replayInputs"))`), "打开新运行详情", 20000);
  await waitFor(() => evaluate(`document.querySelector("#status")?.textContent.includes("状态：已完成")`), "等待完整重跑完成", 30000);

  const replay = await evaluate(`fetch(${JSON.stringify(`/api/canvas/runs/${encodeURIComponent(replayId)}`)}).then(response => response.json())`);
  if (replay.id !== replayId) throw new Error(`新运行 API 返回编号不一致：${replay.id}`);
  if (replay.replayOf !== sourceId) throw new Error(`新运行没有记录来源：${replay.replayOf}`);
  if (!isDeepStrictEqual(replay.inputs, expectedReplayInputs)) {
    throw new Error(`新运行未使用编辑后的完整输入：${JSON.stringify(replay.inputs)}`);
  }
  if (replay.outputs?.result !== "Greeting: Updated Customer; order=ORD-2048") {
    throw new Error(`新运行输出与修改后的输入不符：${JSON.stringify(replay.outputs)}`);
  }
  const source = await evaluate(`fetch(${JSON.stringify(`/api/canvas/runs/${encodeURIComponent(sourceId)}`)}).then(response => response.json())`);
  if (!isDeepStrictEqual(source.inputs, expectedOriginalInputs)) throw new Error("完整重跑修改了原运行输入");
  if (source.replayOf) throw new Error("原运行被错误标记为重跑记录");

  const sourceLink = await evaluate(`(() => [...document.querySelectorAll("#content a")].find(link => link.textContent.includes("返回原运行"))?.getAttribute("href") || "")()`);
  if (sourceLink !== `/runs/${encodeURIComponent(sourceId)}`) {
    throw new Error(`新运行详情的来源链接无效：${sourceLink}`);
  }

  const compareLink = await evaluate(`(() => [...document.querySelectorAll("#content a")].find(link => link.textContent.includes("比较两次运行结果"))?.href || "")()`);
  if (!compareLink) throw new Error("新运行详情没有比较结果入口");
  const compareUrl = new URL(compareLink, baseUrl);
  const compareQuery = compareUrl.searchParams;
  if (compareUrl.pathname !== "/run-compare"
      || compareQuery.get("first") !== sourceId
      || compareQuery.get("second") !== replayId) {
    throw new Error(`运行对比入口未关联原运行和新运行：${compareLink}`);
  }
  await evaluate(`(() => [...document.querySelectorAll("#content a")].find(link => link.textContent.includes("比较两次运行结果")).click())()`);
  await waitFor(() => evaluate(`location.pathname === "/run-compare"
    && new URLSearchParams(location.search).get("first") === ${JSON.stringify(sourceId)}
    && new URLSearchParams(location.search).get("second") === ${JSON.stringify(replayId)}
    && !document.querySelector("#comparison")?.classList.contains("hidden")
    && document.querySelectorAll("#run-grid .run-card").length === 2`), "打开原、新运行比较页");
  const comparedRuns = await evaluate(`(() => {
    const cards = [...document.querySelectorAll("#run-grid .run-card")];
    const fieldValue = (card, label) => {
      const field = [...card.querySelectorAll(".field")].find(item => item.querySelector(".field-label")?.textContent === label);
      return field?.querySelector("pre")?.textContent || "";
    };
    return cards.map(card => ({
      id: card.querySelector(".run-meta")?.textContent.split(" · ")[0],
      status: card.querySelector(".badge")?.textContent,
      inputs: fieldValue(card, "运行输入"),
      outputs: fieldValue(card, "最终结果"),
    }));
  })()`);
  if (comparedRuns.length !== 2
      || comparedRuns[0].id !== sourceId
      || comparedRuns[1].id !== replayId
      || comparedRuns.some(run => run.status !== "已完成")) {
    throw new Error(`运行对比页未并排显示已完成的原、新记录：${JSON.stringify(comparedRuns)}`);
  }
  if (!isDeepStrictEqual(JSON.parse(comparedRuns[0].inputs), expectedOriginalInputs)
      || !isDeepStrictEqual(JSON.parse(comparedRuns[0].outputs), { result: "Greeting: Original Customer; order=ORD-1001" })) {
    throw new Error(`对比页中的原运行输入或结果不正确：${JSON.stringify(comparedRuns[0])}`);
  }
  if (!isDeepStrictEqual(JSON.parse(comparedRuns[1].inputs), expectedReplayInputs)
      || !isDeepStrictEqual(JSON.parse(comparedRuns[1].outputs), { result: "Greeting: Updated Customer; order=ORD-2048" })) {
    throw new Error(`对比页中的新运行输入或结果不正确：${JSON.stringify(comparedRuns[1])}`);
  }
  assertNoBrowserErrors();
  if (serverErrors.length) throw new Error(`浏览器请求收到 HTTP 5xx：\n${serverErrors.join("\n")}`);
  process.stdout.write("浏览器已编辑完整输入并创建独立运行；新旧记录输入、结果、来源链接及对比页均正确。\n");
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
