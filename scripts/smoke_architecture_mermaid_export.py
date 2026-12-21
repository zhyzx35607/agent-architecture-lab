"""通过正式命令行验证真实 Agent 配置的 Mermaid Markdown 导出。"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "architecture_diagram" / "architecture.json"
RUNTIME = ROOT / "02-agent-handoff-runtime" / "architecture.json"
NODE = re.compile(r'^    (agent_\d+)\["([^"\n]*)<br/>角色：([^"\n]*)"\]$')
EDGE = re.compile(r"^    (agent_\d+) --> (agent_\d+)$")


def run_export(source, directory, output=None):
    arguments = [
        sys.executable, "-m", "agent_architecture_lab.agent_comparison",
        "export-architecture", "--config", str(source),
    ]
    if output is not None:
        arguments.extend(("--output", str(output)))
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT), environment.get("PYTHONPATH", "")) if part
    )
    completed = subprocess.run(
        arguments, cwd=directory, env=environment, capture_output=True,
        text=True, encoding="utf-8", timeout=30,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return completed


def check_markdown(markdown, configuration):
    assert markdown.endswith("\n") and "\r" not in markdown, markdown
    assert markdown.count("```") == 2, markdown
    graph = re.search(r"^```mermaid\n(.*?)\n```$", markdown, re.MULTILINE | re.DOTALL)
    assert graph is not None, markdown
    lines = graph.group(1).splitlines()
    assert lines[0] == "flowchart LR", lines
    nodes = {}
    edges = []
    for line in lines[1:]:
        node = NODE.fullmatch(line)
        if node:
            identifier, name, role = node.groups()
            assert identifier not in nodes, line
            nodes[identifier] = (name, role)
        else:
            edge = EDGE.fullmatch(line)
            assert edge is not None, line
            edges.append(edge.groups())
    agents = configuration["agents"]
    assert sorted(nodes.values()) == sorted((agent["name"], agent["role"]) for agent in agents)
    actual_edges = [(nodes[source][0], nodes[target][0]) for source, target in edges]
    expected_edges = {
        (agent["name"], target)
        for agent in agents for target in agent.get("can_handoff_to", [])
    }
    assert len(actual_edges) == len(expected_edges), actual_edges
    assert set(actual_edges) == expected_edges, (actual_edges, expected_edges)
    return len(nodes), len(edges)


def main():
    with TemporaryDirectory(prefix="architecture-mermaid-", dir=os.environ.get("TMPDIR")) as temporary:
        directory = Path(temporary)
        for source in (EXAMPLE, RUNTIME):
            original = source.read_bytes()
            configuration = json.loads(original)
            output = directory / source.parent.name / "架构.md"
            completed = run_export(source, directory, output)
            assert completed.stderr == "", completed.stderr
            assert completed.stdout == f"架构图已导出：{output}\n", completed.stdout
            markdown = output.read_bytes().decode("utf-8")
            node_count, edge_count = check_markdown(markdown, configuration)
            standard_output = run_export(source, directory)
            assert standard_output.stdout == markdown, standard_output.stdout
            assert standard_output.stderr == "架构图已导出到标准输出。\n", standard_output.stderr
            assert source.read_bytes() == original, "输入配置被修改"
            if source == EXAMPLE:
                assert output.read_bytes() == source.with_suffix(".md").read_bytes(), "示例图需要重新生成"
            print(
                f"通过：{source.relative_to(ROOT)}；{node_count} 个名称与角色、"
                f"{edge_count} 条显式有向边、UTF-8 中文、标准输出和文件一致、输入未修改。"
            )
    print("Agent 架构 Mermaid 正式入口冒烟通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
