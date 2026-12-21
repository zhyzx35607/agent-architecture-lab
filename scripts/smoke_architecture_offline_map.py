"""通过已安装的命令行入口验证离线架构地图、中文内容与浏览器交互。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path("examples/offline_architecture/architecture.json")
AGENTS = (
    ("调度助手", "将任务分派给分析或执行角色。"),
    ("分析助手", "整理输入并提交分析结果。"),
    ("执行助手", "处理任务并请求复核。"),
    ("复核助手", "检查执行结果，必要时退回执行。"),
    ("汇总助手", "整理分析结果供后续查看。"),
    ("归档助手", "配置未提供职责说明。"),
)
EDGES = ((0, 1), (0, 2), (1, 4), (2, 3), (3, 2))
EMPTY_SELECTION = "尚未选择角色。请选择图中的节点，查看职责及直接交接关系。"
EMPTY_UPSTREAM = "没有角色在配置中显式声明向此角色交接。"
EMPTY_DOWNSTREAM = "此角色未在配置中显式声明任何直接交接目标。"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _relative(path: Path) -> str:
    try:
        return Path(os.path.relpath(path, ROOT)).as_posix()
    except ValueError:
        return str(path)


def _sanitize(value: object, temporary: Path) -> object:
    if isinstance(value, dict):
        return {str(key): _sanitize(item, temporary) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_sanitize(item, temporary) for item in value]
    if not isinstance(value, str):
        return value
    sanitized = re.sub(
        r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s<>\"')]+",
        lambda match: (
            "architecture.html"
            + ("#handoff-arrow" if "#handoff-arrow" in match.group() else "")
            if match.group().lower().startswith("file://")
            else "[blocked-external-url]"
        ),
        value,
    )
    for path, replacement in (
        (temporary, "[artifacts]"),
        (ROOT, "[repository]"),
        (Path(sys.prefix), "[python-environment]"),
        (Path.home(), "[home]"),
    ):
        for spelling in {str(path), path.as_posix()}:
            sanitized = sanitized.replace(spelling, replacement)
    sanitized = re.sub(r"\b[A-Za-z]:[\\/][^\s<>\"']+", "[local-path]", sanitized)
    return re.sub(r"(?<![\w.:/\\-])/(?:[^\s<>\"'()]+)", "[local-path]", sanitized)


def _find_cli() -> str:
    preferred = (
        Path(sys.executable).parent,
        Path(sys.prefix) / "Scripts",
        Path(sys.prefix) / "bin",
    )
    search_path = os.pathsep.join(
        [*(str(directory) for directory in preferred), os.environ.get("PATH", "")]
    )
    executable = shutil.which("agent-architecture", path=search_path)
    _require(
        executable is not None,
        "未找到已安装的 agent-architecture 命令，请先在当前 Python 环境中安装本项目。",
    )
    return str(executable)


def _export_html(temporary: Path, report: dict, config: Path = CONFIG, verify_fixture: bool = True) -> Path:
    executable = _find_cli()
    html_path = temporary / "architecture.html"
    command = [
        executable,
        "export-architecture",
        "--format",
        "html",
        "--config",
        _relative(config) if config.is_absolute() else config.as_posix(),
        "--output",
        _relative(html_path),
    ]
    report["command"] = [Path(executable).name, *command[1:]]
    report["command"][-1] = html_path.name
    if config != CONFIG:
        report["command"][-3] = config.name
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        timeout=60,
        check=False,
    )
    report["cli"] = {
        "returncode": completed.returncode,
        "stdout": completed.stdout.replace(command[-1], html_path.name),
        "stderr": completed.stderr.replace(command[-1], html_path.name),
    }
    _require(completed.returncode == 0, "已安装的 HTML 导出命令执行失败。")
    _require(html_path.is_file(), "HTML 导出命令未生成输出文件。")
    html = html_path.read_bytes().decode("utf-8", errors="strict")
    _require(html.startswith("<!doctype html>"), "导出结果不是完整的 HTML 文档。")
    if verify_fixture:
        for name, responsibility in AGENTS:
            _require(name in html and responsibility in html, "UTF-8 导出丢失了示例中的中文文本。")
    report["utf8_html"] = True
    return html_path


def _chromium_candidates() -> list[Path]:
    candidates = []
    configured_binary = os.environ.get("CHROME_BIN")
    if configured_binary:
        candidates.append(Path(configured_binary).expanduser())
    roots = [
        Path.home() / ".cache" / "ms-playwright",
        Path.home() / "Library" / "Caches" / "ms-playwright",
    ]
    configured_root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured_root and configured_root != "0":
        roots.insert(0, Path(configured_root).expanduser())
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    patterns = (
        "chromium-*/chrome-linux*/chrome",
        "chromium-*/chrome-win*/chrome.exe",
        "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
        "chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell",
        "chromium_headless_shell-*/chrome-headless-shell-win*/chrome-headless-shell.exe",
        "chromium_headless_shell-*/chrome-linux*/headless_shell",
        "chromium_headless_shell-*/chrome-win*/headless_shell.exe",
    )
    for root in roots:
        for pattern in patterns:
            candidates.extend(sorted(root.glob(pattern), reverse=True))
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        executable = shutil.which(name)
        if executable:
            candidates.append(Path(executable))
    return list(dict.fromkeys(candidate for candidate in candidates if candidate.is_file()))


def _launch_browser(playwright, report: dict):
    try:
        browser = playwright.chromium.launch(headless=True)
        report["chromium"] = {"source": "playwright-default"}
        return browser
    except Exception as error:
        last_error = error
    for candidate in _chromium_candidates():
        try:
            browser = playwright.chromium.launch(headless=True, executable_path=str(candidate))
            report["chromium"] = {"source": "preinstalled-fallback", "binary": candidate.name}
            return browser
        except Exception as error:
            last_error = error
    raise RuntimeError(
        "无法启动已安装的 Chromium，请先为当前 Python Playwright 环境准备浏览器；"
        f"此脚本不会下载浏览器。{last_error}"
    ) from None


def _verify_malicious_text(page, report: dict) -> None:
    payload = '<script>window.__offlineMapInjected=true</script><img src="https://offline.invalid/injected" onerror="window.__offlineMapInjected=true">'
    configuration = json.loads((ROOT / CONFIG).read_text(encoding="utf-8"))
    configuration["agents"][0]["role"] = payload
    with tempfile.TemporaryDirectory(prefix="architecture-offline-text-") as directory:
        temporary = Path(directory)
        config = temporary / "malicious-text.json"
        config.write_text(json.dumps(configuration, ensure_ascii=False), encoding="utf-8")
        export = {}
        html_path = _export_html(temporary, export, config, verify_fixture=False)
        page.goto(html_path.as_uri(), wait_until="load")
        node = page.locator("button.role-node").first
        _require(node.locator("span").inner_text() == payload, "恶意职责未按纯文本显示在节点中。")
        node.click()
        _require(page.locator(".detail-group").first.locator("p").inner_text() == payload, "恶意职责未按纯文本显示在详情中。")
        _require(page.evaluate("window.__offlineMapInjected === undefined"), "职责中的脚本被执行。")
        _require(page.locator("img").count() == 0, "职责中的 HTML 被解析为元素。")
        report["malicious_responsibility_as_text"] = True


def _state(page) -> dict:
    return page.evaluate(
        """() => {
          const details = document.querySelector('#details');
          const groups = {};
          for (const group of details.querySelectorAll('.detail-group')) {
            groups[group.querySelector('h3').textContent] = {
              names: [...group.querySelectorAll('li')].map(item => item.textContent),
              paragraph: group.querySelector('p')?.textContent ?? null
            };
          }
          return {
            name: details.querySelector('.details-name')?.textContent ?? null,
            text: details.textContent,
            groups,
            selected: [...document.querySelectorAll('.role-node')]
              .map((button, index) => button.getAttribute('aria-pressed') === 'true' ? index : null)
              .filter(index => index !== null),
            clearDisabled: document.querySelector('#clear-selection').disabled,
            status: document.querySelector('#graph-status').textContent,
            edges: [...document.querySelectorAll('path.connection')].map(path => ({
              source: Number(path.dataset.source), target: Number(path.dataset.target),
              active: path.classList.contains('active'), muted: path.classList.contains('muted')
            }))
          };
        }"""
    )


def _verify_state(page, selected: int | None, report: dict, action: str) -> None:
    state = _state(page)
    _require(state["selected"] == ([] if selected is None else [selected]), f"操作 {action} 后角色按下状态错误。")
    _require(state["clearDisabled"] == (selected is None), f"操作 {action} 后清除按钮状态错误。")
    if selected is None:
        _require(state["name"] is None and state["text"] == EMPTY_SELECTION, f"操作 {action} 后详情未重置。")
        _require(not state["groups"], f"操作 {action} 后仍残留旧的详情分组。")
        if action != "initial":
            _require(state["status"] == "已清除角色选择。", "清除操作未播报状态。")
    else:
        name, responsibility = AGENTS[selected]
        _require(state["name"] == name, f"操作 {action} 后角色详情错误。")
        _require(state["status"] == f"已选择角色：{name}。", "角色选择未播报状态。")
        _require(state["groups"].get("职责描述") == {"names": [], "paragraph": responsibility}, "职责详情与中文示例不一致。")
        for label, indices, empty_message in (
            ("直接上游", [source for source, target in EDGES if target == selected], EMPTY_UPSTREAM),
            ("直接下游", [target for source, target in EDGES if source == selected], EMPTY_DOWNSTREAM),
        ):
            names = [AGENTS[index][0] for index in indices]
            _require(state["groups"].get(label) == {"names": names, "paragraph": None if names else empty_message}, f"操作 {action} 后{label}不正确，必须仅包含直接关系。")
    for edge in state["edges"]:
        connected = selected is not None and selected in (edge["source"], edge["target"])
        _require(edge["active"] == connected, f"操作 {action} 后关系高亮错误。")
        _require(edge["muted"] == (selected is not None and not connected), f"操作 {action} 后无关关系的弱化状态错误。")
    report["interactions"].append({"action": action, **state})


def _verify_edges(page, report: dict) -> None:
    edges = page.locator("path.connection").evaluate_all(
        """paths => paths.map(path => {
          const length = path.getTotalLength();
          const start = path.getPointAtLength(0);
          const end = path.getPointAtLength(length);
          const bounds = document.querySelector('#connections').getBoundingClientRect();
          const buttons = [...document.querySelectorAll('.role-node')];
          const center = index => {
            const box = buttons[index].getBoundingClientRect();
            return {x: box.x - bounds.x + box.width / 2, y: box.y - bounds.y + box.height / 2};
          };
          return {
            source: Number(path.dataset.source), target: Number(path.dataset.target),
            markerEnd: getComputedStyle(path).markerEnd,
            markerStart: getComputedStyle(path).markerStart,
            length, start: {x: start.x, y: start.y}, end: {x: end.x, y: end.y},
            sourceCenter: center(Number(path.dataset.source)),
            targetCenter: center(Number(path.dataset.target))
          };
        })"""
    )
    _require([(edge["source"], edge["target"]) for edge in edges] == list(EDGES), "有向关系与 can_handoff_to 不一致，或缺少执行与复核之间的循环。")
    marker = page.locator("#handoff-arrow")
    _require(marker.count() == 1 and marker.get_attribute("orient") == "auto", "缺少自动定向的箭头标记。")
    _require(marker.locator("path").get_attribute("d") == "M 0 0 L 10 4 L 0 8 z", "箭头标记不是朝前的三角形。")
    for edge in edges:
        _require(edge["length"] > 0, "有向关系没有可见路径。")
        marker_end = edge.pop("markerEnd")
        marker_reference = marker_end.removeprefix("url(").removesuffix(")").strip("\"'")
        _require(marker_end.startswith("url(") and marker_reference in ("#handoff-arrow", page.url + "#handoff-arrow"), "有向关系缺少本地终点箭头。")
        _require(edge.pop("markerStart") == "none", "有向关系错误地添加了起点反向箭头。")
        for endpoint, own_center, other_center in (
            (edge["start"], edge["sourceCenter"], edge["targetCenter"]),
            (edge["end"], edge["targetCenter"], edge["sourceCenter"]),
        ):
            own_distance = sum((endpoint[axis] - own_center[axis]) ** 2 for axis in ("x", "y"))
            other_distance = sum((endpoint[axis] - other_center[axis]) ** 2 for axis in ("x", "y"))
            _require(own_distance < other_distance, "箭头路径与来源、目标角色的方向相反。")
        edge["marker_end"] = "url(#handoff-arrow)"
    report["directed_edges"] = edges


def _verify_browser(html_path: Path, temporary: Path, report: dict) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("缺少 Python Playwright，请先在烟测环境中安装。") from None

    diagnostics = report["browser_diagnostics"]

    def record_request(request) -> None:
        report["requests"].append({"method": request.method, "url": request.url})

    def guard_request(route) -> None:
        if urlsplit(route.request.url).scheme == "file":
            route.continue_()
        else:
            diagnostics.append({"kind": "external-request", "url": route.request.url})
            route.abort("blockedbyclient")

    def guard_websocket(socket) -> None:
        diagnostics.append({"kind": "external-websocket", "url": socket.url})
        socket.close(code=1008, reason="Offline document")

    with sync_playwright() as playwright:
        browser = _launch_browser(playwright, report)
        try:
            context = browser.new_context(viewport={"width": 1365, "height": 1000}, service_workers="block")
            context.route("**/*", guard_request)
            context.route_web_socket("**/*", guard_websocket)
            context.on("request", record_request)
            context.on("requestfailed", lambda request: diagnostics.append({"kind": "requestfailed", "url": request.url, "failure": request.failure}))
            context.on("response", lambda response: diagnostics.append({"kind": "http-error", "url": response.url, "status": response.status}) if response.status >= 500 else None)
            page = context.new_page()
            page.on("console", lambda message: diagnostics.append({"kind": "console.error", "message": message.text}) if message.type == "error" else None)
            page.on("pageerror", lambda error: diagnostics.append({"kind": "pageerror", "message": str(error)}))
            page.set_default_timeout(10000)
            page.goto(html_path.as_uri(), wait_until="load")
            _require(urlsplit(page.url).scheme == "file", "导出的地图未通过 file:// 打开。")
            page.screenshot(path=str(temporary / "architecture.png"), full_page=True, animations="disabled")
            nodes = page.locator("button.role-node")
            nodes.first.wait_for(state="visible")
            _require(nodes.count() == len(AGENTS), "中文角色按钮数量不正确。")
            for index, (name, responsibility) in enumerate(AGENTS):
                node = nodes.nth(index)
                _require(node.locator("strong").inner_text() == name, "中文角色名称未正确渲染。")
                _require(node.locator("span").inner_text() == responsibility, "中文职责未正确渲染。")
                _require(node.get_attribute("aria-label") == f"选择角色：{name}", "角色按钮缺少中文无障碍名称。")
            _verify_edges(page, report)
            _verify_state(page, None, report, "initial")
            page.keyboard.press("Tab")
            _require(nodes.nth(0).evaluate("button => button === document.activeElement"), "Tab 未聚焦第一个角色。")
            page.keyboard.press("Enter")
            _verify_state(page, 0, report, "keyboard-enter-branch")
            page.keyboard.press("Tab")
            _require(nodes.nth(1).evaluate("button => button === document.activeElement"), "Tab 未移动到下一个角色。")
            page.keyboard.press("Space")
            _verify_state(page, 1, report, "keyboard-space-analysis")
            page.locator("#clear-selection").click()
            _verify_state(page, None, report, "clear-button")
            for selected, action in ((2, "execution-cycle"), (3, "review-cycle"), (4, "terminal-role"), (5, "isolated-role")):
                nodes.nth(selected).click()
                _verify_state(page, selected, report, action)
            page.keyboard.press("Space")
            _verify_state(page, None, report, "keyboard-toggle-isolated")
            nodes.nth(0).click()
            page.locator("#clear-selection").focus()
            page.keyboard.press("Enter")
            _verify_state(page, None, report, "keyboard-clear")
            nodes.nth(2).click()
            _verify_state(page, 2, report, "screenshot-selection")
            page.screenshot(path=str(temporary / "architecture.png"), full_page=True, animations="disabled")
            _verify_malicious_text(page, report)
            _require(all(urlsplit(request["url"]).scheme == "file" for request in report["requests"]), "离线地图尝试了非 file:// 请求。")
            _require(not diagnostics, "检测到浏览器错误或禁止的请求，请查看 interaction-results.json。")
            report["page"] = "architecture.html"
            context.close()
        finally:
            browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument("-h", "--help", action="help", help="显示帮助并退出。")
    parser.add_argument(
        "--output-dir",
        type=Path,
        metavar="目录",
        help="在此目录保留 HTML、截图和交互结果；默认在系统临时目录下新建目录。",
    )
    arguments = parser.parse_args()
    temporary = (
        arguments.output_dir.expanduser().resolve()
        if arguments.output_dir is not None
        else Path(tempfile.mkdtemp(prefix="architecture-offline-map-")).resolve()
    )
    temporary.mkdir(parents=True, exist_ok=True)
    report = {
        "success": False,
        "config": CONFIG.as_posix(),
        "artifacts": {},
        "requests": [],
        "browser_diagnostics": [],
        "interactions": [],
    }
    try:
        report["artifacts"] = {name: filename for name, filename in (
            ("html", "architecture.html"),
            ("screenshot", "architecture.png"),
            ("interactions", "interaction-results.json"),
        )}
        html_path = _export_html(temporary, report)
        _verify_browser(html_path, temporary, report)
        report["success"] = True
    except Exception as error:
        report["error"] = f"{type(error).__name__}: {error}"
    finally:
        report = _sanitize(report, temporary)
        (temporary / "interaction-results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    if report["success"]:
        print("离线架构地图烟测通过：已安装命令、file://、中文职责、有向箭头、键盘操作、详情、清除、孤立角色及恶意职责纯文本检查。")
    else:
        print(f"离线架构地图烟测失败：{report['error']}", file=sys.stderr)
    print(f"证据目录：{_relative(temporary)}")
    for name, label in (("html", "地图"), ("screenshot", "截图"), ("interactions", "交互结果")):
        print(f"{label}：{report['artifacts'][name]}")
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
