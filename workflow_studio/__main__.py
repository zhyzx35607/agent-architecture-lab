"""启动 Workflow Studio 编辑器并运行本地工作流。"""

import argparse
import csv
import json
import sys
from pathlib import Path

from workflow_studio import (
    _batch_export,
    _row_inputs,
    execute_step,
    execute_workflow,
    load_workflow,
    make_server,
    workflow_inputs,
)


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix=None):
        return super()._format_usage(usage, actions, groups,
                                     prefix="用法：" if prefix is None else prefix)


def run_csv(workflow_path, csv_path, output_path, directory, mappings):
    workflow = load_workflow(workflow_path)
    with Path(csv_path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("CSV 必须包含互不重复的列标题")
        originals = list(reader)
    if not originals:
        raise ValueError("CSV 至少需要一行数据")

    mapping = {}
    for value in mappings:
        if "=" not in value:
            raise ValueError("--map 的格式应为 workflow_input=csv_column")
        name, column = value.split("=", 1)
        if name in mapping:
            raise ValueError(f"工作流输入重复映射：{name}")
        mapping[name] = column
    if not mappings:
        mapping = {name: name for name in workflow_inputs(workflow)
                   if all(name in row for row in originals)}
    rows = []
    for index, original in enumerate(originals):
        if None in original:
            raise ValueError(f"CSV 第 {index + 2} 行的值多于列标题")
        original = {key: "" if value is None else value for key, value in original.items()}
        row = {"index": index, "status": "running", "original": original, "outputs": {}, "error": ""}
        try:
            inputs = _row_inputs(workflow, original, mapping)
            row["outputs"] = execute_workflow(workflow, directory, input_values=inputs)
            row["status"] = "complete"
        except Exception as exc:
            row["status"] = "error"
            row["error"] = (str(exc).strip() or type(exc).__name__)[:240]
        rows.append(row)
    batch = {"rows": rows}
    Path(output_path).write_bytes(_batch_export(batch, workflow))
    complete = sum(row["status"] == "complete" for row in rows)
    failed = len(rows) - complete
    print(f"批量运行结束：成功 {complete} 行，失败 {failed} 行；结果已导出到 {output_path}")


def run_step(workflow_path, step_id, input_json, outputs_json, directory):
    workflow = load_workflow(workflow_path)
    try:
        inputs = json.loads(input_json)
    except json.JSONDecodeError as error:
        raise ValueError(f"--input-json 不是有效 JSON：{error.msg}") from None
    if not isinstance(inputs, dict):
        raise ValueError("--input-json 必须是 JSON 对象")
    try:
        outputs = json.loads(outputs_json)
    except json.JSONDecodeError as error:
        raise ValueError(f"--outputs-json 不是有效 JSON：{error.msg}") from None
    if not isinstance(outputs, dict):
        raise ValueError("--outputs-json 必须是 JSON 对象")
    result = execute_step(workflow, step_id, directory, inputs, outputs)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "complete" else 1


def main():
    parser = argparse.ArgumentParser(
        prog="workflow-studio",
        description="启动本地工作流编辑器，使用运行表单和连线画布执行工作流（支持条件分支、列表循环与人工编辑后续跑）"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser(
        "serve",
        help="启动工作流编辑器和画布（支持条件分支、列表循环与人工编辑）",
        description="启动本地工作流编辑器。运行到人工编辑节点时，可在运行详情修改内容并继续，下游节点会使用提交后的值。",
    )
    serve.add_argument("--directory", type=Path, default=Path.cwd(), metavar="项目目录",
                       help="工作流可读写文件的项目目录")
    serve.add_argument("--port", type=int, default=8766, metavar="端口",
                       help="本地服务端口（默认：8766）")
    batch = commands.add_parser("run-csv", help="按 CSV 每行运行已保存的工作流")
    batch.add_argument("--workflow", type=Path, required=True, metavar="工作流文件",
                       help="工作流 YAML 文件路径")
    batch.add_argument("--csv", type=Path, required=True, metavar="输入CSV",
                       help="输入 CSV 文件路径")
    batch.add_argument("--map", action="append", default=[], metavar="输入=列名",
                       help="将工作流输入对应到 CSV 列，可重复指定")
    batch.add_argument("--directory", type=Path, default=Path.cwd(),
                       metavar="项目目录", help="工作流步骤可读写文件的项目目录")
    batch.add_argument("--output", type=Path, default=Path("batch-results.csv"), metavar="结果文件",
                       help="CSV 结果文件路径（默认：batch-results.csv）")
    step = commands.add_parser("try-step", help="只执行工作流中的一个步骤")
    step.add_argument("--workflow", type=Path, required=True, metavar="工作流文件",
                      help="工作流 YAML 文件路径")
    step.add_argument("--step", required=True, metavar="步骤标识", help="要执行的步骤 ID")
    step.add_argument("--input-json", default="{}", metavar="输入JSON",
                      help="工作流输入对象，例如 '{\"ticket\":\"发票重复扣款\"}'")
    step.add_argument("--outputs-json", default="{}", metavar="前序输出JSON",
                      help="前序工作流步骤的输出对象")
    step.add_argument("--directory", type=Path, default=Path.cwd(),
                      metavar="项目目录", help="该步骤可读写文件的项目目录")
    for command_parser in (parser, serve, batch, step):
        command_parser.formatter_class = ChineseHelpFormatter
        command_parser._positionals.title = "命令"
        command_parser._optionals.title = "选项"
        for action in command_parser._actions:
            if action.option_strings == ["-h", "--help"]:
                action.help = "显示帮助信息并退出"
    args = parser.parse_args()
    try:
        if args.command == "run-csv":
            run_csv(args.workflow, args.csv, args.output, args.directory, args.map)
        elif args.command == "try-step":
            return run_step(args.workflow, args.step, args.input_json, args.outputs_json, args.directory)
        else:
            with make_server(args.directory, args.port) as server:
                host, port = server.server_address
                print(f"Workflow Studio 已启动：http://{host}:{port}/", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
    except (OSError, ValueError, TypeError) as error:
        parser.exit(1, f"workflow-studio：{error}\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
