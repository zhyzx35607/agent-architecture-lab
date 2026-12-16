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
            nested_input = input_directory / "批次一"
            nested_input.mkdir(parents=True)
            (nested_input / "one-off.csv").write_text("kind,value\nfixture,17\n", encoding="utf-8")
            (nested_input / "two-off.md").write_text("# 临时样例\n实际运行检查\n", encoding="utf-8")
            (input_directory / "readme.bin").write_bytes(b"opaque fixture\x00")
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
            self.assertIn("table/批次一/one-off.csv", result.stdout)
            comparison = json.loads((result_directory / "comparison.json").read_text(encoding="utf-8"))
            self.assertTrue(comparison["input_digests_equal"])
            self.assertIsNone(comparison["winner"])
            self.assertEqual(comparison["architectures"], list(ARCHITECTURES))
            self.assertEqual(set(comparison["results"]), set(ARCHITECTURES))
            expected_output_paths = {
                "table/批次一/one-off.csv",
                "markdown/批次一/two-off.md",
                "other/readme.bin",
            }
            for architecture in ARCHITECTURES:
                run_directory = result_directory / architecture
                stats = json.loads((run_directory / "stats.json").read_text(encoding="utf-8"))
                self.assertEqual(stats["completion_status"], "已完成")
                self.assertEqual(stats["output_correctness"], "正确")
                self.assertEqual(stats["tool_calls"], 1)
                self.assertEqual(stats["model_calls"], 0)
                self.assertGreater(stats["elapsed_ms"], 0)
                trace = json.loads((run_directory / "trace.json").read_text(encoding="utf-8"))
                self.assertEqual(trace["version"], 1)
                self.assertEqual(trace["architecture"], architecture)
                events = trace["events"]
                self.assertTrue(events)
                self.assertEqual(
                    [event.get("sequence") for event in events],
                    list(range(1, len(events) + 1)),
                )
                self.assertTrue(all(
                    isinstance(event.get("kind"), str) and event["kind"].strip()
                    and isinstance(event.get("label"), str) and event["label"].strip()
                    and isinstance(event.get("data"), dict)
                    for event in events
                ))
                serialized_events = json.dumps(events, ensure_ascii=False, sort_keys=True)
                for metric in (
                    "completion_status", "output_correctness", "tool_calls", "execution_steps",
                    "event_count", "elapsed_ms", "model_calls",
                ):
                    self.assertIn(f'"{metric}"', serialized_events)
                    self.assertIn(
                        json.dumps(stats[metric], ensure_ascii=False), serialized_events,
                    )
                input_manifest = stats["input_files"]
                output_manifest = stats["output_files"]
                self.assertEqual(
                    {entry["path"] for entry in input_manifest},
                    {"批次一/one-off.csv", "批次一/two-off.md", "readme.bin"},
                )
                self.assertEqual(
                    {entry["path"] for entry in output_manifest},
                    expected_output_paths,
                )
                for entry in output_manifest:
                    self.assertIn(entry["path"], serialized_events)
                    self.assertIn(entry["sha256"], serialized_events)
                    relative_path = Path(entry["path"])
                    input_relative_path = Path(*relative_path.parts[1:])
                    self.assertEqual(
                        (run_directory / "input" / input_relative_path).read_bytes(),
                        (run_directory / "output" / relative_path).read_bytes(),
                    )
                self.assertEqual(
                    input_manifest,
                    json.loads(
                        (result_directory / ARCHITECTURES[0] / "stats.json")
                        .read_text(encoding="utf-8")
                    )["input_files"],
                )

    def test_cli_rejects_output_directory_inside_input_directory(self):
        temporary_root = os.environ.get("TMPDIR")
        with tempfile.TemporaryDirectory(dir=temporary_root) as temporary:
            input_directory = Path(temporary) / "输入"
            input_directory.mkdir()
            source = input_directory / "source.txt"
            source.write_text("preserve this input", encoding="utf-8")
            nested_output = input_directory / "results"
            result = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    "--architectures", *ARCHITECTURES,
                    "--input-dir", str(input_directory),
                    "--output-dir", str(nested_output),
                ],
                cwd=ROOT,
                env={**os.environ, "PYTHONUTF8": "1"},
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )

            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("结果目录不能与输入目录重叠", result.stderr)
            self.assertFalse(nested_output.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "preserve this input")
