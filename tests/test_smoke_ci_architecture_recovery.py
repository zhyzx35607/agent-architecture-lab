"""End-to-end checks for the CI architecture recovery smoke script."""

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from scripts import smoke_ci_architecture_recovery as smoke


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "smoke_ci_architecture_recovery.py"


class CIArchitectureRecoverySmokeTests(unittest.TestCase):
    def test_starts_homepage_runs_offline_workflow_and_recovers_result_after_restart(self):
        environment = {
            **os.environ,
            "OPENAI_API_KEY": "must-not-be-used",
            "OPENAI_BASE_URL": "http://127.0.0.1:1/must-not-be-contacted",
        }
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("CI architecture recovery smoke passed", result.stdout)

    def test_rejects_a_failed_offline_workflow(self):
        with patch.object(
            smoke,
            "_json_response",
            side_effect=[
                {"run_id": "run-failed"},
                {"status": "failed", "error": "offline step failed"},
            ],
        ):
            with self.assertRaisesRegex(RuntimeError, "Offline canvas workflow failed: offline step failed"):
                smoke._run_workflow(8765, {}, {})


if __name__ == "__main__":
    unittest.main()
