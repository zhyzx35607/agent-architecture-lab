# Agent 架构图

箭头仅表示 can_handoff_to 显式声明的单向交接关系。

```mermaid
flowchart LR
    agent_0["规划助手<br/>角色：拆分任务，参考归档助手的说明。"]
    agent_1["执行助手<br/>角色：执行计划，结果说明可能提及规划助手。"]
    agent_2["复核助手<br/>角色：核对执行助手的产物并记录结论。"]
    agent_3["归档助手<br/>角色：保留规划助手的背景说明。"]
    agent_0 --> agent_1
    agent_1 --> agent_2
```
