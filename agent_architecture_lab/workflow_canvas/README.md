# 工作流画布节点说明

Workflow Canvas 使用 YAML 表达有向节点图。每个节点都要有唯一 `id` 和 `type`；`edges` 中的 `from`、`to` 指向节点 ID，`input` 指定目标节点使用的字段名。画布会检查节点配置和连线，并保留节点位置供下次编辑。

## 人工确认节点

人工确认节点使用 `type: approval`。`instructions` 是运行时展示给审核者的说明，`editable_fields` 列出审核者可以修改的字段。字段值来自汇总输入：将上游节点连到人工确认节点，并把连线的 `input` 设为对应字段名。

```yaml
- id: review
  type: approval
  label: 审核草稿
  instructions: 请检查草稿内容，修改后批准，或拒绝执行后续步骤。
  editable_fields:
    - content
```

运行到该节点时，流程会保存待审核字段并暂停。审核者可以批准原内容、提交修改后的字段再批准，或拒绝。拒绝会结束本次运行，不会执行后续节点。待审核运行保存在当前 Workflow Studio 项目目录下；浏览器刷新或服务重启后，可从运行详情中重新打开并处理。

如果后续模板需要读取批准后的字段，可使用 `{{节点ID.字段名}}`，例如 `{{review.content}}`。同一节点可声明多个可编辑字段。

## 文件写入节点

`type: file_write` 会将 `template` 渲染后的文本写入 `path`。路径相对于当前 Workflow Studio 项目目录，不能离开该目录。节点输出是写入的文本，可连到后续人工确认节点，也可供其他模板引用。

```yaml
- id: save_draft
  type: file_write
  path: draft.md
  template: '{{create_draft}}'
```

完整示例 `human_approval_example.yaml` 会先生成并写出草稿，再等待审核，最后只在批准后写出最终文件。它不调用模型服务，也不需要外部密钥。

## 条件分支节点

条件节点使用 `type: condition`，从上游输入对象中读取 `field` 指定的字段。字段支持点路径，例如 `application.amount`。`operator` 可设为 `equals`、`contains`、`greater_than`、`less_than`、`greater_than_or_equal` 或 `less_than_or_equal`，`value` 是与实际字段比较的标量值。条件节点必须有两个出口，连线分别用字符串 `when: "true"` 和 `when: "false"` 标识；一次运行只会继续执行匹配的出口。

```yaml
- id: amount_gate
  type: condition
  label: 判断申请金额
  field: application.amount
  operator: greater_than_or_equal
  value: 10000
```

```yaml
edges:
  - from: amount_gate
    to: review_application
    input: gate
    when: "true"
  - from: amount_gate
    to: standard_receipt
    input: gate
    when: "false"
```

比较值、期望值、判断结果和选中的分支会保存在运行记录中，并在运行详情展示。画布同时标出本次经过的连线。金额分流的完整离线工作流见 `conditional_branches_example.yaml`，它使用本地 `prepare_application` 工具准备申请资料，高额申请进入人工确认后生成回执，普通申请直接生成回执，不需要模型密钥。条件节点只提供上述字段比较，不包含循环或通用表达式语言。

## 其他节点

- `prompt` 渲染 `template`；填写 `model` 并配置 `OPENAI_API_KEY` 时可调用模型，否则离线返回渲染后的文本。
- `tool` 当前支持本地 `classify_ticket` 工具。
- `router` 根据输入对象的 `field` 与 `routes` 生成路由值。
- `reviewer` 根据 `criteria` 检查输入对象的字段是否齐全。
- `output` 渲染并返回 `template` 内容。

画布的图编辑、节点状态、运行详情和人工确认操作均使用简体中文界面。通过“导出 YAML”保存工作流，或用“导入 YAML”加载已有配置。
