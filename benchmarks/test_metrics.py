"""Run one prototype's suite and calculate executable Python line coverage."""

import argparse
import dis
import json
from pathlib import Path
import sys
import trace
from types import CodeType
import unittest


def executable_lines(code):
    lines = {line for _, line in dis.findlinestarts(code) if line > 0}
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            lines.update(executable_lines(constant))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    project = Path.cwd()
    sys.path.insert(0, str(project))
    tracer = trace.Trace(count=True, trace=False)
    ignored = {"tests", "__pycache__"}
    files = [
        path for path in project.rglob("*.py")
        if not ignored.intersection(path.relative_to(project).parts) and path.name != "demo.py"
    ]

    def run():
        suite = unittest.defaultTestLoader.discover("tests")
        return unittest.TextTestRunner(verbosity=2).run(suite)

    result = tracer.runfunc(run)
    executed = set(tracer.results().counts)
    covered = total = 0
    for file in files:
        name = str(file)
        lines = executable_lines(compile(file.read_bytes(), name, "exec"))
        covered += sum((name, line) in executed for line in lines)
        total += len(lines)
    metrics = {
        "tests": result.testsRun,
        "skipped": len(result.skipped),
        "covered_lines": covered,
        "executable_lines": total,
    }
    args.output.write_text(json.dumps(metrics), encoding="utf-8")
    return int(not result.wasSuccessful() or bool(result.skipped) or result.testsRun == 0)


if __name__ == "__main__":
    raise SystemExit(main())
