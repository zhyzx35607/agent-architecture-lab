# Agent tool-graph capacity planner

The package validates dependency-constrained tool workloads and simulates their execution with a seeded discrete-event scheduler. Tools support constant, uniform, and exponential service times, with optional per-tool concurrency limits. Simulation reports makespan, deadline misses, worker peak, retries, per-tool queue and utilization metrics, task timing, and a realized critical path.

Run the seeded fork-join generator and compare worker and retry policies:

```sh
python -m agent_architecture --seed 17 --task-count 12 --tool-count 3 --workers 1 2 4 --retries 0 2 --retry-probability 0.1 --deadline 10
```

An input JSON file may define `tools` and `tasks` arrays. Tool objects use `name`, `distribution`, `parameters`, and optional `concurrency`. Task objects use `name`, `tool`, and optional `dependencies`.
