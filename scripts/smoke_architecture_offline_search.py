"""通过已安装的 CLI 验证离线架构搜索、结果定位和直接交接详情。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

from smoke_architecture_offline_map import (
    _export_html,
    _launch_browser,
    _relative,
    _require,
    _sanitize,
)


CONFIG = Path("examples/offline_architecture/role_search.json")
AGENTS = (
    ("需求协调员", "整理需求范围，确认待核查事项。"),
    ("接口排查员", "沿请求链路排查接口错误码，整理 API 调用证据。"),
    ("日志排查员", "归类运行日志中的错误码，整理告警摘要。"),
    ("发布复核员", "复核排查证据，记录发布检查结论。"),
)
EDGES = ((0, 1), (1, 3), (2, 3))
NO_SELECTION = "尚未选择角色。请选择图中的节点，查看职责及直接交接关系。"
NO_MATCH = "未找到匹配角色（0 个）。请尝试其他名称或职责关键词。"
EMPTY_UPSTREAM = "没有角色在配置中显式声明向此角色交接。"
EMPTY_DOWNSTREAM = "此角色未在配置中显式声明任何直接交接目标。"


def _search_state(page) -> dict:
    return page.evaluate(
        """() => ({
          query: document.querySelector('#role-search').value,
          count: document.querySelector('#search-count').textContent,
          results: [...document.querySelectorAll('.search-result')].map(result => ({
            index: Number(result.dataset.index),
            name: result.querySelector('strong').textContent,
            responsibility: result.querySelector('span').textContent
          }))
        })"""
    )


def _verify_results(page, query: str, expected: tuple[int, ...], report: dict) -> None:
    page.locator("#role-search").fill(query)
    state = _search_state(page)
    expected_results = [
        {"index": index, "name": AGENTS[index][0], "responsibility": AGENTS[index][1]}
        for index in expected
    ]
    _require(state["results"] == expected_results, f"关键词“{query}”的搜索结果或职责文本不正确。")
    expected_count = f"找到 {len(expected)} 个匹配角色。"
    _require(state["count"] == expected_count, f"关键词“{query}”的匹配数量播报不正确。")
    report["搜索检查"].append({"关键词": query, "状态": state["count"], "结果": state["results"]})


def _graph_state(page) -> dict:
    return page.evaluate(
        """() => ({
          nodes: [...document.querySelectorAll('button.role-node')].map((node, index) => ({
            index,
            name: node.querySelector('strong').textContent,
            responsibility: node.querySelector('span').textContent,
            x: node.offsetLeft,
            y: node.offsetTop,
            width: node.getBoundingClientRect().width,
            height: node.getBoundingClientRect().height
          })),
          edges: [...document.querySelectorAll('path.connection')].map(path => [
            Number(path.dataset.source), Number(path.dataset.target)
          ])
        })"""
    )


def _verify_graph_unchanged(page, initial: dict) -> None:
    current = _graph_state(page)
    _require(current == initial, "搜索改变了完整架构节点、边或图布局。")


def _verify_interface_selection(page, report: dict) -> None:
    result = page.locator('.search-result[data-index="1"]')
    _require(result.count() == 1, "接口排查员搜索结果不是唯一结果。")
    result.click()
    node = page.locator("button.role-node").nth(1)
    _require(node.get_attribute("aria-pressed") == "true", "定位后接口排查员节点未选中。")
    _require(
        node.evaluate("button => button === document.activeElement"),
        "定位后键盘焦点没有移到接口排查员节点。",
    )
    details = page.locator("#details")
    _require(details.locator(".details-name").inner_text() == "接口排查员", "定位后的角色详情名称不正确。")
    groups = {
        group.locator("h3").inner_text(): {
            "names": group.locator("li").all_inner_texts(),
            "paragraph": group.locator("p").inner_text() if group.locator("p").count() else None,
        }
        for group in details.locator(".detail-group").all()
    }
    _require(
        groups.get("职责描述") == {"names": [], "paragraph": AGENTS[1][1]},
        "接口排查员完整职责未显示。",
    )
    _require(
        groups.get("直接上游") == {"names": ["需求协调员"], "paragraph": None},
        "接口排查员的直接上游不正确。",
    )
    _require(
        groups.get("直接下游") == {"names": ["发布复核员"], "paragraph": None},
        "接口排查员的直接下游不正确。",
    )
    _require("日志排查员" not in str(groups), "详情虚构了日志排查员与接口排查员的直接关系。")
    report["定位详情"] = {"名称": "接口排查员", "详情分组": groups}


def _verify_browser(html_path: Path, temporary: Path, report: dict) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("缺少 Python Playwright，请先在烟测环境中安装。") from None

    diagnostics = report["浏览器诊断"]

    def record_request(request) -> None:
        report["请求记录"].append({"方法": request.method, "地址": request.url})

    def guard_request(route) -> None:
        request_url = route.request.url
        if urlsplit(request_url).scheme == "file":
            route.continue_()
        else:
            diagnostics.append({"类型": "外部请求", "地址": request_url})
            route.abort("blockedbyclient")

    def guard_websocket(socket) -> None:
        diagnostics.append({"类型": "外部 WebSocket", "地址": socket.url})
        socket.close(code=1008, reason="离线文档")

    with sync_playwright() as playwright:
        browser = _launch_browser(playwright, report)
        try:
            context = browser.new_context(
                viewport={"width": 1440, "height": 1100},
                offline=True,
                service_workers="block",
            )
            context.route("**/*", guard_request)
            context.route_web_socket("**/*", guard_websocket)
            context.on("request", record_request)
            context.on(
                "requestfailed",
                lambda request: diagnostics.append(
                    {"类型": "请求失败", "地址": request.url, "原因": request.failure}
                ),
            )
            context.on(
                "response",
                lambda response: diagnostics.append(
                    {"类型": "HTTP 错误", "地址": response.url, "状态码": response.status}
                )
                if response.status >= 500
                else None,
            )
            page = context.new_page()
            page.on(
                "console",
                lambda message: diagnostics.append(
                    {"类型": "console.error", "消息": message.text}
                )
                if message.type == "error"
                else None,
            )
            page.on(
                "pageerror",
                lambda error: diagnostics.append({"类型": "页面异常", "消息": str(error)}),
            )
            page.set_default_timeout(10000)
            page.goto(html_path.as_uri(), wait_until="load")
            _require(urlsplit(page.url).scheme == "file", "导出的 HTML 未通过 file:// 打开。")
            page.locator("button.role-node").first.wait_for(state="visible")
            _require(page.locator("button.role-node").count() == len(AGENTS), "架构角色节点不完整。")
            _require(
                [(edge[0], edge[1]) for edge in _graph_state(page)["edges"]] == list(EDGES),
                "架构图中的显式交接边不正确。",
            )
            initial_graph = _graph_state(page)
            _require(page.locator("#details").inner_text() == NO_SELECTION, "初始详情状态不正确。")

            _verify_results(page, "错误码", (1, 2), report)
            _verify_graph_unchanged(page, initial_graph)
            page.screenshot(
                path=str(temporary / "search-matches.png"),
                full_page=True,
                animations="disabled",
            )
            _verify_results(page, "请求链路", (1,), report)
            _verify_results(page, "日志排查员", (2,), report)
            _verify_results(page, "api", (1,), report)
            _verify_results(page, "API", (1,), report)
            _verify_graph_unchanged(page, initial_graph)

            _verify_interface_selection(page, report)
            _verify_graph_unchanged(page, initial_graph)
            page.screenshot(
                path=str(temporary / "located-selection.png"),
                full_page=True,
                animations="disabled",
            )
            page.locator('.search-result[data-index="1"]').click()
            _require(
                page.locator("button.role-node").nth(1).get_attribute("aria-pressed") == "true",
                "重复点击搜索结果后角色选择被取消。",
            )

            page.locator("#role-search").fill("不存在的角色")
            state = _search_state(page)
            _require(state["results"] == [] and state["count"] == NO_MATCH, "无匹配搜索未显示中文空结果状态。")
            _verify_graph_unchanged(page, initial_graph)
            page.screenshot(
                path=str(temporary / "search-no-match.png"),
                full_page=True,
                animations="disabled",
            )
            report["无匹配检查"] = {"关键词": state["query"], "状态": state["count"], "结果数": 0}

            page.locator("#clear-search").click()
            _require(page.locator("#role-search").input_value() == "", "清空搜索按钮没有清除关键词。")
            _require(
                _search_state(page)["count"] == "请输入名称或职责关键词，完整架构保持显示。",
                "清空搜索后没有恢复初始搜索提示。",
            )
            _require(page.locator(".search-result").count() == 0, "清空搜索后仍有搜索结果。")
            _require(page.locator("#details").inner_text() == NO_SELECTION, "清空搜索后详情没有恢复完整初始状态。")
            _require(
                page.locator("button.role-node[aria-pressed='true']").count() == 0,
                "清空搜索后仍保留节点选择。",
            )
            _verify_graph_unchanged(page, initial_graph)
            _require(
                all(urlsplit(request["地址"]).scheme == "file" for request in report["请求记录"]),
                "离线页面发起了非 file:// 请求。",
            )
            _require(not diagnostics, "检测到外部请求、浏览器错误或失败请求。")
            report["页面"] = "architecture.html"
            report["离线模式"] = True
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
        help="在此目录保留 HTML、三张截图和中文 JSON 报告；默认在系统临时目录下新建目录。",
    )
    arguments = parser.parse_args()
    temporary = (
        arguments.output_dir.expanduser().resolve()
        if arguments.output_dir is not None
        else Path(tempfile.mkdtemp(prefix="architecture-offline-search-")).resolve()
    )
    temporary.mkdir(parents=True, exist_ok=True)
    report = {
        "成功": False,
        "配置": CONFIG.as_posix(),
        "产物": {
            "HTML": "architecture.html",
            "匹配结果截图": "search-matches.png",
            "定位选中截图": "located-selection.png",
            "无匹配截图": "search-no-match.png",
            "报告": "search-results.json",
        },
        "请求记录": [],
        "浏览器诊断": [],
        "搜索检查": [],
    }
    try:
        html_path = _export_html(temporary, {}, config=CONFIG, verify_fixture=False)
        report["导出命令"] = [
            "agent-architecture",
            "export-architecture",
            "--format",
            "html",
            "--config",
            CONFIG.as_posix(),
        ]
        report["导出 UTF-8"] = True
        _verify_browser(html_path, temporary, report)
        report["成功"] = True
    except Exception as error:
        report["错误"] = f"{type(error).__name__}: {error}"
    finally:
        sanitized = _sanitize(report, temporary)
        (temporary / "search-results.json").write_text(
            json.dumps(sanitized, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    if report["成功"]:
        print("离线架构搜索烟测通过：已验证中文搜索、API 大小写、节点定位、直接关系及清空行为。")
    else:
        print(f"离线架构搜索烟测失败：{report.get('错误', '未知错误')}", file=sys.stderr)
    print(f"证据目录：{_relative(temporary)}")
    return 0 if report["成功"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
