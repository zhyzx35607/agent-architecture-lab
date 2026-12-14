#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMPDIR="${TMPDIR:-${TEMP:-${TMP:-/tmp}}}"
export TMPDIR
temporary_directory="$(mktemp -d "${TMPDIR%/}/architecture-comparison-smoke.XXXXXX")"
trap 'rm -rf "$temporary_directory"' EXIT
result_directory="$temporary_directory/results"

python3 "$ROOT/scripts/compare_architectures.py" \
  --task local-file-sort \
  --architectures 01-stategraph-agent 02-agent-handoff-runtime \
  --input-dir "$ROOT/examples/architecture_comparison/input" \
  --output-dir "$result_directory"

python3 - "$result_directory" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

result_directory = Path(sys.argv[1])
comparison = json.loads((result_directory / "comparison.json").read_text(encoding="utf-8"))
assert comparison["input_digests_equal"] is True
assert comparison["winner"] is None
assert comparison["results"]["01-stategraph-agent"]["input_files"] == comparison["results"]["02-agent-handoff-runtime"]["input_files"]

for architecture in comparison["architectures"]:
    run_directory = result_directory / architecture
    stats = json.loads((run_directory / "stats.json").read_text(encoding="utf-8"))
    assert stats["completion_status"] == "已完成"
    assert stats["output_correctness"] == "正确"
    assert stats["tool_calls"] == 1
    assert stats["model_calls"] == 0
    assert stats["elapsed_ms"] > 0
    for output in stats["output_files"]:
        content = (run_directory / "output" / output["path"]).read_bytes()
        assert hashlib.sha256(content).hexdigest() == output["sha256"]

print("冒烟断言通过：两个现有入口均实际运行，共用相同输入，各调用一次本地文件工具，产物摘要正确，耗时来自本次运行。")
PY
