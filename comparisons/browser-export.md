# Agent comparison

Comparison ID: `aafd37980486`

## Shared task

Inspect this repository and explain its entry points, verification flow, and trace format.

## Shared context

Focus on useful evidence for someone extending the local agent tooling.

## Winner note

After rerun: code_scout is stronger on trace contract detail; architecture_mapper gives the clearest verification overview.

## architecture_mapper

Status: complete · Elapsed: 1.320s

### Answer

# Repository map

Task: Inspect this repository and explain its entry points, verification flow, and trace format.

Shared context: Focus on useful evidence for someone extending the local agent tooling.

## Entry points and organization

The repository README documents eight standalone architecture experiments and identifies the local verification and replay entry points.

## Verification flow

`run_checks.py` discovers each architecture project, runs its unit tests and offline demo, validates trace output, then runs shared SDK and replay checks. This makes it the repository-wide verification entry point.

## Evidence collected

The README and verification runner were read directly through the configured repository tools. The README describes the eight experiments and documents `python run_checks.py`. The runner executes each experiment's tests and offline demo, validates its trace, then runs shared tests.

### Verification runner evidence

```python
"""Run every offline suite and demo, calibrate the replay schema, and update the matrix."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from benchmarks.compare_all import write_matrix
from shared_sdk.trace import ARCHITECTURES, load_trace

ROOT = Path(__file__).resolve().parent
PROJECTS = ARCHITECTURES
MIN_TESTS = 200


def run(directory, env, arguments):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", *arguments], cwd=directory, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    print(result.stdout, end="", flush=True)
    print(result.stderr, end="", file=sys.stderr, flush=True)
    return result


def verify(scratch, report, export, env):
 …
```


### Tool activity

- `list_files` — list_files completed

```json
{
  "arguments": {
    "pattern": "*.py",
    "limit": 40
  },
  "result": [
    "run_checks.py",
    "01-stategraph-agent/demo.py",
    "01-stategraph-agent/demo_config.py",
    "01-stategraph-agent/src/__init__.py",
    "01-stategraph-agent/src/checkpoint.py",
    "01-stategraph-agent/src/events.py",
    "01-stategraph-agent/src/graph.py",
    "01-stategraph-agent/src/nodes.py",
    "01-stategraph-agent/src/validator.py",
    "01-stategraph-agent/tests/test_agent.py",
    "01-stategraph-agent/tests/test_checkpoint.py",
    "01-stategraph-agent/tests/test_graph.py",
    "01-stategraph-agent/tests/test_nodes.py",
    "01-stategraph-agent/tests/test_validator.py",
    "02-agent-handoff-runtime/agent.py",
    "02-agent-handoff-runtime/config.py",
    "02-agent-handoff-runtime/demo.py",
    "02-agent-handoff-runtime/handoff.py",
    "02-agent-handoff-runtime/logger.py",
    "02-agent-handoff-runtime/protocol.py",
    "02-agent-handoff-runtime/runtime.py",
    "02-agent-handoff-runtime/tool.py",
    "02-agent-handoff-runtime/tests/test_runtime.py",
    "03-browser-research-agent/demo.py",
    "03-browser-research-agent/browser_agent/__init__.py",
    "03-browser-research-agent/browser_agent/adapter.py",
    "03-browser-research-agent/browser_agent/fetcher.py",
    "03-browser-research-agent/browser_agent/mini.py",
    "03-browser-research-agent/browser_agent/mock_browser.py",
    "03-browser-research-agent/browser_agent/security.py",
    "03-browser-research-agent/browser_agent/workflow.py",
    "03-browser-research-agent/tests/test_browser_agent.py",
    "04-safe-coding-agent/demo.py",
    "04-safe-coding-agent/safe_coding_agent.py",
    "04-safe-coding-agent/tests/test_coding_agent.py",
    "05-multi-agent-debate/debate.py",
    "05-multi-agent-debate/demo.py",
    "05-multi-agent-debate/mock.py",
    "05-multi-agent-debate/tests/test_debate.py",
    "06-mcts-tree-search-agent/demo.py"
  ]
}
```
- `read_file` — read_file completed

```json
{
  "arguments": {
    "path": "README.md"
  },
  "result": "# Agent Architecture Lab\n\n[![CI](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml)\n![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)\n![Core experiments use the standard library](https://img.shields.io/badge/Core%20Experiments-Stdlib%20Only-10B981)\n\nEight standalone Python 3.12 experiments in stateful graphs, handoffs, browser research, safe coding, debate, Monte Carlo tree search, hierarchical memory and event-driven swarms. Each project uses the standard library, deterministic offline collaborators and local tests. The optional OpenAI-compatible client is opt-in and requires no additional packages. Workflow Studio adds a local visual editor for file-to-briefing workflows.\n\n八个可独立运行的 Python 3.12 标准库实验，涵盖状态图、Agent 交接、浏览器研究、安全代码、辩论、蒙特卡洛树搜索、分层记忆和事件驱动协作。每个项目都提供确定性的离线演示与测试。可选的 OpenAI 兼容客户端只有显式调用时才访问服务，不需要第三方包。\n\n## Projects\n\n| Project | Architecture | Main boundary |\n| --- | --- | --- |\n| [01 StateGraph](01-stategraph-agent/) | Conditional state transitions and resumable checkpoints | Graph validation and step limits |\n| [02 Handoff Runtime](02-agent-handoff-runtime/) | Roles, agent handoffs and tool execution | Explicit allow-lists, approval, call budgets |\n| [03 Browser Research](03-browser-research-agent/) | Bounded multi-page evidence collection | HTTPS host allow-list and page budget |\n| [04 Safe Coding](04-safe-coding-agent/) | Reviewed repository-local patches | Path confinement and single-use digest approvals |\n| [05 Multi-Agent Debate](05-multi-agent-debate/) | Proposer, critic, examination and jury rounds | Bounded rounds, provenance, confidence validation |\n| [06 MCTS Search](06-mcts-tree-search-agent/) | UCB1 selection, batched reservations and verified rewards | Search budgets and invalid branch pruning |\n| [07 Hierarchical Memory](07-hierarchical-memory-agent/) | Working, episodic, semantic and procedural stores | Tenant-scoped recall and validated fact updates |\n| [08 Event-Driven Swarm](08-event-driven-swarm-bus/) | Async subscriptions, leases and causal traces | Backpressure, lease expiry and cycle limits |\n| [Workflow Studio](workflow_studio/) | Visual file-to-briefing workflow editor | Linear read, model prompt and Markdown output |\n\n## Compare configured agent personas\n\nRun two or more local adapters against the same task and shared context. The comparison CLI records each persona's answer, separate event trace, tool activity, elapsed time and generated files, then writes JSON and Markdown reports. The browser workspace is available from the local replay server.\n\n```console\npython -m agent_architecture_lab.agent_comparison personas\npython -m agent_architecture_lab.agent_comparison run \\\n  --task \"Inspect this repository and summarize its entry points.\" \\\n  --personas architecture_mapper code_scout \\\n  --context \"Focus on evidence for maintainers.\" \\\n  --workspace . --timeout 30 --max-tool-calls 10 --output-dir comparisons\n```\n\nThe command writes `comparisons/<id>.json` and `comparisons/<id>.md`, with each persona's generated files under `comparisons/<id>/<persona>/`. Add `--json` to print the full report to stdout.\n\nStart the browser workspace separately:\n\n```console\nmkdir -p traces\npython -m replay_viewer --traces ./traces\n```\n\nOpen `http://127.0.0.1:8765/` for the comparison workspace and `http://127.0.0.1:8765/replay` for trace replay. Browser reports and generated persona files are saved under `traces/comparisons/`. The deterministic adapters and a repository-inspection walkthrough are in [agent_comparison](agent_architecture_lab/agent_comparison/WALKTHROUGH.md).\n\nRun an individual offline demo with `python demo.py` inside its project directory. Every demo also accepts `--trace path.json`.\n\n## Verification and replay\n\nRun the same command used by Windows and Linux CI:\n\n```console\npython run_checks.py\n```\n\nIt discovers each standard-library unittest suite, runs the offline demos, validates their JSON traces, checks the replay HTTP interface, measures per-project source-line coverage and writes [the architecture matrix](docs/architecture-matrix.md). The suite requires at least 200 tests. Save generated traces with `python run_checks.py --traces ./traces`.\n\nStart the local replay server against a directory of JSON traces:\n\n```console\npython -m replay_viewer --traces ./traces\n```\n\nOpen the loopback URL printed by the server. A trace can also be loaded through the file picker. The viewer includes event navigation, search-tree layout, agent lanes and sandbox patch diffs. Its Workflow Studio panel opens the editor after you start it in another terminal.\n\n## Workflow Studio\n\nInstall the editor’s YAML dependency, set `OPENAI_API_KEY`, then start it from the repository root. The current directory is the files root by default.\n\n```console\npython -m pip install -r workflow_studio/requirements.txt\npython -m workflow_studio serve\n```\n\nTo use another project’s notes, pass its directory while running the command from the repository root with `python -m workflow_studio serve --directory /path/to/project`. The editor opens at `http://127.0.0.1:8766/`. It uses `gpt-4o-mini` by default. Set `OPENAI_BASE_URL` to an HTTPS OpenAI-compatible API base when needed, and change the model in the workflow YAML. The model call uses the repository’s `OpenAIClient` and may incur provider charges.\n\nLoad [the example workflow](workflow_studio/example.yaml), choose a notes file from the project directory, and run it to inspect the file contents, model response and written Markdown. The example writes `release-briefing.md`. Save and reload workflows from the editor’s `workflows/` directory, then open the generated Markdown from the run output. Start the editor in a separate terminal before using the Workflow Studio link in the replay viewer.\n\nTo exercise the replay viewer launch link and the serve command end to end, run `python -m workflow_studio.smoke` with `OPENAI_API_KEY` set. This live smoke makes two model requests and writes its outputs only to temporary directories.\n\n## Optional OpenAI-compatible API\n\n`shared_sdk.openai_stdlib.OpenAIClient` uses `urllib` and supports non-streaming Chat Completions, Responses and function calling. It obtains credentials from the `OPENAI_API_KEY` environment variable when no key is passed to the constructor. Calls require network access and may incur provider charges. Offline demos and tests never call the client. Streaming is currently unsupported. Token counts are provider-reported when available, with `estimate_tokens` providing a rough offline estimate.\n\n## References and limits\n\n[Source research](sources/AGENT_PROJECTS.md) lists 27 GitHub repository metadata snapshots and license identifiers. Upstream projects are architecture references. This repository does not claim compatibility with them or reproduce their implementations. These examples are educational prototypes, not claims about model quality or production isolation.\n\n## License\n\nMIT, see [LICENSE](LICENSE).\n"
}
```
- `read_file` — read_file completed

```json
{
  "arguments": {
    "path": "run_checks.py"
  },
  "result": "\"\"\"Run every offline suite and demo, calibrate the replay schema, and update the matrix.\"\"\"\n\nimport argparse\nimport json\nimport os\nfrom pathlib import Path\nimport re\nimport shutil\nimport subprocess\nimport sys\nimport tempfile\n\nfrom benchmarks.compare_all import write_matrix\nfrom shared_sdk.trace import ARCHITECTURES, load_trace\n\nROOT = Path(__file__).resolve().parent\nPROJECTS = ARCHITECTURES\nMIN_TESTS = 200\n\n\ndef run(directory, env, arguments):\n    result = subprocess.run(\n        [sys.executable, \"-X\", \"utf8\", *arguments], cwd=directory, env=env,\n        capture_output=True, text=True, encoding=\"utf-8\", timeout=180,\n    )\n    print(result.stdout, end=\"\", flush=True)\n    print(result.stderr, end=\"\", file=sys.stderr, flush=True)\n    return result\n\n\ndef verify(scratch, report, export, env):\n    traces = scratch / \"traces\"\n    traces.mkdir()\n    env.update({\"PYTHONUTF8\": \"1\", \"TEMP\": str(scratch), \"TMP\": str(scratch),\n                \"TMPDIR\": str(scratch), \"LAB_TEST_TRACES\": str(traces)})\n    results = {}\n    failures = []\n    for name in PROJECTS:\n        print(f\"\\n{name}\", flush=True)\n        project = ROOT / name\n        requirements = project / \"requirements.txt\"\n        if not (project / \"README.md\").is_file() or not requirements.is_file():\n            failures.append(f\"{name} README or requirements file is missing\")\n            continue\n        if any(line.strip() and not line.lstrip().startswith(\"#\")\n               for line in requirements.read_text(encoding=\"utf-8\").splitlines()):\n            failures.append(f\"{name} declares pip dependencies\")\n            continue\n        metrics = scratch / f\"{name}.metrics.json\"\n        trace_file = traces / f\"{name}.json\"\n        try:\n            project_env = {key: value for key, value in env.items() if key != \"LAB_TEST_TRACES\"}\n            tests = run(project, project_env, [str(ROOT / \"benchmarks\" / \"test_metrics.py\"), str(metrics)])\n            demo = run(project, env, [\"demo.py\", \"--trace\", str(trace_file)])\n            if tests.returncode or demo.returncode or not demo.stdout.strip():\n                raise ValueError(\"Unit tests or offline demo failed\")\n            trace = load_trace(trace_file)\n            if trace[\"architecture\"] != name:\n                raise ValueError(\"Trace architecture does not match its project\")\n            row = json.loads(metrics.read_text(encoding=\"utf-8\"))\n            if not row[\"executable_lines\"]:\n                raise ValueError(\"Missing prototype coverage metrics\")\n            results[name] = {**row, \"steps\": len(trace[\"events\"])}\n        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:\n            failures.append(f\"{name} · {exc}\")\n    print(\"\\nShared SDK and replay tests\", flush=True)\n    shared_tests = 0\n    try:\n        shared = run(ROOT, env, [\"-m\", \"unittest\", \"discover\", \"-s\", \"tests\", \"-v\"])\n        match = re.search(r\"Ran (\\d+) tests? in\", shared.stderr)\n        shared_tests = int(match[1]) if match else 0\n        if shared.returncode or not shared_tests or \"skipped=\" in shared.stderr:\n            failures.append(\"Shared SDK or replay tests failed\")\n        print(\"\\nTool-contract analyzer tests\", flush=True)\n        analyzer = run(ROOT, env, [\"-m\", \"unittest\", \"discover\", \"-s\",\n                                   \"agent_architecture_lab/tests\", \"-v\"])\n        match = re.search(r\"Ran (\\d+) tests? in\", analyzer.stderr)\n        analyzer_tests = int(match[1]) if match else 0\n        shared_tests += analyzer_tests\n        if analyzer.returncode or not analyzer_tests or \"skipped=\" in analyzer.stderr:\n            failures.append(\"Tool-contract analyzer tests failed\")\n    except subprocess.TimeoutExpired:\n        failures.append(\"Shared SDK or replay tests timed out\")\n    print(\"\\nTool-plan compiler tests\", flush=True)\n    tool_plan_tests = 0\n    try:\n        tool_plan = run(ROOT, env, [\"-m\", \"unittest\", \"discover\", \"-s\", \"tool_plan/tests\", \"-v\"])\n        match = re.search(r\"Ran (\\d+) tests? in\", tool_plan.stderr)\n        tool_plan_tests = int(match[1]) if match else 0\n        if tool_plan.returncode or not tool_plan_tests or \"skipped=\" in tool_plan.stderr:\n            failures.append(\"Tool-plan compiler tests failed\")\n    except subprocess.TimeoutExpired:\n        failures.append(\"Tool-plan compiler tests timed out\")\n    count = shared_tests + tool_plan_tests + sum(result[\"tests\"] for result in results.values())\n    print(f\"\\n{count} tests across {len(results)} verified prototypes and shared components\", flush=True)\n    for failure in failures:\n        print(failure, file=sys.stderr)\n    if count < MIN_TESTS:\n        print(f\"Expected at least {MIN_TESTS} passing tests\", file=sys.stderr)\n    if failures or len(results) != len(PROJECTS) or count < MIN_TESTS:\n        return 1\n    write_matrix(report, results)\n    if export:\n        export.mkdir(parents=True, exist_ok=True)\n        for trace_file in traces.glob(\"*.json\"):\n            shutil.copyfile(trace_file, export / trace_file.name)\n    print(f\"Architecture matrix saved to {report.name}\", flush=True)\n    return 0\n\n\ndef main():\n    parser = argparse.ArgumentParser(description=__doc__)\n    parser.add_argument(\"--traces\", type=Path, help=\"Keep the verified demo JSON files in this directory\")\n    args = parser.parse_args()\n    with tempfile.TemporaryDirectory(prefix=\"architecture-verify-\") as directory:\n        return verify(Path(directory), ROOT / \"docs\" / \"architecture-matrix.md\", args.traces, os.environ.copy())\n\n\nif __name__ == \"__main__\":\n    raise SystemExit(main())\n"
}
```

### Produced files

#### repository-map.md

```
# Repository map

Task: Inspect this repository and explain its entry points, verification flow, and trace format.

Shared context: Focus on useful evidence for someone extending the local agent tooling.

## Entry points and organization

The repository README documents eight standalone architecture experiments and identifies the local verification and replay entry points.

## Verification flow

`run_checks.py` discovers each architecture project, runs its unit tests and offline demo, validates trace output, then runs shared SDK and replay checks. This makes it the repository-wide verification entry point.

## Evidence collected

The README and verification runner were read directly through the configured repository tools. The README describes the eight experiments and documents `python run_checks.py`. The runner executes each experiment's tests and offline demo, validates its trace, then runs shared tests.

### Verification runner evidence

```python
"""Run every offline suite and demo, calibrate the replay schema, and update the matrix."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from benchmarks.compare_all import write_matrix
from shared_sdk.trace import ARCHITECTURES, load_trace

ROOT = Path(__file__).resolve().parent
PROJECTS = ARCHITECTURES
MIN_TESTS = 200


def run(directory, env, arguments):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", *arguments], cwd=directory, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    print(result.stdout, end="", flush=True)
    print(result.stderr, end="", file=sys.stderr, flush=True)
    return result


def verify(scratch, report, export, env):
 …
```
```

### Annotation

Rerun: the evidence trail links README to run_checks.py.

## code_scout

Status: complete · Elapsed: 1.299s

### Answer

# Implementation signals

Task: Inspect this repository and explain its entry points, verification flow, and trace format.

Shared context: Focus on useful evidence for someone extending the local agent tooling.

## Likely inspection seams

The search results locate the handoff runtime and the replay HTTP server. These are useful seams for tracing how agents emit activity and how local users inspect that activity.

## Trace contract

`shared_sdk/trace.py` defines a versioned JSON envelope with sequential events, non-empty kind and label fields, and JSON-compatible data. It also checks tree-node parent references before writing.

## Search evidence

### Runtime definition

```text
{'path': '02-agent-handoff-runtime/runtime.py', 'line': 44, 'text': '    def call_tool(self, actor: str, tool_name: str, args: dict[str, Any], *, approved: bool = False) -> Any:'}
```

### Replay server definition

```text
{'path': 'replay_viewer/__init__.py', 'line': 38, 'text': 'def make_server(directory, port=8765):'}
```

### Trace-writing definition

```text
{'path': 'shared_sdk/trace.py', 'line': 65, 'text': 'def write_trace(path, architecture, events):'}
```

The schema implementation was read through `read_file shared_sdk/trace.py`.


### Tool activity

- `search_text` — search_text completed

```json
{
  "arguments": {
    "query": "def call_tool(",
    "pattern": "02-agent-handoff-runtime/*.py",
    "limit": 1
  },
  "result": [
    {
      "path": "02-agent-handoff-runtime/runtime.py",
      "line": 44,
      "text": "    def call_tool(self, actor: str, tool_name: str, args: dict[str, Any], *, approved: bool = False) -> Any:"
    }
  ]
}
```
- `search_text` — search_text completed

```json
{
  "arguments": {
    "query": "def make_server(",
    "pattern": "replay_viewer/*.py",
    "limit": 1
  },
  "result": [
    {
      "path": "replay_viewer/__init__.py",
      "line": 38,
      "text": "def make_server(directory, port=8765):"
    }
  ]
}
```
- `search_text` — search_text completed

```json
{
  "arguments": {
    "query": "def write_trace(",
    "pattern": "shared_sdk/*.py",
    "limit": 1
  },
  "result": [
    {
      "path": "shared_sdk/trace.py",
      "line": 65,
      "text": "def write_trace(path, architecture, events):"
    }
  ]
}
```
- `read_file` — read_file completed

```json
{
  "arguments": {
    "path": "shared_sdk/trace.py"
  },
  "result": "\"\"\"Versioned interchange format for the local demos and replay viewer.\"\"\"\n\nimport json\nfrom pathlib import Path\n\nARCHITECTURES = (\n    \"01-stategraph-agent\",\n    \"02-agent-handoff-runtime\",\n    \"03-browser-research-agent\",\n    \"04-safe-coding-agent\",\n    \"05-multi-agent-debate\",\n    \"06-mcts-tree-search-agent\",\n    \"07-hierarchical-memory-agent\",\n    \"08-event-driven-swarm-bus\",\n)\nMAX_BYTES = 4 * 1024 * 1024\n\n\ndef validate_trace(trace):\n    \"\"\"Validate the envelope, event order and tree references.\"\"\"\n    if not isinstance(trace, dict) or type(trace.get(\"version\")) is not int or trace[\"version\"] != 1:\n        raise ValueError(\"Expected trace schema version 1\")\n    if trace.get(\"architecture\") not in ARCHITECTURES:\n        raise ValueError(\"Unknown trace architecture\")\n    events = trace.get(\"events\")\n    if not isinstance(events, list) or not events:\n        raise ValueError(\"Expected at least one trace event\")\n    tree_nodes = set()\n    for sequence, event in enumerate(events, 1):\n        if not isinstance(event, dict) or type(event.get(\"sequence\")) is not int or event[\"sequence\"] != sequence:\n            raise ValueError(f\"Invalid event sequence at {sequence}\")\n        for field in (\"kind\", \"label\"):\n            if not isinstance(event.get(field), str) or not event[field].strip():\n                raise ValueError(f\"Invalid event {field} at {sequence}\")\n        data = event.get(\"data\", {})\n        if not isinstance(data, dict):\n            raise ValueError(f\"Expected event data object at {sequence}\")\n        if event[\"kind\"] == \"tree_node\":\n            node = data.get(\"id\")\n            parent = data.get(\"parent\")\n            visits = data.get(\"visits\")\n            if (not isinstance(node, str) or not node or node in tree_nodes\n                    or (parent is not None and (not isinstance(parent, str) or parent not in tree_nodes))\n                    or type(visits) is not int or visits < 0):\n                raise ValueError(f\"Invalid tree node at {sequence}\")\n            tree_nodes.add(node)\n    try:\n        json.dumps(trace, allow_nan=False)\n    except (TypeError, ValueError) as exc:\n        raise ValueError(\"Trace contains non-JSON values\") from exc\n    return trace\n\n\ndef decode_trace(raw):\n    if len(raw) > MAX_BYTES:\n        raise ValueError(\"Trace exceeds the replay size limit\")\n    return validate_trace(json.loads(raw))\n\n\ndef load_trace(path):\n    with Path(path).open(\"rb\") as handle:\n        return decode_trace(handle.read(MAX_BYTES + 1))\n\n\ndef write_trace(path, architecture, events):\n    trace = validate_trace({\n        \"version\": 1,\n        \"architecture\": architecture,\n        \"events\": [{**event, \"sequence\": number} for number, event in enumerate(events, 1)],\n    })\n    raw = (json.dumps(trace, ensure_ascii=False, allow_nan=False, indent=2) + \"\\n\").encode(\"utf-8\")\n    if len(raw) > MAX_BYTES:\n        raise ValueError(\"Trace exceeds the replay size limit\")\n    Path(path).write_bytes(raw)\n\n\ndef export_demo_trace(architecture, events):\n    \"\"\"Parse the optional flag used by the original four standalone demos.\"\"\"\n    import argparse\n\n    parser = argparse.ArgumentParser()\n    parser.add_argument(\"--trace\", type=Path)\n    args = parser.parse_args()\n    if args.trace:\n        write_trace(args.trace, architecture, events)\n"
}
```

### Produced files

#### implementation-signals.md

```
# Implementation signals

Task: Inspect this repository and explain its entry points, verification flow, and trace format.

Shared context: Focus on useful evidence for someone extending the local agent tooling.

## Likely inspection seams

The search results locate the handoff runtime and the replay HTTP server. These are useful seams for tracing how agents emit activity and how local users inspect that activity.

## Trace contract

`shared_sdk/trace.py` defines a versioned JSON envelope with sequential events, non-empty kind and label fields, and JSON-compatible data. It also checks tree-node parent references before writing.

## Search evidence

### Runtime definition

```text
{'path': '02-agent-handoff-runtime/runtime.py', 'line': 44, 'text': '    def call_tool(self, actor: str, tool_name: str, args: dict[str, Any], *, approved: bool = False) -> Any:'}
```

### Replay server definition

```text
{'path': 'replay_viewer/__init__.py', 'line': 38, 'text': 'def make_server(directory, port=8765):'}
```

### Trace-writing definition

```text
{'path': 'shared_sdk/trace.py', 'line': 65, 'text': 'def write_trace(path, architecture, events):'}
```

The schema implementation was read through `read_file shared_sdk/trace.py`.
```

### Annotation

Rerun: the trace contract explanation includes sequence, label, data, and tree checks.
