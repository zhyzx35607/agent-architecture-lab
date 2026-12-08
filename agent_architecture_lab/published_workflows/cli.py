"""本地工作流发布与单步试运行命令。"""

import argparse
import json
import shlex
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix=None):
        return super()._format_usage(usage, actions, groups,
                                     prefix="用法：" if prefix is None else prefix)


class ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", ChineseHelpFormatter)
        super().__init__(*args, **kwargs)
        self._positionals.title = "位置参数"
        self._optionals.title = "选项"
        for action in self._actions:
            if action.option_strings == ["-h", "--help"]:
                action.help = "显示帮助信息并退出"


def _request(base_url, method, path, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        base_url.rstrip("/") + path,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method=method,
    )
    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8")).get("error", error.reason)
        except (ValueError, AttributeError):
            detail = error.reason
        raise ValueError(f"Workflow Studio 返回 HTTP {error.code}：{detail}") from None
    except URLError as error:
        raise ValueError(f"无法连接 Workflow Studio（{base_url}）：{error.reason}") from None


def _source_workflow(source, base_url):
    """Load a workflow file or resolve a saved Workflow Studio name."""
    if source.is_file():
        from workflow_studio import load_workflow

        workflow = load_workflow(source)
        try:
            saved = _request(base_url, "GET", "/api/workflows/" + quote(source.stem, safe=""))
        except ValueError:
            saved = None
        source_name = source.stem if saved == workflow else None
        label = source.stem
    else:
        source_name = str(source)
        workflow = _request(base_url, "GET", "/api/workflows/" + quote(source_name, safe=""))
        label = source_name
    return workflow, source_name, label


def _example_inputs(schema):
    examples = {}
    for name, definition in schema.get("properties", {}).items():
        if "default" in definition:
            examples[name] = definition["default"]
        else:
            examples[name] = {"string": "example", "number": 1, "integer": 1,
                              "boolean": False}[definition.get("type", "string")]
    return examples


def _publish(args):
    source = args.file or args.source
    if source is None:
        raise ValueError("请提供已保存的工作流名称或 --file 文件路径")
    workflow, source_name, label = _source_workflow(Path(source), args.url)
    record = _request(args.url, "POST", "/api/published-workflows", {
        "name": args.name,
        "workflow": workflow,
        "workflowName": source_name,
    })
    endpoint = record.get("endpoint", f"/api/published-workflows/{quote(args.name, safe='')}/runs")
    print(f"已将工作流“{label}”发布为 {args.name}")
    body = json.dumps({"inputs": _example_inputs(record.get("schema", {}))}, ensure_ascii=False)
    print(f"调用命令：curl -X POST {shlex.quote(args.url.rstrip('/') + endpoint)} "
          f"-H 'Content-Type: application/json' -d {shlex.quote(body)}")
    print(f"OpenAPI 文档：{args.url.rstrip('/')}/api/published-workflows/{quote(args.name, safe='')}/openapi.json")


def _try_step(args):
    from workflow_studio import execute_step, load_workflow

    workflow = load_workflow(args.workflow)
    for label, raw in (("--input-json", args.input_json), ("--outputs-json", args.outputs_json)):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError(f"{label} 不是有效 JSON：{error.msg}") from None
        if not isinstance(value, dict):
            raise ValueError(f"{label} 必须是 JSON 对象")
        if label == "--input-json":
            inputs = value
        else:
            outputs = value
    result = execute_step(workflow, args.step, args.directory, inputs, outputs)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "complete" else 1


def main(argv=None):
    parser = ChineseArgumentParser(prog="agent-lab", description="管理本地工作流，可发布工作流或试运行单个步骤")
    commands = parser.add_subparsers(dest="command", required=True)
    publish = commands.add_parser("publish", help="将工作流发布为本地 HTTP 接口")
    publish_commands = publish.add_subparsers(dest="publish_command", required=True)
    workflow = publish_commands.add_parser("workflow", help="发布已有工作流定义")
    workflow.add_argument("source", nargs="?", help="已保存的工作流名称或 YAML 文件路径")
    workflow.add_argument("--file", type=Path, help="工作流 YAML 文件")
    workflow.add_argument("--name", required=True, help="发布后的接口名称")
    workflow.add_argument("--url", default="http://127.0.0.1:8766", help="Workflow Studio 服务地址")
    step = commands.add_parser("try-step", help="通过 Workflow Studio 执行工作流中的一个步骤")
    step.add_argument("--workflow", type=Path, required=True, help="工作流 YAML 文件路径")
    step.add_argument("--step", required=True, help="要执行的步骤 ID")
    step.add_argument("--input-json", default="{}", help="包含 {{input.name}} 输入值的 JSON 对象")
    step.add_argument("--outputs-json", default="{}", help="包含前序步骤输出的 JSON 对象")
    step.add_argument("--directory", type=Path, default=Path.cwd(),
                      help="该步骤可读写文件的项目目录")
    args = parser.parse_args(argv)
    try:
        if args.command == "publish" and args.publish_command == "workflow":
            if args.file and args.source:
                raise ValueError("已保存的工作流名称和 --file 只能提供其中一项")
            _publish(args)
            return 0
        if args.command == "try-step":
            return _try_step(args)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"agent-lab：{error}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
