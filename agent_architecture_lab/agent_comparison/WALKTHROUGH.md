# Compare two repository-inspection personas

The local personas run through configured Python command adapters. Each adapter first requests repository tools, then receives the tool results and writes an answer plus a Markdown artifact. The comparison keeps each persona's tool events and elapsed time in its own result row.

List the available adapter configurations with `python3 -m agent_architecture_lab.agent_comparison personas`.

## Run from the CLI

From the repository root, run both personas against the same task and shared context:

```console
python3 -m agent_architecture_lab.agent_comparison run \
  --task "Inspect this repository and explain its entry points, verification flow, and trace format." \
  --personas architecture_mapper code_scout \
  --context "Focus on useful evidence for someone extending the local agent tooling." \
  --workspace . \
  --timeout 30 \
  --max-tool-calls 10 \
  --output-dir comparisons
```

`architecture_mapper` reads the README and the repository verification runner. `code_scout` searches for runtime and replay-server definitions, then reads the trace schema. Both use the same inspection task and context while keeping their tool events, answer, elapsed time, and generated Markdown file in separate results.

With `--output-dir comparisons`, the CLI writes `comparisons/<id>.json` and `comparisons/<id>.md`. Generated files are stored under `comparisons/<id>/<persona>/`. The default output directory is `comparison-runs`. Add `--json` to print the complete report in the terminal as well.

## Run from the browser workspace

Start the local replay server with a directory for saved comparisons:

```console
mkdir -p comparisons
python3 -m replay_viewer --traces comparisons --port 8765
```

Open `http://127.0.0.1:8765/comparison`, select `architecture_mapper` and `code_scout`, and submit the task and context from the CLI example. If port 8765 is occupied, pass an available port with `--port` and use that port in the URL. The workspace runs both configured adapters, shows their answers, tool events, elapsed time, and files side by side, then lets you add a winner note and per-agent annotations. Use Rerun to repeat the task with the selected personas, or export the current comparison as JSON or Markdown.

The browser server saves report files under `comparisons/` inside the trace directory. With the command above, JSON and Markdown reports are saved to `comparisons/comparisons/<id>.json` and `comparisons/comparisons/<id>.md`. Each persona's generated files are kept in `comparisons/comparisons/<id>/<persona>/`.

The comparison can also be launched through the local HTTP API by the workspace. Persona adapters and repository tools remain local to this checkout, so this walkthrough does not need credentials or network access.
