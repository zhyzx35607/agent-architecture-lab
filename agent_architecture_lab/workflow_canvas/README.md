# 工作流画布节点说明

Workflow Canvas 使用 YAML 表达有向节点图。每个节点都要有唯一 `id` 和 `type`；`edges` 中的 `from`、`to` 指向节点 ID，`input` 指定目标节点使用的字段名。画布会检查节点配置和连线，并保留节点位置供下次编辑。

## 条件分支节点

条件节点使用 `type: condition`，字段可直接引用根输入或上游节点输出，例如 `order.total` 或 `prepare_application.amount`。首版比较方式包括 `equals`、`greater_than`（数字）和 `contains`（文本）。`when: true` 表示比较成立，`when: default` 表示不成立或字段未提供时采用的默认路线。

```yaml
name: 订单金额分流
nodes:
  - id: amount_condition
    type: condition
    label: 判断订单金额
    field: order.total
    operator: greater_than
    value: 1000
  - id: detailed_order
    type: output
    template: '大额订单详细处理：{{order.total}} 元'
  - id: standard_order
    type: output
    template: 常规订单处理
edges:
  - from: amount_condition
    to: detailed_order
    input: route
    when: 'true'
  - from: amount_condition
    to: standard_order
    input: route
    when: default
```

运行时只执行所选路线。条件运行记录包含字段值、比较方式、配置值和路线选择；未选节点以“未执行（未选中分支）”显示。画布导出和导入仍使用同一 YAML 节点图格式。

订单分流完整配置见 [`examples/conditional_branches/order-routing.yaml`](../../examples/conditional_branches/order-routing.yaml)。启动真实 Workflow Studio 并验证匹配、默认路线及保存重开：

```console
python scripts/smoke_conditional_branches.py
```

## 顺序列表循环节点

列表循环节点使用 `type: list_iteration`，`items` 指向根输入或前序节点的列表字段，`item_variable` 是子流程内引用当前项的变量名。`subflow` 使用画布现有的节点与连线格式；子流程可引用当前项变量以及从 1 开始的 `iteration_index`。列表支持数组或多行文本，按输入顺序运行，不支持嵌套列表循环。

```yaml
- id: names_loop
  type: list_iteration
  label: 逐项生成登记回执
  items: names
  item_variable: name
  subflow:
    name: 姓名登记回执
    nodes:
      - id: receipt
        type: output
        template: '第 {{iteration_index}} 项：{{name}}，已收到登记信息。'
    edges: []
```

结果按原始序号汇总，运行详情逐项显示输入、状态和输出；空列表显示“无待处理项”。免密钥名单格式化示例和冒烟命令见 [`examples/list_iteration/README.md`](../../examples/list_iteration/README.md)。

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

## 其他节点

- `prompt` 渲染 `template`；填写 `model` 并配置 `OPENAI_API_KEY` 时可调用模型，否则离线返回渲染后的文本。
- `tool` 当前支持本地 `classify_ticket` 工具。
- `router` 根据输入对象的 `field` 与 `routes` 生成路由值。
- `reviewer` 根据 `criteria` 检查输入对象的字段是否齐全。
- `output` 渲染并返回 `template` 内容。

画布的图编辑、节点状态、运行详情和人工确认操作均使用简体中文界面。通过“导出 YAML”保存工作流，或用“导入 YAML”加载已有配置。
