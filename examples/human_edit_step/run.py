"""保存并启动免密钥的人工编辑通知画布工作流。"""

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import webbrowser

import yaml


WORKFLOW_FILE = Path(__file__).with_name("notification-workflow.yaml")


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix=None):
        return super()._format_usage(usage, actions, groups,
                                     prefix="用法：" if prefix is None else prefix)


def _request(base_url, path, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(base_url + path, data=body,
                      headers={"Content-Type": "application/json"} if body else {})
    try:
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"请求失败（HTTP {error.code}）：{detail}") from None
    except URLError as error:
        raise RuntimeError(f"无法连接 Workflow Studio：{error.reason}") from None


def main():
    parser = argparse.ArgumentParser(description="保存并启动人工编辑通知示例",
                                     formatter_class=ChineseHelpFormatter)
    parser._optionals.title = "选项"
    parser.add_argument("--url", default="http://127.0.0.1:8766", metavar="服务地址",
                        help="Workflow Studio 地址（默认：http://127.0.0.1:8766）")
    parser.add_argument("--name", default="human-edit-notification", metavar="工作流名称",
                        help="保存的工作流名称（默认：human-edit-notification）")
    parser.add_argument("--open", action="store_true", help="在默认浏览器打开运行详情")
    for action in parser._actions:
        if action.option_strings == ["-h", "--help"]:
            action.help = "显示帮助信息并退出"
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    workflow = yaml.safe_load(WORKFLOW_FILE.read_text(encoding="utf-8"))
    _request(base_url, "/api/canvas/workflows", {"name": args.name, "workflow": workflow})
    run = _request(base_url, "/api/canvas/runs", {"workflow": workflow, "inputs": {}})
    detail = base_url + run.get("detail_url", f"/runs/{run['id']}")
    print(f"工作流“{args.name}”已保存并启动。")
    print(f"运行详情：{detail}")
    print("在待编辑字段中把维护日期改为 2027年1月15日，然后点击“继续”。")
    if args.open:
        webbrowser.open(detail)


if __name__ == "__main__":
    main()
