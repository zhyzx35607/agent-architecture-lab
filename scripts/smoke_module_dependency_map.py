"""Run the module dependency CLI against a temporary Python project."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TASK = "分析此临时项目的本地 Python 模块与导入关系。"
PERSONAS = ("architecture_mapper", "code_scout")
EMPTY_IMPORT_PROMPT = "未发现项目内 Python 模块导入关系。"
EMPTY_MODULE_PROMPT = "未发现可分析的 Python 模块。"
EMPTY_MERMAID_COMMENT = "    %% 未发现可绘制的 Python 模块依赖关系\n"


def _result_snapshot():
    """Capture repository result files so the smoke run cannot leave artifacts there."""
    snapshot = {}
    for directory in (ROOT / "comparisons", ROOT / "comparison-runs"):
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            if path.is_file() and not path.is_symlink():
                relative = path.relative_to(ROOT).as_posix()
                stat = path.stat()
                snapshot[relative] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def run_cli(project, output_dir, mermaid_path):
    """Invoke the public comparison CLI and validate all of its saved outputs."""
    from agent_architecture_lab.agent_comparison.core import export_mermaid
    from scripts.smoke_mermaid_export import check_mermaid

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
        *PERSONAS,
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
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    assert output_dir.is_dir(), output_dir
    json_paths = sorted(path for path in output_dir.glob("*.json") if path.is_file())
    markdown_paths = sorted(path for path in output_dir.glob("*.md") if path.is_file())
    assert len(json_paths) == 1, json_paths
    assert len(markdown_paths) == 1, markdown_paths
    report = json.loads(json_paths[0].read_text(encoding="utf-8"))
    assert all(agent["status"] == "complete" for agent in report["agents"]), report["agents"]
    assert report["task"] == TASK
    assert report["workspace"] == "."
    assert mermaid_path.is_file(), mermaid_path
    graph = mermaid_path.read_text(encoding="utf-8")
    assert graph == export_mermaid(report["module_map"])
    check_mermaid(graph, report["module_map"])
    return completed, report, graph


def verify():
    repository_results = _result_snapshot()
    temporary_parent = os.environ.get("TMPDIR") or None
    with TemporaryDirectory(prefix="module-dependency-", dir=temporary_parent) as temporary:
        root = Path(temporary)
        project = root / "project"
        package = project / "src" / "shop"
        billing = project / "src" / "billing"
        package.mkdir(parents=True)
        billing.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (billing / "__init__.py").write_text("", encoding="utf-8")
        checkout = package / "checkout.py"
        prices = package / "prices.py"
        tax = billing / "tax.py"
        checkout.write_text(
            "from .prices import PRICE\nfrom billing.tax import TAX\n", encoding="utf-8"
        )
        prices.write_text('import shop.checkout\nPRICE = "prices"\n', encoding="utf-8")
        tax.write_text("import shop.checkout\nTAX = 1\n", encoding="utf-8")
        (project / "src" / "tools.py").write_text("TOOLS = 1\n", encoding="utf-8")
        (project / "src" / "tools-cli.py").write_text("CLI = 1\n", encoding="utf-8")

        initial_output = root / "initial-results"
        initial_mermaid = initial_output / "module-map.mmd"
        completed, report, graph = run_cli(project, initial_output, initial_mermaid)
        module_map = report["module_map"]
        expected_nodes = {
            "billing": "src/billing/__init__.py",
            "billing.tax": "src/billing/tax.py",
            "shop": "src/shop/__init__.py",
            "shop.checkout": "src/shop/checkout.py",
            "shop.prices": "src/shop/prices.py",
            "tools": "src/tools.py",
            "tools-cli": "src/tools-cli.py",
        }
        assert {node["id"]: node["path"] for node in module_map["nodes"]} == expected_nodes
        assert {
            (edge["source"], edge["target"], edge["line"])
            for edge in module_map["edges"]
        } == {
            ("shop.checkout", "shop.prices", 1),
            ("shop.checkout", "billing.tax", 2),
            ("shop.prices", "shop.checkout", 1),
            ("billing.tax", "shop.checkout", 1),
        }
        assert module_map["skipped"] == []
        assert 'subgraph module_group_billing["billing"]' in graph
        assert 'subgraph module_group_shop["shop"]' in graph
        assert 'subgraph module_group_tools["tools"]' in graph
        assert 'subgraph module_group_tools_cli["tools-cli"]' in graph
        assert initial_output.is_relative_to(root)
        assert EMPTY_IMPORT_PROMPT not in completed.stdout
        assert EMPTY_MODULE_PROMPT not in completed.stdout

        checkout.write_text("import math\n", encoding="utf-8")
        prices.write_text("PRICE = 1\n", encoding="utf-8")
        tax.write_text("TAX = 1\n", encoding="utf-8")
        empty_output = root / "empty-results"
        empty_mermaid = empty_output / "module-map.mmd"
        completed, empty_report, empty_graph = run_cli(project, empty_output, empty_mermaid)
        assert empty_report["module_map"]["edges"] == []
        assert empty_report["module_map"]["nodes"] == module_map["nodes"]
        assert empty_report["module_map"]["skipped"] == []
        assert EMPTY_IMPORT_PROMPT in completed.stdout
        assert EMPTY_MODULE_PROMPT not in completed.stdout
        assert empty_graph.startswith("flowchart TD\n")
        assert EMPTY_MERMAID_COMMENT not in empty_graph

        for source in project.rglob("*.py"):
            source.unlink()
        no_modules_output = root / "no-modules-results"
        no_modules_mermaid = no_modules_output / "module-map.mmd"
        completed, no_modules_report, no_modules_graph = run_cli(
            project, no_modules_output, no_modules_mermaid
        )
        assert no_modules_report["module_map"] == {"nodes": [], "edges": [], "skipped": []}
        assert EMPTY_MODULE_PROMPT in completed.stdout
        assert EMPTY_IMPORT_PROMPT not in completed.stdout
        assert no_modules_graph == "flowchart TD\n" + EMPTY_MERMAID_COMMENT

        assert _result_snapshot() == repository_results
    assert not root.exists()


def main():
    verify()
    print(
        "模块依赖关系 CLI 烟测通过：7 个模块、4 个分组、4 条真实导入关系，"
        "含跨组双向边、连字符分组、无依赖及无模块中文提示；临时产物已清理。"
    )


if __name__ == "__main__":
    main()
