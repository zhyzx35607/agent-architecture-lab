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
