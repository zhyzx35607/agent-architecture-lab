# 06 · MCTS Tree Search Agent / 蒙特卡洛树搜索 Agent

A bounded Monte Carlo Tree Search prototype using pure Python UCB1 selection, virtual-loss reservations for concurrent deterministic rollouts, a process verifier, reward backpropagation, and explicit rejection records. The built-in example searches a fictional garden route with a blocked bridge. It uses no model or network.

这是一个有界蒙特卡洛树搜索原型，使用纯 Python UCB1 选择、虚拟损失并发预留、过程验证器、奖励回传和显式拒绝记录。内置示例搜索虚构的花园路线，并设置一座不可通行的桥。不调用模型或网络。

## Run / 运行

```sh
python3 demo.py
python3 demo.py --json /tmp/tree.json --svg /tmp/tree.svg --trace /tmp/tree-trace.json
python3 -m unittest discover -s tests -v
```

JSON export includes node statistics, parent identifiers, pruned candidates, and the selected best path. SVG escapes state labels. ASCII output is suitable for a terminal. Trace rows emit each parent before its children for tree rendering.

JSON 导出包含节点统计、父节点编号、剪枝候选和最优路径。SVG 会转义状态标签，ASCII 输出适用于终端。轨迹按父节点先于子节点的顺序输出，便于绘制搜索树。

## Search contract / 搜索接口

Implement `actions(state)`, `verify(source, action, target)`, and `reward(state)` as in `mock.py`. States and action labels are plain bounded strings. Rewards must be finite values in `[0, 1]`. Search limits cap depth, fan-out, batch size, and iteration count. The process verifier runs before a child enters the tree and during rollout.

参照 `mock.py` 实现 `actions(state)`、`verify(source, action, target)` 和 `reward(state)`。状态与动作标签为有界普通字符串，奖励必须为 `[0, 1]` 内的有限数值。搜索深度、分支数、批量大小和迭代次数均有上限。过程验证器在子节点加入搜索树前及模拟过程中运行。

## Files / 文件

- `mcts.py` implements selection, batch reservations, verification, backpropagation, and exporters.
- `mock.py` provides the deterministic route-planning fixture.
- `tests/` covers selection math, concurrency reservations, pruning, exports, determinism, and boundaries.
