# Agent Architecture Lab

[![CI](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Dependencies-Stdlib%20Only-10B981)

Eight standalone Python 3.12 experiments in stateful graphs, handoffs, browser research, safe coding, debate, Monte Carlo tree search, hierarchical memory and event-driven swarms. Each project uses the standard library, deterministic offline collaborators and local tests. The optional OpenAI-compatible client is opt-in and requires no additional packages.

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

Open the loopback URL printed by the server. A trace can also be loaded through the file picker. The viewer includes event navigation, search-tree layout, agent lanes and sandbox patch diffs.

## Optional OpenAI-compatible API

`shared_sdk.openai_stdlib.OpenAIClient` uses `urllib` and supports non-streaming Chat Completions, Responses and function calling. It obtains credentials from the `OPENAI_API_KEY` environment variable when no key is passed to the constructor. Calls require network access and may incur provider charges. Offline demos and tests never call the client. Streaming is currently unsupported. Token counts are provider-reported when available, with `estimate_tokens` providing a rough offline estimate.

## References and limits

[Source research](sources/AGENT_PROJECTS.md) lists 27 GitHub repository metadata snapshots and license identifiers. Upstream projects are architecture references. This repository does not claim compatibility with them or reproduce their implementations. These examples are educational prototypes, not claims about model quality or production isolation.

## License

MIT, see [LICENSE](LICENSE).
