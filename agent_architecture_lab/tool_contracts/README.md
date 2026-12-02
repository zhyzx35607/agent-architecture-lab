# Static tool-contract compatibility analyzer

Run `python -m agent_architecture_lab.tool_contracts.analyzer_cli bundle.json` from the repository root. The command emits canonical compact JSON with `verdict` and sorted diagnostics. Exit codes are 0 for compatible, 1 for incompatible or unsupported contracts, and 2 for invalid bundle input. The package's `cli` module remains the versioned-snapshot comparator.

A bundle contains a `tools` array. Each tool has a unique descriptive `name` and `contracts` for `planner`, `provider`, and `executor`. Each role declares `arguments` and `result` schemas. Argument values flow planner to provider to executor. Results flow executor to provider to planner. This schema subset supports `type` with a name or type union, `properties`, `required`, `items`, `enum`, and boolean `additionalProperties`. Types are object, array, string, integer, number, boolean, and null. References, composition, numeric/string constraints, and schema-valued `additionalProperties` are rejected as unsupported.

For every connection, the producer schema's accepted values must fit within the consumer schema. Missing required guarantees, type/nullability widening, extra object properties rejected by the consumer, and enum values outside the consumer's enum are unsafe. A smaller type or enum domain is safe narrowing. Result direction is reversed from argument direction. Paths use JSONPath-like forms such as `$.arguments.properties.query` and `$.result.enum`.

```json
{
  "tools": [{
    "name": "search",
    "contracts": {
      "planner": {"arguments": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}, "result": {"type": "object", "properties": {"hits": {"type": "array", "items": {"type": "string"}}}, "required": ["hits"]}},
      "provider": {"arguments": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}, "result": {"type": "object", "properties": {"hits": {"type": "array", "items": {"type": "string"}}}, "required": ["hits"]}},
      "executor": {"arguments": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}, "result": {"type": "object", "properties": {"hits": {"type": "array", "items": {"type": "string"}}}, "required": ["hits"]}}
    }
  }]
}
```
