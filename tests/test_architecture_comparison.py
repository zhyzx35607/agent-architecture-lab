import json
import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import MagicMock, patch

from replay_viewer.__main__ import main as replay_viewer_main


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "compare_architectures.py"
ARCHITECTURES = ("01-stategraph-agent", "02-agent-handoff-runtime")


class ArchitectureComparisonTests(TestCase):
    def test_replay_viewer_help_is_in_chinese(self):
        result = subprocess.run(
            [sys.executable, "-m", "replay_viewer", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("用法：", result.stdout)
        self.assertIn("选项：", result.stdout)
        self.assertIn("显示此帮助信息并退出", result.stdout)

    def test_replay_viewer_startup_message_is_chinese_and_keeps_the_url(self):
        server = MagicMock()
        server.__enter__.return_value = server
        server.server_address = ("127.0.0.1", 4567)
        output = StringIO()

        with patch("replay_viewer.__main__.make_server", return_value=server):
            with patch("sys.argv", ["replay_viewer", "--port", "0"]):
                with redirect_stdout(output):
                    replay_viewer_main()

        self.assertEqual(
            output.getvalue(),
            "比较与回放服务已启动 http://127.0.0.1:4567/\n",
        )
        server.serve_forever.assert_called_once_with()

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
            model_outputs_by_architecture = {}
            for architecture in ARCHITECTURES:
                run_directory = result_directory / architecture
                stats = json.loads((run_directory / "stats.json").read_text(encoding="utf-8"))
                self.assertEqual(stats["completion_status"], "已完成")
                self.assertEqual(stats["output_correctness"], "正确")
                self.assertEqual(stats["tool_calls"], 1)
                self.assertEqual(stats["model_calls"], 1)
                self.assertEqual(len(stats["model_outputs"]), stats["model_calls"])
                model_output = stats["model_outputs"][0]
                expected_method = "generate" if architecture == ARCHITECTURES[0] else "respond"
                self.assertEqual(model_output["method"], expected_method)
                self.assertIn("one-off.csv", model_output["prompt"])
                self.assertIn("two-off.md", model_output["prompt"])
                expected_model_output = (
                    "offline-stub: model calls are disabled"
                    if architecture == ARCHITECTURES[0]
                    else f"offline: {model_output['prompt'].strip()}"
                )
                self.assertEqual(model_output["output"], expected_model_output)
                self.assertIn(model_output["output"], stats["model_usage"])
                self.assertEqual(
                    comparison["results"][architecture]["model_outputs"],
                    stats["model_outputs"],
                )
                model_outputs_by_architecture[architecture] = model_output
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
                    "event_count", "elapsed_ms", "model_calls", "model_usage",
                ):
                    self.assertIn(f'"{metric}"', serialized_events)
                    self.assertIn(
                        json.dumps(stats[metric], ensure_ascii=False), serialized_events,
                    )
                self.assertEqual(events[-1]["data"]["model_outputs"], stats["model_outputs"])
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
            self.assertEqual(
                model_outputs_by_architecture[ARCHITECTURES[0]]["prompt"],
                model_outputs_by_architecture[ARCHITECTURES[1]]["prompt"],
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
