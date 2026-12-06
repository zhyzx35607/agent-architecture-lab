# Agent Architecture Lab

[![CI](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Core experiments use the standard library](https://img.shields.io/badge/Core%20Experiments-Stdlib%20Only-10B981)

Eight standalone Python 3.12 experiments in stateful graphs, handoffs, browser research, safe coding, debate, Monte Carlo tree search, hierarchical memory and event-driven swarms. Each project uses the standard library, deterministic offline collaborators and local tests. The optional OpenAI-compatible client is opt-in and requires no additional packages. Workflow Studio adds a local visual editor for file-to-briefing workflows.

八个可独立运行的 Python 3.12 标准库实验，涵盖状态图、Agent 交接、浏览器研究、安全代码、辩论、蒙特卡洛树搜索、分层记忆和事件驱动协作。每个项目都提供确定性的离线演示与测试。可选的 OpenAI 兼容客户端只有显式调用时才访问服务，不需要第三方包。

## Projects

| Project | Architecture | Main boundary |
| --- | --- | --- |
| [01 StateGraph](01-stategraph-agent/) | Conditional state transitions and resumable checkpoints | Graph validation and step limits |
| [02 Handoff Runtime](02-agent-handoff-runtime/) | Roles, agent handoffs and tool execution | Explicit allow-lists, approval, call budgets |
| [03 Browser Research](03-browser-research-agent/) | Bounded multi-page evidence collection | HTTPS host allow-list and page budget |
| [04 Safe Coding](04-safe-coding-agent/) | Reviewed repository-local patches | Path confinement and single-use digest approvals |
| [05 Multi-Agent Debate](05-multi-agent-debate/) | Proposer, critic, examination and jury rounds | Bounded rounds, provenance, confidence validation |
| [06 MCTS Search](06-mcts-tree-search-agent/) | UCB1 selection, batched reservations and verified rewards | Search budgets and invalid branch pruning |
| [07 Hierarchical Memory](07-hierarchical-memory-agent/) | Working, episodic, semantic and procedural stores | Tenant-scoped recall and validated fact updates |
| [08 Event-Driven Swarm](08-event-driven-swarm-bus/) | Async subscriptions, leases and causal traces | Backpressure, lease expiry and cycle limits |
| [Workflow Studio](workflow_studio/) | Local visual workflow editor and runner | File-to-briefing steps plus a connected agent graph canvas |

## Compare configured agent personas

Run two or more local adapters against the same task and shared context. The comparison CLI records each persona's answer, separate event trace, tool activity, elapsed time and generated files, then writes JSON and Markdown reports. The browser workspace is available from the local replay server.

```console
python -m agent_architecture_lab.agent_comparison personas
python -m agent_architecture_lab.agent_comparison run \
  --task "Inspect this repository and summarize its entry points." \
  --personas architecture_mapper code_scout \
  --context "Focus on evidence for maintainers." \
  --workspace . --timeout 30 --max-tool-calls 10 --output-dir comparisons
```

The command writes `comparisons/<id>.json` and `comparisons/<id>.md`, with each persona's generated files under `comparisons/<id>/<persona>/`. Add `--json` to print the full report to stdout.

Start the browser workspace separately:

```console
mkdir -p traces
python -m replay_viewer --traces ./traces
```

Open `http://127.0.0.1:8765/` for the comparison workspace and `http://127.0.0.1:8765/replay` for trace replay. Browser reports and generated persona files are saved under `traces/comparisons/`. The deterministic adapters and a repository-inspection walkthrough are in [agent_comparison](agent_architecture_lab/agent_comparison/WALKTHROUGH.md).

Run an individual offline demo with `python demo.py` inside its project directory. Every demo also accepts `--trace path.json`.

## Verification and replay

Run the same command used by Windows and Linux CI:

```console
python run_checks.py
```

It discovers each standard-library unittest suite, runs the offline demos, validates their JSON traces, checks the replay HTTP interface, measures per-project source-line coverage and writes [the architecture matrix](docs/architecture-matrix.md). The suite requires at least 200 tests. Save generated traces with `python run_checks.py --traces ./traces`.

Start the local replay server against a directory of JSON traces:

```console
python -m replay_viewer --traces ./traces
```

Open the loopback URL printed by the server. A trace can also be loaded through the file picker. The viewer includes event navigation, search-tree layout, agent lanes and sandbox patch diffs. Its Workflow Studio panel opens the editor after you start it in another terminal.

## Workflow Studio

Install the editor’s YAML dependency, then start it from the repository root. The current directory is the files root by default. Set `OPENAI_API_KEY` when a workflow includes a `prompt_model` step; local steps do not need provider credentials.

```console
python -m pip install -r workflow_studio/requirements.txt
python -m workflow_studio serve
```

To use another project’s notes, pass its directory while running the command from the repository root with `python -m workflow_studio serve --directory /path/to/project`. The editor opens at `http://127.0.0.1:8766/`. It uses `gpt-4o-mini` by default. Set `OPENAI_BASE_URL` to an HTTPS OpenAI-compatible API base when needed, and change the model in the workflow YAML. The model call uses the repository’s `OpenAIClient` and may incur provider charges.

The editor’s workflow gallery previews each starter’s purpose, required inputs, and result before you launch it. Launching loads an editable copy into the existing editor. The gallery includes offline ticket triage plus model-based project briefing and customer reply examples; see [the workflow gallery](agent_architecture_lab/workflow_gallery/). Run the real-server launch-and-run smoke with `python -m workflow_studio.gallery_smoke`.

Load [the example workflow](workflow_studio/example.yaml), choose a notes file from the project directory, and run it to inspect the file contents, model response and written Markdown. The example writes `release-briefing.md`. Save and reload workflows from the editor’s `workflows/` directory, then open the generated Markdown from the run output. Start the editor in a separate terminal before using the Workflow Studio link in the replay viewer.

For an offline example, open `workflows/step-playground-text.yaml` in the editor. It reads the local support-ticket sample, classifies the supplied ticket, and writes `step-playground-output.md` without contacting a model provider. Select the middle `triage_ticket` step and choose **Try step** to edit its input and inspect the exact saved step configuration. The input picker can reuse a ticket from an earlier full workflow run. Playground attempts are kept separate from full-run history; use **Apply** to save any reviewed configuration edits before running the full workflow.

The editor keeps the most recent 25 full runs for the current Workflow Studio session, including each run’s inputs and step outputs. For a CLI step whose configuration references earlier steps, provide their outputs with `--outputs-json`.

Run that same middle step from the CLI with custom input:

```console
./agent-lab try-step \
  --workflow workflows/step-playground-text.yaml \
  --step triage_ticket \
  --input-json '{"ticket":"I was charged twice for my invoice."}' \
  --directory .
```

Run the focused real-server and CLI smoke with `python -m workflow_studio.step_playground_smoke`.

The isolated runner supports `read_file`, `offline_triage`, `write_markdown`, and `prompt_model` steps. File steps use the selected project directory and its normal path rules; `write_markdown` writes its configured file. `offline_triage` runs locally without credentials. `prompt_model` uses the configured OpenAI-compatible provider and needs its credentials.

You can publish a saved workflow as a local API from the workspace or command line. Add `parameters` to its YAML and reference them with `{{input.name}}`; see the [published workflow guide](agent_architecture_lab/published_workflows/README.md) for the invocation form, OpenAPI URL, run history, and deterministic curl smoke. From the repository root, run `./agent-lab publish workflow workflows/release-briefing-from-project-notes --name release-briefing-api` while Workflow Studio is running.

To exercise the replay viewer launch link and the serve command end to end, run `python -m workflow_studio.smoke` with `OPENAI_API_KEY` set. This live smoke makes two model requests and writes its outputs only to temporary directories.

Run a saved workflow across a CSV from Workflow Studio with **Run with CSV**. The screen previews rows, maps each invocation parameter to a CSV column, reports per-row status and outputs, and links to run details. Rerun selected rows or export a CSV that keeps the original columns and adds step outputs and any row error. The offline support-ticket example and sample data are `workflows/offline-ticket-triage.yaml` and `workflow_studio/support-tickets.csv`. To run it from the command line:

```console
python -m workflow_studio run-csv \
  --workflow workflows/offline-ticket-triage.yaml \
  --csv workflow_studio/support-tickets.csv \
  --map ticket=description \
  --output batch-results.csv
```

Choose **Compare Workflows** in Workflow Studio to run two saved designs on the same text input. The page previews how that input maps to each workflow, links both normal run-detail pages, shows final outputs, a text diff, executed steps and runner-provided usage, and lets you name/save a comparison or export Markdown. The deterministic examples are `workflows/compare-quick-triage.yaml` and `workflows/compare-review-brief.yaml`; exercise the live HTTP flow with `python scripts/smoke-workflow-compare.py`.

### Agent Workflow Canvas

Open `http://127.0.0.1:8766/canvas` after starting Workflow Studio. The canvas edits prompt, tool, router, reviewer, and output nodes; node positions and input mappings are saved as readable YAML. Load the support-triage sample, edit the root `ticket` input, and run it to inspect each node’s output and duration. Prompt nodes can call their selected model when `OPENAI_API_KEY` is set; without a key they show the rendered prompt, so the sample still runs offline. Import and export YAML from the canvas.

Run the end-to-end canvas route, sample load, and workflow check with:

```console
python -m agent_architecture_lab.workflow_canvas.smoke
```

The smoke command runs the real Workflow Studio HTTP server on a temporary local port and verifies the sample produces an output for every configured node.

## Optional OpenAI-compatible API

`shared_sdk.openai_stdlib.OpenAIClient` uses `urllib` and supports non-streaming Chat Completions, Responses and function calling. It obtains credentials from the `OPENAI_API_KEY` environment variable when no key is passed to the constructor. Calls require network access and may incur provider charges. Offline demos and tests never call the client. Streaming is currently unsupported. Token counts are provider-reported when available, with `estimate_tokens` providing a rough offline estimate.

## References and limits

[Source research](sources/AGENT_PROJECTS.md) lists 27 GitHub repository metadata snapshots and license identifiers. Upstream projects are architecture references. This repository does not claim compatibility with them or reproduce their implementations. These examples are educational prototypes, not claims about model quality or production isolation.

## License

MIT, see [LICENSE](LICENSE).
