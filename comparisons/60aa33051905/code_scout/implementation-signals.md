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
