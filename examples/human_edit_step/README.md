# 人工编辑通知示例

这个免密钥画布工作流先用固定模板生成系统维护通知，再等待人工核对和修改，最后把提交的正文写入 `通知文件/系统维护通知.txt`。示例没有配置模型字段，草稿由提示模板直接生成，不会调用外部服务。

## 在画布中运行

1. 从仓库根目录安装 Workflow Studio 依赖，并为示例指定一个临时项目目录：

   ```console
   python -m pip install -r workflow_studio/requirements.txt
   mkdir -p .workflow-human-edit-demo
   python -m workflow_studio serve --directory .workflow-human-edit-demo
   ```

2. 打开 `http://127.0.0.1:8766/canvas`，在“工作流 YAML”区域选择 `notification-workflow.yaml`，再点击“导入 YAML”。
3. 点击“保存当前工作流”，再点击“运行工作流”。流程到达“人工编辑通知”后会暂停；此时 `.workflow-human-edit-demo/通知文件/系统维护通知.txt` 尚不存在。
4. 打开运行详情中的待编辑内容，将 `2026年12月12日` 改为 `2027年1月15日`，点击“继续”。
5. 刷新运行详情，检查 `draft_notice` 只完成一次，`write_notice` 已完成；打开通知文件确认其中包含 `2027年1月15日`。

## 快速启动并打开运行详情

Studio 已在运行时，可以用脚本保存工作流并直接创建一次运行：

```console
python examples/human_edit_step/run.py --url http://127.0.0.1:8766 --open
```

脚本会把工作流保存为 `human-edit-notification` 并返回运行详情地址。继续编辑和写文件的步骤与画布操作相同。运行文件写入 Studio 的 `--directory` 项目目录，不写入仓库目录。

画布的人工作业会保留暂停前已完成的步骤结果。提交编辑值后，运行器从人工编辑节点恢复，直接执行下游步骤；运行详情同时提供原始草稿与提交内容，便于核对。

## 验证记录

2026-12-08 在显式移除 `OPENAI_API_KEY` 的环境中运行了完整 HTTP 和浏览器冒烟检查。浏览器模式使用临时 Python 环境中的 Playwright 和本机缓存的 Chromium：

```console
env -u OPENAI_API_KEY \
  PYTHONPATH=/tmp/human-edit-playwright-venv/lib/python3.12/site-packages \
  PLAYWRIGHT_BROWSERS_PATH=/root/.cache/ms-playwright \
  python3 -X utf8 scripts/smoke_human_edit_step.py --browser
```

HTTP 运行 `359dc36b1ed34ff1a83ba683a490ffce` 和浏览器运行 `21aa232aa10f4465bc2e131df7ee73b3` 均从 `pending_human_edit` 完成。浏览器保存并重新打开画布后，`edit_notice` 仍存在；暂停详情的输入框显示原稿。原稿日期为 `2026年12月12日`，提交后为 `2027年1月15日`。两次运行都确认 `draft_notice` 只启动并完成一次、继续前没有通知文件；`edit_notice` 的运行详情原样保留原始和提交正文，`write_notice` 将提交正文逐字写入临时项目目录的 `通知文件/系统维护通知.txt`：

```text
【系统维护通知】

尊敬的客户：

我们将于 2027年1月15日 进行系统维护，预计持续 30 分钟。维护期间，服务可能短暂不可用。

感谢您的理解与支持。
```

相关检查也通过：`python3 -m pytest -q agent_architecture_lab/workflow_canvas/tests/test_engine.py`（11 passed）、`git diff --check`，以及 `gitleaks detect --source . --no-git --redact`（`no leaks found`）。中文帮助从真实入口可访问：`./agent-lab --help`、`./agent-lab try-step --help`、`python3 -m workflow_studio --help` 和 `python3 examples/human_edit_step/run.py --help`。
