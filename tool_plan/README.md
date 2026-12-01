# Typed tool-plan compiler

`tool_plan` statically checks a versioned JSON description of tool calls and compiles it into a deterministic sequence of parallel waves. It never invokes tools. The compiler rejects unresolved dependencies, cycles, ambiguous output references, incompatible input/output types, and capabilities absent from the caller's allowlist.

Run it from the repository root:

```console
python -m tool_plan tool_plan/examples/research.json --capability web.search
python -m unittest discover -s tool_plan/tests -v
```

The CLI prints normalized JSON on success and source-path diagnostics on failure. Repeat `--capability` for each granted capability. JSON input is bounded before parsing; schema version 1 requires a top-level `version` and `tools` array. Each tool has a unique `id`, optional `depends_on` tool IDs, typed `inputs`, typed `outputs`, and optional `requires` capabilities. Input sources use `tool_id.output_name`; an unqualified output name is accepted only when it has exactly one producer. The `from` type must match the declared input `type`.

Example:

```json
{
  "version": 1,
  "tools": [
    {"id": "read", "outputs": {"body": "text"}},
    {"id": "summarize", "depends_on": ["read"],
     "inputs": {"body": {"type": "string", "from": "read.body"}},
     "outputs": {"summary": "string"}}
  ]
}
```

The compiled schedule sorts each ready wave by tool ID, making output stable across input declaration order. Compilation is a planning boundary only: the result describes ordering and contracts and contains no runtime adapter or external-tool behavior.
