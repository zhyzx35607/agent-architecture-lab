#!/usr/bin/env python3
"""通过安装后的正式命令行入口验证 Agent 交接路径查询与导出。"""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "examples" / "handoff_path" / "architecture.json"

NODE_PATTERN = re.compile(r'^\s*(agent_\d+)\["(.*)"\]\s*$')
EDGE_PATTERN = re.compile(r"^\s*(agent_\d+)\s+-->\s+(agent_\d+)\s*$")
MERMAID_FENCE = "```mermaid\n"


def _display_command(command: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(command)
    return shlex.join(command)


def _decode_utf8(payload: bytes, description: str) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as error:
        raise RuntimeError(f"{description}不是有效的 UTF-8：{error}") from error


def _run(
    command: list[str], cwd: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[bytes]:
    print(f"COMMAND: {_display_command(command)}")
    print(f"CWD: {cwd}")
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=environment,
            capture_output=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"命令执行超过 {error.timeout} 秒，已停止等待。") from error
    except OSError as error:
        raise RuntimeError(f"无法启动命令：{error}") from error

    stdout = _decode_utf8(completed.stdout, "标准输出")
    stderr = _decode_utf8(completed.stderr, "标准错误")
    print(f"EXIT CODE: {completed.returncode}")
    print("STDOUT:")
    print(stdout or "（空）", end="" if stdout.endswith("\n") else "\n")
    print("STDERR:")
    print(stderr or "（空）", end="" if stderr.endswith("\n") else "\n")
    return completed


def _require_success(
    completed: subprocess.CompletedProcess[bytes], description: str
) -> tuple[str, str]:
    stdout = _decode_utf8(completed.stdout, "标准输出")
    stderr = _decode_utf8(completed.stderr, "标准错误")
    if completed.returncode != 0:
        raise RuntimeError(
            f"{description}失败，退出码为 {completed.returncode}；"
            f"标准输出={stdout!r}；标准错误={stderr!r}"
        )
    return stdout, stderr


def _read_utf8_lf(path: Path, description: str) -> str:
    if not path.is_file():
        raise RuntimeError(f"{description}未生成文件：{path}")
    payload = path.read_bytes()
    if b"\r" in payload:
        raise RuntimeError(f"{description}包含 CR 换行，应该只使用 LF：{path}")
    text = _decode_utf8(payload, description)
    if not payload.endswith(b"\n"):
        raise RuntimeError(f"{description}未以 LF 结尾：{path}")
    if text.encode("utf-8") != payload:
        raise RuntimeError(f"{description}不是规范的 UTF-8 字节序列：{path}")
    return text


def _load_explicit_graph(config_bytes: bytes) -> tuple[list[str], dict[str, list[str]], set[tuple[str, str]]]:
    config_text = _decode_utf8(config_bytes, "架构输入样例")
    try:
        payload = json.loads(config_text)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"架构输入样例不是有效的 JSON：{error}") from error
    agents = payload.get("agents") if isinstance(payload, dict) else None
    if not isinstance(agents, list) or not agents:
        raise RuntimeError("架构输入样例必须包含非空 agents 数组。")

    names: list[str] = []
    raw_targets: dict[str, list[str]] = {}
    for index, agent in enumerate(agents):
        if not isinstance(agent, dict):
            raise RuntimeError(f"架构输入样例的 agents[{index}] 不是对象。")
        name = agent.get("name")
        role = agent.get("role")
        targets = agent.get("can_handoff_to")
        if not isinstance(name, str) or not name:
            raise RuntimeError(f"架构输入样例的 agents[{index}].name 无效。")
        if not isinstance(role, str):
            raise RuntimeError(f"架构输入样例的 agents[{index}].role 无效。")
        if name in raw_targets:
            raise RuntimeError(f"架构输入样例重复声明角色：{name}")
        if not isinstance(targets, list) or any(
            not isinstance(target, str) or not target for target in targets
        ):
            raise RuntimeError(
                f"架构输入样例的 {name}.can_handoff_to 必须是字符串数组。"
            )
        names.append(name)
        raw_targets[name] = list(targets)

    known_names = set(names)
    for source, targets in raw_targets.items():
        unknown = [target for target in targets if target not in known_names]
        if unknown:
            raise RuntimeError(
                f"架构输入样例的显式交接目标不存在：{source} -> {unknown}"
            )

    graph = {name: list(raw_targets[name]) for name in names}
    edges = {
        (source, target)
        for source, targets in graph.items()
        for target in targets
    }
    return names, graph, edges


def _shortest_path(
    graph: dict[str, list[str]], start: str, end: str
) -> tuple[list[str], int]:
    if start == end:
        return [start], 1
    distances = {start: 0}
    shortest_counts = {start: 1}
    previous: dict[str, str] = {}
    pending = deque([start])
    while pending:
        source = pending.popleft()
        next_distance = distances[source] + 1
        for target in dict.fromkeys(graph[source]):
            if target not in distances:
                distances[target] = next_distance
                shortest_counts[target] = shortest_counts[source]
                previous[target] = source
                pending.append(target)
            elif distances[target] == next_distance:
                shortest_counts[target] += shortest_counts[source]
    if end not in distances:
        return [], 0
    path = [end]
    while path[-1] != start:
        path.append(previous[path[-1]])
    path.reverse()
    return path, shortest_counts[end]


def _select_queries(
    names: list[str], graph: dict[str, list[str]]
) -> tuple[tuple[str, str, list[str], int], tuple[str, str]]:
    reachable: tuple[str, str, list[str], int] | None = None
    for start in names:
        for end in names:
            if start == end:
                continue
            path, shortest_paths = _shortest_path(graph, start, end)
            if len(path) >= 3:
                reachable = (start, end, path, shortest_paths)
                break
        if reachable is not None:
            break
    if reachable is None:
        raise RuntimeError("架构输入样例没有可用于验证的多步可达交接路径。")

    reverse_start, reverse_end = reachable[1], reachable[0]
    reverse_path, _ = _shortest_path(graph, reverse_start, reverse_end)
    if reverse_path:
        for start in names:
            for end in names:
                if start == end:
                    continue
                path, _ = _shortest_path(graph, start, end)
                if not path:
                    return reachable, (start, end)
        raise RuntimeError("架构输入样例没有可用于验证的不可达交接路径。")
    return reachable, (reverse_start, reverse_end)


def _extract_mermaid_from_markdown(markdown: str) -> str:
    start = markdown.find(MERMAID_FENCE)
    if start < 0:
        raise RuntimeError("Markdown 报告缺少 Mermaid 代码围栏。")
    start += len(MERMAID_FENCE)
    end = markdown.find("\n```", start)
    if end < 0:
        raise RuntimeError("Markdown 报告的 Mermaid 代码围栏未闭合。")
    return markdown[start:end] + "\n"


def _parse_mermaid_edges(
    mermaid: str, description: str
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    lines = mermaid.splitlines()
    if not lines or lines[0] != "flowchart LR":
        raise RuntimeError(f"{description}缺少 flowchart LR 图头。")
    nodes: dict[str, str] = {}
    edges: list[tuple[str, str]] = []
    for line in lines[1:]:
        node_match = NODE_PATTERN.match(line)
        if node_match:
            identifier, label = node_match.groups()
            if "<br/>职责：" not in label:
                raise RuntimeError(f"{description}节点缺少角色职责标签：{line!r}")
            name, _role = label.split("<br/>职责：", 1)
            if not name or identifier in nodes:
                raise RuntimeError(f"{description}节点定义无效：{line!r}")
            nodes[identifier] = name
            continue
        edge_match = EDGE_PATTERN.match(line)
        if edge_match:
            edges.append(edge_match.groups())
            continue
        if line.strip() and not line.lstrip().startswith("%%"):
            raise RuntimeError(f"{description}包含无法识别的 Mermaid 行：{line!r}")
    return nodes, edges


def _check_mermaid(
    mermaid: str,
    description: str,
    explicit_edges: set[tuple[str, str]],
    expected_path: list[str],
) -> None:
    nodes, raw_edges = _parse_mermaid_edges(mermaid, description)
    for source_id, target_id in raw_edges:
        if source_id not in nodes or target_id not in nodes:
            raise RuntimeError(
                f"{description}边引用了未定义节点：{source_id} -> {target_id}"
            )
    mapped_edges = [(nodes[source], nodes[target]) for source, target in raw_edges]
    for edge in mapped_edges:
        if edge not in explicit_edges:
            raise RuntimeError(
                f"{description}包含配置未显式声明的边：{edge[0]} -> {edge[1]}"
            )
    expected_edges = list(zip(expected_path, expected_path[1:]))
    if mapped_edges != expected_edges:
        raise RuntimeError(
            f"{description}边与展示路径不一致：实际={mapped_edges!r}，"
            f"预期={expected_edges!r}"
        )
    if [nodes[identifier] for identifier in nodes] != expected_path:
        raise RuntimeError(
            f"{description}节点与展示路径不一致：实际={list(nodes.values())!r}，"
            f"预期={expected_path!r}"
        )


def _check_unreachable_mermaid(
    mermaid: str, description: str, explicit_edges: set[tuple[str, str]]
) -> None:
    nodes, raw_edges = _parse_mermaid_edges(mermaid, description)
    if nodes or raw_edges:
        raise RuntimeError(
            f"{description}不可达查询不应生成节点或路径边："
            f"节点={nodes!r}，边={raw_edges!r}"
        )
    if "-->" in mermaid:
        raise RuntimeError(f"{description}不可达查询包含流程边。")
    if explicit_edges and any(source in mermaid and target in mermaid for source, target in explicit_edges):
        raise RuntimeError(f"{description}不可达查询不应渲染配置中的角色边。")


def _check_terminal(
    stdout: str,
    markdown_path: Path,
    mermaid_path: Path,
    start: str,
    end: str,
    status_text: str,
    path: list[str],
    shortest_paths: int,
) -> None:
    required = [
        "Agent 交接路径查询",
        "路径方向：仅沿配置中 can_handoff_to 显式声明的单向交接关系",
        f"入口角色：{start}",
        f"目标角色：{end}",
        f"查询结果：{status_text}",
    ]
    if path:
        required.extend(
            (
                f"展示路径：{' → '.join(path)}",
                "角色与职责：",
                "交接关系：",
            )
        )
        required.extend(f"  - {source} → {target}" for source, target in zip(path, path[1:]))
        if shortest_paths > 1:
            required.append(f"共有 {shortest_paths} 条等长最短路径；仅展示其中一条。")
    else:
        required.extend(
            (
                f"结果：不存在从“{start}”到“{end}”的显式交接路径。",
                "说明：不会根据职责文字或运行时行为猜测交接关系。",
            )
        )
    required.extend(
        (f"Markdown 报告：{markdown_path}", f"Mermaid 流程图：{mermaid_path}")
    )
    for expected in required:
        if expected not in stdout:
            raise RuntimeError(f"终端输出缺少预期内容：{expected!r}\n实际输出：{stdout}")


def _check_exports(
    markdown_path: Path,
    mermaid_path: Path,
    explicit_edges: set[tuple[str, str]],
    expected_path: list[str],
    status_text: str,
    start: str,
    end: str,
) -> None:
    markdown = _read_utf8_lf(markdown_path, "Markdown 报告")
    mermaid = _read_utf8_lf(mermaid_path, "Mermaid 流程图")
    required = (
        "# Agent 交接路径",
        f"- 入口角色：`{start}`",
        f"- 目标角色：`{end}`",
        f"- 查询结果：{status_text}",
        "## 路径流程图",
        MERMAID_FENCE,
    )
    for expected in required:
        if expected not in markdown:
            raise RuntimeError(f"Markdown 报告缺少预期内容：{expected!r}")
    if _extract_mermaid_from_markdown(markdown) != mermaid:
        raise RuntimeError("Markdown 中的 Mermaid 流程图与独立 Mermaid 导出不一致。")
    _check_mermaid(mermaid, "Mermaid 流程图", explicit_edges, expected_path)


def _check_unreachable_exports(
    markdown_path: Path,
    mermaid_path: Path,
    explicit_edges: set[tuple[str, str]],
    start: str,
    end: str,
) -> None:
    markdown = _read_utf8_lf(markdown_path, "不可达 Markdown 报告")
    mermaid = _read_utf8_lf(mermaid_path, "不可达 Mermaid 流程图")
    required = (
        "# Agent 交接路径",
        f"- 入口角色：`{start}`",
        f"- 目标角色：`{end}`",
        "- 查询结果：不可达",
        "- 展示路径：无",
        "## 路径流程图",
    )
    for expected in required:
        if expected not in markdown:
            raise RuntimeError(f"不可达 Markdown 报告缺少预期内容：{expected!r}")
    if _extract_mermaid_from_markdown(markdown) != mermaid:
        raise RuntimeError("不可达 Markdown 中的 Mermaid 与独立导出不一致。")
    _check_unreachable_mermaid(mermaid, "不可达 Mermaid 流程图", explicit_edges)


def main() -> int:
    if not CONFIG.is_file():
        raise RuntimeError(f"缺少交接路径架构配置样例：{CONFIG}")

    config_bytes = CONFIG.read_bytes()
    names, graph, explicit_edges = _load_explicit_graph(config_bytes)
    reachable, unreachable = _select_queries(names, graph)
    reachable_start, reachable_end, reachable_path, reachable_count = reachable
    unreachable_start, unreachable_end = unreachable
    if _shortest_path(graph, unreachable_start, unreachable_end)[0]:
        raise RuntimeError("选择的不可达交接查询实际可达。")

    with TemporaryDirectory(prefix="architecture-handoff-path-smoke-") as temporary:
        workspace = Path(temporary)
        virtual_environment = workspace / "venv"
        if os.name == "nt":
            python = virtual_environment / "Scripts" / "python.exe"
            cli = virtual_environment / "Scripts" / "agent-architecture.exe"
        else:
            python = virtual_environment / "bin" / "python"
            cli = virtual_environment / "bin" / "agent-architecture"

        environment = dict(
            os.environ,
            PYTHONUTF8="1",
            PYTHONIOENCODING="utf-8",
            PIP_CACHE_DIR=str(workspace / "pip-cache"),
            UV_CACHE_DIR=str(workspace / "uv-cache"),
        )
        environment.pop("PYTHONPATH", None)

        _require_success(
            _run(
                [sys.executable, "-m", "venv", str(virtual_environment)],
                workspace,
                environment,
            ),
            "创建虚拟环境",
        )
        _require_success(
            _run(
                [str(python), "-m", "pip", "install", "--no-deps", str(ROOT)],
                workspace,
                environment,
            ),
            "安装本地包",
        )
        if not cli.is_file():
            raise RuntimeError(f"安装本地包后未生成正式命令行入口：{cli}")

        reachable_markdown = workspace / "reachable-handoff.md"
        reachable_mermaid = workspace / "reachable-handoff.mmd"
        reachable_result = _run(
            [
                str(cli),
                "handoff-path",
                "--config",
                str(CONFIG),
                "--from",
                reachable_start,
                "--to",
                reachable_end,
                "--markdown-output",
                str(reachable_markdown),
                "--mermaid-output",
                str(reachable_mermaid),
            ],
            workspace,
            environment,
        )
        reachable_stdout, reachable_stderr = _require_success(
            reachable_result, "查询可达交接路径"
        )
        if reachable_stderr:
            raise RuntimeError(f"可达交接路径查询产生标准错误输出：{reachable_stderr!r}")
        _check_terminal(
            reachable_stdout,
            reachable_markdown,
            reachable_mermaid,
            reachable_start,
            reachable_end,
            "已找到",
            reachable_path,
            reachable_count,
        )
        _check_exports(
            reachable_markdown,
            reachable_mermaid,
            explicit_edges,
            reachable_path,
            "已找到",
            reachable_start,
            reachable_end,
        )

        unreachable_markdown = workspace / "unreachable-handoff.md"
        unreachable_mermaid = workspace / "unreachable-handoff.mmd"
        unreachable_result = _run(
            [
                str(cli),
                "handoff-path",
                "--config",
                str(CONFIG),
                "--from",
                unreachable_start,
                "--to",
                unreachable_end,
                "--markdown-output",
                str(unreachable_markdown),
                "--mermaid-output",
                str(unreachable_mermaid),
            ],
            workspace,
            environment,
        )
        unreachable_stdout, unreachable_stderr = _require_success(
            unreachable_result, "查询不可达交接路径"
        )
        if unreachable_stderr:
            raise RuntimeError(
                f"不可达交接路径查询产生标准错误输出：{unreachable_stderr!r}"
            )
        _check_terminal(
            unreachable_stdout,
            unreachable_markdown,
            unreachable_mermaid,
            unreachable_start,
            unreachable_end,
            "不可达",
            [],
            0,
        )
        _check_unreachable_exports(
            unreachable_markdown,
            unreachable_mermaid,
            explicit_edges,
            unreachable_start,
            unreachable_end,
        )

    if CONFIG.read_bytes() != config_bytes:
        raise RuntimeError("交接路径查询修改了架构输入样例文件。")

    print("架构交接路径冒烟检查通过：已验证安装后的命令行入口。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        raise SystemExit(f"架构交接路径冒烟检查失败：{error}") from None
