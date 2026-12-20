import json
import os
from pathlib import PureWindowsPath
import subprocess
import sys
import tempfile
import unittest

from agent_architecture_lab.workflow_canvas.graph import export_markdown, export_mermaid
from scripts.smoke_architecture_flow_export import _check_markdown, _isolated_python_command


class WorkflowExportSmokeTests(unittest.TestCase):
    def test_isolated_python_uses_utf8_despite_conflicting_environment(self):
        code = """import json, site, sys
print(json.dumps({
    "isolated": sys.flags.isolated,
    "utf8_mode": sys.flags.utf8_mode,
    "explicit_utf8": sys._xoptions.get("utf8"),
    "stdout_encoding": sys.stdout.encoding,
    "user_site_enabled": site.ENABLE_USER_SITE,
    "sys_path": sys.path,
    "text": sys.argv[1],
}, ensure_ascii=False))
"""
        text = '中文 "引号" | 管道 \\ 路径 & <tag> [方括号]'
        with tempfile.TemporaryDirectory() as working:
            environment = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp1252",
                               PYTHONPATH=working, PYTHONHOME=working)
            completed = subprocess.run(
                _isolated_python_command(sys.executable, code, text), cwd=working,
                env=environment, capture_output=True, check=True,
            )
        probe = json.loads(completed.stdout.decode("utf-8"))
        self.assertEqual(probe["isolated"], 1)
        self.assertEqual(probe["utf8_mode"], 1)
        self.assertIs(probe["explicit_utf8"], True)
        self.assertEqual(probe["stdout_encoding"], "utf-8")
        self.assertFalse(probe["user_site_enabled"])
        self.assertNotIn(working, probe["sys_path"])
        self.assertEqual(probe["text"], text)
        self.assertEqual(completed.stderr, b"")

    def test_windows_source_is_portable_but_must_match_exactly(self):
        workflow = {
            "name": "中文流程",
            "nodes": [{"id": "only", "type": "output", "template": "done"}],
        }
        source = PureWindowsPath("C:/examples/客服.yaml")
        graph = export_mermaid(workflow)
        markdown = export_markdown(workflow, source=source)

        _check_markdown(markdown, graph, workflow, source)

        with self.assertRaisesRegex(RuntimeError, "source identity"):
            _check_markdown(markdown, graph, workflow, source.with_name("其他.yaml"))


if __name__ == "__main__":
    unittest.main()
