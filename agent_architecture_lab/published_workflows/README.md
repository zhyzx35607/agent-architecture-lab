# Published workflows

Workflow Studio can expose a saved workflow as a local JSON API. Define `parameters` on the workflow, then use `{{input.name}}` in a step field. The example at [examples/echo.yaml](examples/echo.yaml) accepts a message and writes it to `published-message.md`.

Start the server against the project directory where the workflow should run:

```console
python -m workflow_studio serve --directory /path/to/project --port 8766
```

Publish an existing workflow definition from another terminal:

```console
agent-lab publish workflow --file agent_architecture_lab/published_workflows/examples/echo.yaml \
  --name echo --url http://127.0.0.1:8766
```

The published endpoint accepts JSON inputs. Its schema and OpenAPI document are available from the same local server:

```console
curl -X POST http://127.0.0.1:8766/api/published-workflows/echo/runs \
  -H 'Content-Type: application/json' \
  -d '{"inputs":{"message":"Build 42 is ready for review."}}'
curl http://127.0.0.1:8766/api/published-workflows/echo/openapi.json
```

The run response includes a `result_url` to poll until `status` is `finished`; the workspace lists recent runs for each endpoint. Run the deterministic end-to-end check with:

```console
python scripts/smoke_published_workflow.py
```

The smoke starts a temporary real server, publishes the example with `agent-lab`, invokes it with `curl`, and verifies its result, saved output, OpenAPI document, and workspace run history.
