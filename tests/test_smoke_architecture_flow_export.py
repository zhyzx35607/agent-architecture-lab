from pathlib import PureWindowsPath
import unittest

from agent_architecture_lab.workflow_canvas.graph import export_markdown, export_mermaid
from scripts.smoke_architecture_flow_export import _check_markdown


class WorkflowExportSmokeTests(unittest.TestCase):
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
