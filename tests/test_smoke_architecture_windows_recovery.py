"""通过真实子进程验证 Windows 离线演示恢复入口。"""

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

from scripts.smoke_offline_demos_recovery import EXPECTATIONS
from shared_sdk.trace import ARCHITECTURES, load_trace


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "smoke_architecture_windows_recovery.py"
TEMPORARY_ROOT = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP")


class ArchitectureWindowsRecoverySmokeTests(unittest.TestCase):
    def run_smoke(self, output_directory, *arguments, evidence_directory=None):
        interpreter = ["py", "-3.12"] if os.name == "nt" else [sys.executable]
        command = [*interpreter, SCRIPT.relative_to(ROOT).as_posix()]
        temporary_directory = output_directory.parent
        if evidence_directory is None:
            command.extend(["--output-dir", str(output_directory)])
        else:
            temporary_directory = output_directory
            temporary_directory.mkdir(parents=True, exist_ok=True)
        environment = {
            **os.environ,
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            **{name: str(temporary_directory) for name in ("TMPDIR", "TEMP", "TMP")},
        }
        result = subprocess.run(
            [*command, *arguments],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=90,
            check=False,
        )
        if evidence_directory is not None:
            (evidence_directory / "stdout.txt").write_text(result.stdout, encoding="utf-8")
            (evidence_directory / "stderr.txt").write_text(result.stderr, encoding="utf-8")
            (evidence_directory / "process.json").write_text(
                json.dumps({
                    "command": result.args,
                    "cwd": str(ROOT),
                    "returncode": result.returncode,
                    "platform": platform.system(),
                    "python_version": platform.python_version(),
                }, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return result

    def test_runs_eight_real_demos_and_preserves_platform_metadata_and_artifacts(self):
        """保留真实演示输出与轨迹，并如实标记执行平台。"""
        with tempfile.TemporaryDirectory(
            prefix="architecture-windows-recovery-", dir=TEMPORARY_ROOT,
        ) as temporary:
            evidence_directory = None
            if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_TEMP"):
                evidence_directory = (
                    Path(os.environ["RUNNER_TEMP"])
                    / "offline-demos-recovery" / "architecture-windows-entry"
                )
            output_directory = (evidence_directory or Path(temporary)) / "含空格 演示结果"
            result = self.run_smoke(output_directory, evidence_directory=evidence_directory)

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Offline demos passed: 8/8", result.stdout)
            if evidence_directory is not None:
                artifact_paths = [
                    line.removeprefix("Artifacts saved to ")
                    for line in result.stdout.splitlines()
                    if line.startswith("Artifacts saved to ")
                ]
                self.assertEqual(len(artifact_paths), 1, result.stdout)
                output_directory = Path(artifact_paths[0])
            summary = json.loads((output_directory / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(summary["exit_code"], result.returncode)
            self.assertEqual(summary["platform"], platform.system())
            if os.name == "nt":
                self.assertTrue(summary["python_version"].startswith("3.12."), summary)
            else:
                self.assertEqual(summary["python_version"], platform.python_version())
                self.assertIn("不等于 Windows 通过", result.stdout, "其他平台不能声称完成 Windows 验收")
            self.assertIn(summary["platform"], result.stdout)
            self.assertIn(summary["python_version"], result.stdout)
            self.assertEqual(
                [demo["architecture"] for demo in summary["results"]], list(ARCHITECTURES),
            )
            for demo in summary["results"]:
                architecture = demo["architecture"]
                with self.subTest(architecture=architecture):
                    self.assertEqual(demo["status"], "passed", demo)
                    self.assertEqual(demo["returncode"], 0, demo)
                    for artifact, filename in (
                        ("stdout", "stdout.txt"), ("stderr", "stderr.txt"), ("trace", "trace.json"),
                    ):
                        self.assertEqual(demo[artifact], f"{architecture}/{filename}")
                        self.assertTrue((output_directory / demo[artifact]).is_file(), demo)
                    stdout = (output_directory / demo["stdout"]).read_text(encoding="utf-8")
                    for fragment in EXPECTATIONS[architecture]["stdout"]:
                        self.assertIn(fragment, stdout)
                    trace = load_trace(output_directory / demo["trace"])
                    self.assertEqual(trace["architecture"], architecture)
                    self.assertEqual(demo["event_count"], len(trace["events"]))
                    self.assertGreater(demo["event_count"], 0)
                    events = iter(trace["events"])
                    for kind, facts in EXPECTATIONS[architecture]["events"]:
                        self.assertTrue(
                            any(
                                event["kind"] == kind
                                and all(
                                    event.get("data", {}).get(key) == value
                                    for key, value in facts.items()
                                )
                                for event in events
                            ),
                            f"原始轨迹缺少有序事件：{kind}，数据：{facts}",
                        )

    def test_invalid_timeout_propagates_failure_without_running_demos(self):
        """入口保留参数错误的退出码，不启动八个演示。"""
        with tempfile.TemporaryDirectory(
            prefix="architecture-windows-recovery-invalid-", dir=TEMPORARY_ROOT,
        ) as temporary:
            output_directory = Path(temporary) / "无效参数结果"
            result = self.run_smoke(output_directory, "--timeout", "0")

            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("--timeout", result.stderr)
            self.assertNotIn("PASS ", result.stdout)
            self.assertFalse((output_directory / "summary.json").exists())


if __name__ == "__main__":
    unittest.main()
