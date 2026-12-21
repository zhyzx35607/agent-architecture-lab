"""End-to-end checks for the cross-platform offline demo recovery smoke."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import smoke_offline_demos_recovery as smoke


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "smoke_offline_demos_recovery.py"


class OfflineDemoRecoverySmokeTests(unittest.TestCase):
    def test_runs_all_real_demos_and_retains_artifacts(self):
        temporary_root = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP")
        with tempfile.TemporaryDirectory(prefix="offline-demo-recovery-test-", dir=temporary_root) as temporary:
            output_directory = Path(temporary) / "结果"
            environment = {
                **os.environ,
                "OPENAI_API_KEY": "test-key-must-not-reach-demos",
                "OPENAI_BASE_URL": "http://127.0.0.1:1/must-not-be-contacted",
                "PYTHONUTF8": "1",
            }
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--output-dir", str(output_directory)],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=90,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            summary = json.loads((output_directory / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(summary["exit_code"], result.returncode)
            self.assertEqual(len(summary["results"]), 8)
            for demo in summary["results"]:
                self.assertEqual(demo["status"], "passed", demo)
                self.assertEqual(demo["returncode"], 0)
                self.assertGreater(demo["event_count"], 0)
                for artifact in (demo["stdout"], demo["stderr"], demo["trace"]):
                    self.assertTrue((output_directory / artifact).is_file(), artifact)
            self.assertIn("Offline demos passed: 8/8", result.stdout)

    def test_default_artifacts_follow_system_temporary_directory(self):
        temporary_root = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP")
        with tempfile.TemporaryDirectory(prefix="offline-demo-recovery-default-", dir=temporary_root) as temporary:
            temporary_directory = Path(temporary).resolve() / "临时产物"
            temporary_directory.mkdir()
            environment = {
                **os.environ,
                "TMPDIR": str(temporary_directory),
                "TEMP": str(temporary_directory),
                "TMP": str(temporary_directory),
            }
            result = subprocess.run(
                [sys.executable, str(SCRIPT)],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=90,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            artifact_directories = list(temporary_directory.glob("offline-demos-recovery-*"))
            self.assertEqual(len(artifact_directories), 1)
            output_directory = artifact_directories[0]
            summary = json.loads((output_directory / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(len(summary["results"]), 8)
            self.assertIn(f"Artifacts saved to {output_directory}", result.stdout)

    def test_child_processes_receive_no_model_configuration(self):
        temporary_root = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP")
        with tempfile.TemporaryDirectory(prefix="offline-demo-recovery-env-", dir=temporary_root) as temporary:
            environment = {
                "OPENAI_API_KEY": "must-be-removed",
                "OPENAI_BASE_URL": "http://127.0.0.1:1/must-be-removed",
                "offline_smoke_sentinel": "preserved",
            }
            with patch.dict(os.environ, environment, clear=True), patch.object(
                smoke.subprocess, "run", return_value=subprocess.CompletedProcess([], 1),
            ) as run, patch("builtins.print"):
                self.assertEqual(smoke.run_demos(Path(temporary), 60), 1)

            self.assertEqual(run.call_count, 8)
            for call in run.call_args_list:
                child_environment = call.kwargs["env"]
                normalized_environment = {key.upper(): value for key, value in child_environment.items()}
                self.assertFalse({"OPENAI_API_KEY", "OPENAI_BASE_URL"} & normalized_environment.keys())
                self.assertEqual(normalized_environment["OFFLINE_SMOKE_SENTINEL"], "preserved")
                self.assertEqual(normalized_environment["PYTHONUTF8"], "1")
                self.assertEqual(normalized_environment["PYTHONIOENCODING"], "utf-8")

    def test_cp1252_process_retains_artifacts_under_unicode_output_path(self):
        temporary_root = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP")
        with tempfile.TemporaryDirectory(prefix="offline-demo-recovery-cp1252-", dir=temporary_root) as temporary:
            output_directory = Path(temporary) / "结果"
            environment = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--output-dir", str(output_directory)],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                timeout=90,
                check=False,
            )

            stdout = result.stdout.decode("cp1252")
            stderr = result.stderr.decode("cp1252")
            self.assertEqual(result.returncode, 0, stdout + stderr)
            summary = json.loads((output_directory / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "passed")
            self.assertEqual(len(summary["results"]), 8)
            self.assertIn("Artifacts saved to", stdout)
            self.assertIn(r"\u7ed3\u679c", stdout)

    def test_returns_failure_when_a_demo_times_out(self):
        temporary_root = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP")
        with tempfile.TemporaryDirectory(prefix="offline-demo-recovery-timeout-", dir=temporary_root) as temporary:
            output_directory = Path(temporary) / "results"
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--output-dir", str(output_directory), "--timeout", "0.000000001"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                check=False,
            )

            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            summary = json.loads((output_directory / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "failed")
            self.assertEqual(summary["exit_code"], result.returncode)
            self.assertTrue(all(demo["status"] == "failed" for demo in summary["results"]))
            self.assertIn("Offline demos passed: 0/8", result.stdout)


if __name__ == "__main__":
    unittest.main()
