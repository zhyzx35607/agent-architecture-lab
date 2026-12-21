# Agent 交接路径示例

`architecture.json` 使用 `can_handoff_to` 声明显式的单向交接关系。查询“规划助手”到“复核助手”时，有两条等长最短路径：

- `规划助手 → 执行助手 → 复核助手`
- `规划助手 → 研究助手 → 复核助手`

CLI 会稳定地展示其中一条，并报告等长最短路径数量为 `2`；展示的一条不是唯一方案。角色职责文本不会生成额外边，也不会用于推断运行时行为。

从仓库根目录运行：

```bash
agent-architecture handoff-path \
  --config examples/handoff_path/architecture.json \
  --from 规划助手 \
  --to 复核助手
```

反向查询“复核助手”到“规划助手”会返回不可达，因为配置中没有反向声明。
