# Agent handoff contract

The `agent_architecture` package provides immutable typed envelope models, JSON Schema 1.0/1.1, semantic validation, and a JSON CLI. It uses only the Python standard library.

From the repository root, validate an envelope with `python -m agent_architecture validate path/to/envelope.json`. Compare schema versions with `python -m agent_architecture compare schema-v1.0.json schema-v1.1.json` from this directory. CLI output is one stable JSON object with sorted diagnostic fields and source paths. Validation failures return exit status 2.

An envelope records current and previous task state, typed evidence references, assumptions, risks, parent linkage, and declared/consumed budgets. Allowed transitions are ready to in_progress, blocked, or failed; in_progress to blocked, completed, or failed; and blocked to in_progress or failed.
