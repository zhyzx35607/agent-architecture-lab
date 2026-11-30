"""Safe patch demo. Everything is confined to a temporary subdirectory under this project."""
from difflib import unified_diff
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared_sdk.trace import export_demo_trace

import tempfile
from safe_coding_agent import Rejected, SafeCodingAgent

def main():
    root=Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="safe-coding-demo-",dir=root) as directory:
        file=Path(directory)/"sample.py";file.write_text("def total(items):\n    return sum(items)\n",encoding="utf-8")
        agent=SafeCodingAgent(directory);print("Indexed:",agent.search("sum"))
        proposal=agent.propose_patch("sample.py","return sum(items)","return sum(items, 0)")
        print("Reviewed patch SHA-256:",proposal.patch_sha)
        original = file.read_text(encoding="utf-8")
        try:
            agent.approve(proposal, "incorrect review digest")
        except Rejected as error:
            blocked = str(error)
        else:
            raise AssertionError("Invalid approval accepted")
        receipt=agent.approve(proposal,proposal.patch_sha)
        changed=agent.apply(proposal,receipt)
        print("Approved patch applied within owned temporary sandbox:",changed.parent==Path(directory).resolve())
        print("AST validation:",agent.verify_python(file.read_text(encoding="utf-8")))

        updated = file.read_text(encoding="utf-8")
        diff = "".join(unified_diff(
            original.splitlines(keepends=True), updated.splitlines(keepends=True),
            fromfile="a/sample.py", tofile="b/sample.py",
        ))
        export_demo_trace("04-safe-coding-agent", [
            {"kind": "patch_review", "label": "Review proposed patch", "data": {"diff": diff}},
            {"kind": "approval_blocked", "label": blocked},
            {"kind": "approval_granted", "label": "Reviewed digest matched"},
            {"kind": "patch_applied", "label": "Applied inside sandbox", "data": {"diff": diff}},
        ])

    print("Temporary sandbox removed.")

if __name__=="__main__":main()
