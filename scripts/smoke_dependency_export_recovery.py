"""通过正式 CLI 验证模块依赖导出完整且源文件字节保持不变。"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TASK = "检查临时项目中的 Python 模块与跨包导入关系。"
EXPECTED_MODULES = {
    "billing": "src/billing/__init__.py",
    "billing.tax": "src/billing/tax.py",
    "shop": "src/shop/__init__.py",
    "shop.checkout": "src/shop/checkout.py",
    "shop.pricing": "src/shop/pricing.py",
}
EXPECTED_EDGES = {
    ("shop.checkout", "shop.pricing", 1),
    ("shop.checkout", "billing.tax", 2),
    ("shop.pricing", "shop.checkout", 1),
    ("billing.tax", "shop.checkout", 1),
}


class _HelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        return super()._format_usage(usage, actions, groups, prefix or "用法：")


def _source_snapshot(project):
    return {
        path.relative_to(project).as_posix(): path.read_bytes()
        for path in sorted(project.rglob("*.py"))
        if path.is_file()
    }


def _create_project(project):
    sources = {
        "src/shop/__init__.py": "",
        "src/shop/checkout.py": "from .pricing import PRICE\nfrom billing.tax import TAX\n",
        "src/shop/pricing.py": "import shop.checkout\nPRICE = 1\n",
        "src/billing/__init__.py": "",
        "src/billing/tax.py": "import shop.checkout\nTAX = 1\n",
    }
    for relative_path, source in sources.items():
        path = project / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.encode("utf-8"))


def _run_cli(project, output_dir, mermaid_path):
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-u",
        "-m",
        "agent_architecture_lab.agent_comparison",
        "run",
        "--task",
        TASK,
        "--personas",
        "architecture_mapper",
        "code_scout",
        "--workspace",
        str(project),
        "--timeout",
        "30",
        "--max-tool-calls",
        "10",
        "--output-dir",
        str(output_dir),
        "--mermaid-output",
        str(mermaid_path),
    ]
    environment = dict(
        os.environ,
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = output_dir / "cli.stdout.txt"
    stderr_path = output_dir / "cli.stderr.txt"
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        try:
            completed = subprocess.run(
                command,
                cwd=ROOT,
                env=environment,
                stdout=stdout,
                stderr=stderr,
                timeout=60,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("正式 CLI 运行超过 60 秒，已保留输出日志") from error
    if completed.returncode != 0:
        details = (
            stderr_path.read_text(encoding="utf-8", errors="replace").strip()
            or stdout_path.read_text(encoding="utf-8", errors="replace").strip()
        )
        raise RuntimeError(
            f"正式 CLI 退出码为 {completed.returncode}：{details}"
        )
    return completed


def _load_exports(output_dir, mermaid_path):
    json_paths = sorted(path for path in output_dir.glob("*.json") if path.is_file())
    markdown_paths = sorted(path for path in output_dir.glob("*.md") if path.is_file())
    if len(json_paths) != 1:
        raise RuntimeError(f"应生成一份 JSON 报告，实际找到：{json_paths}")
    if len(markdown_paths) != 1:
        raise RuntimeError(f"应生成一份 Markdown 报告，实际找到：{markdown_paths}")
    if not mermaid_path.is_file():
        raise RuntimeError(f"缺少 Mermaid 导出文件：{mermaid_path}")

    report_text = json_paths[0].read_bytes().decode("utf-8")
    markdown = markdown_paths[0].read_bytes().decode("utf-8")
    graph = mermaid_path.read_bytes().decode("utf-8")
    return json.loads(report_text), markdown, graph


def _check_exports(report, markdown, graph):
    if report.get("task") != TASK:
        raise RuntimeError("JSON 报告中的任务与正式 CLI 输入不一致")

    module_map = report.get("module_map")
    if not isinstance(module_map, dict):
        raise RuntimeError("JSON 报告中没有模块依赖图")
    nodes = module_map.get("nodes")
    if not isinstance(nodes, list):
        raise RuntimeError("JSON 报告中的模块列表不是数组")
    actual_modules = [
        (node.get("id"), node.get("path"))
        for node in nodes
        if isinstance(node, dict)
    ]
    if len(actual_modules) != len(nodes) or sorted(actual_modules) != sorted(
        EXPECTED_MODULES.items()
    ):
        raise RuntimeError(f"JSON 报告中的模块列表不完整或含有重复项：{actual_modules!r}")

    edges = module_map.get("edges")
    if not isinstance(edges, list):
        raise RuntimeError("JSON 报告中的导入边列表不是数组")
    actual_edges = [
        (edge.get("source"), edge.get("target"), edge.get("line"))
        for edge in edges
        if isinstance(edge, dict)
    ]
    if len(actual_edges) != len(edges) or sorted(actual_edges) != sorted(EXPECTED_EDGES):
        raise RuntimeError(f"JSON 报告中的导入边列表不完整或含有重复项：{actual_edges!r}")
    if module_map.get("skipped") != []:
        raise RuntimeError(f"JSON 报告意外跳过了模块：{module_map.get('skipped')!r}")
    agents = report.get("agents", [])
    expected_agents = ["architecture_mapper", "code_scout"]
    if [agent.get("name") for agent in agents] != expected_agents or not all(
        agent.get("status") == "complete" for agent in agents
    ):
        raise RuntimeError("正式 CLI 未完成全部指定人设的分析")

    module_section = markdown.split("### 模块\n\n", 1)[1].split("\n\n", 1)[0]
    markdown_modules = sorted(module_section.splitlines())
    expected_markdown_modules = sorted(
        f"- `{module_id}` — `{path}`" for module_id, path in EXPECTED_MODULES.items()
    )
    if markdown_modules != expected_markdown_modules:
        raise RuntimeError(f"Markdown 报告中的模块列表不完整或含有重复项：{markdown_modules!r}")

    edge_section = markdown.split("### 本地导入关系\n\n", 1)[1].split("\n\n", 1)[0]
    markdown_edges = sorted(edge_section.splitlines())
    expected_markdown_edges = sorted(
        f"- `{source}` → `{target}`（第 {line} 行）"
        for source, target, line in EXPECTED_EDGES
    )
    if markdown_edges != expected_markdown_edges:
        raise RuntimeError(f"Markdown 报告中的导入边不完整或含有重复项：{markdown_edges!r}")

    if not graph.startswith("flowchart TD\n"):
        raise RuntimeError("Mermaid 导出不是可读的流程图")
    node_ids = {
        module_id: f"module_{index}"
        for index, module_id in enumerate(sorted(EXPECTED_MODULES))
    }
    expected_mermaid_nodes = sorted(
        f'{node_ids[module_id]}["{module_id}<br/>{path}"]'
        for module_id, path in EXPECTED_MODULES.items()
    )
    actual_mermaid_nodes = sorted(
        line.strip()
        for line in graph.splitlines()
        if line.strip().startswith("module_") and '["' in line
    )
    if actual_mermaid_nodes != expected_mermaid_nodes:
        raise RuntimeError(
            f"Mermaid 导出中的模块列表不完整或含有重复项：{actual_mermaid_nodes!r}"
        )
    expected_mermaid_edges = sorted(
        f"{node_ids[source]} --> {node_ids[target]}"
        for source, target, _ in EXPECTED_EDGES
    )
    actual_mermaid_edges = sorted(
        line.strip() for line in graph.splitlines() if "-->" in line
    )
    if actual_mermaid_edges != expected_mermaid_edges:
        raise RuntimeError(
            f"Mermaid 导出中的导入边不完整或含有重复项：{actual_mermaid_edges!r}"
        )


def verify(root):
    project = root / "中文模块项目"
    output_dir = root / "导出产物"
    mermaid_path = output_dir / "module-dependencies.mmd"
    project.mkdir(parents=True)
    _create_project(project)
    original_sources = _source_snapshot(project)

    _run_cli(project, output_dir, mermaid_path)
    report, markdown, graph = _load_exports(output_dir, mermaid_path)
    _check_exports(report, markdown, graph)

    if _source_snapshot(project) != original_sources:
        raise RuntimeError("正式 CLI 改动了源文件字节")
    return len(EXPECTED_MODULES), len(EXPECTED_EDGES)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, add_help=False, formatter_class=_HelpFormatter,
    )
    options = parser.add_argument_group("选项")
    options.add_argument("-h", "--help", action="help", help="显示帮助信息并退出")
    options.add_argument(
        "--output-dir",
        type=Path,
        metavar="目录",
        help="将临时项目、CLI 日志和导出产物保留在指定空目录（默认：系统临时目录）",
    )
    args = parser.parse_args(argv)
    root = None
    try:
        if args.output_dir is None:
            root = Path(tempfile.mkdtemp(prefix="dependency-export-recovery-")).resolve()
        else:
            root = args.output_dir.expanduser().resolve()
            if root.exists() and any(root.iterdir()):
                raise RuntimeError(f"输出目录必须为空，避免复用旧产物：{root}")
            root.mkdir(parents=True, exist_ok=True)
        module_count, edge_count = verify(root)
    except (OSError, RuntimeError, UnicodeError, json.JSONDecodeError) as error:
        print(f"模块依赖导出恢复冒烟检查失败：{error}", file=sys.stderr)
        return 1
    else:
        print(
            f"模块依赖导出恢复冒烟检查通过：{module_count} 个模块，"
            f"{edge_count} 条导入边；源文件字节保持不变。"
        )
        return 0
    finally:
        if root is not None:
            print(f"诊断产物保留在：{root}")


if __name__ == "__main__":
    raise SystemExit(main())
