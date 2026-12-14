import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "compare_architectures.py"
ARCHITECTURES = ("01-stategraph-agent", "02-agent-handoff-runtime")


class ArchitectureComparisonTests(TestCase):
    def test_cli_runs_both_architectures_against_identical_local_files(self):
        temporary_root = os.environ.get("TMPDIR")
        with tempfile.TemporaryDirectory(dir=temporary_root) as temporary:
            root = Path(temporary)
            input_directory = root / "输入"
            input_directory.mkdir()
            (input_directory / "one-off.csv").write_text("kind,value\nfixture,17\n", encoding="utf-8")
            (input_directory / "two-off.md").write_text("# 临时样例\n实际运行检查\n", encoding="utf-8")
            result_directory = root / "results"
            result = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    "--task", "local-file-sort",
                    "--architectures", *ARCHITECTURES,
                    "--input-dir", str(input_directory),
                    "--output-dir", str(result_directory),
                ],
                cwd=ROOT,
                env={**os.environ, "PYTHONUTF8": "1"},
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("不自动判优", result.stdout)
            self.assertIn("产物清单", result.stdout)
            self.assertIn("table/one-off.csv", result.stdout)
            comparison = json.loads((result_directory / "comparison.json").read_text(encoding="utf-8"))
            self.assertTrue(comparison["input_digests_equal"])
            self.assertIsNone(comparison["winner"])
            for architecture in ARCHITECTURES:
                run_directory = result_directory / architecture
                stats = json.loads((run_directory / "stats.json").read_text(encoding="utf-8"))
                self.assertEqual(stats["completion_status"], "已完成")
                self.assertEqual(stats["output_correctness"], "正确")
                self.assertEqual(stats["tool_calls"], 1)
                self.assertEqual(stats["model_calls"], 0)
                self.assertGreater(stats["elapsed_ms"], 0)
                input_copy = run_directory / "input" / "one-off.csv"
                organized_copy = run_directory / "output" / "table" / "one-off.csv"
                self.assertEqual(input_copy.read_bytes(), organized_copy.read_bytes())
