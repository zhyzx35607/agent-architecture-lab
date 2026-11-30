# 08 · Event-Driven Swarm Bus

An asyncio publish-subscribe bus and task lease queue implemented with the Python standard library.

## English

Run the deterministic offline demo with `python demo.py`, or export replay events using `python demo.py --trace trace.json`. Run tests with `python -m unittest discover -s tests -v`.

Subscriptions have bounded queues. Publishing fails immediately with backpressure by default or can wait with a timeout. Task leases are fenced by lease object identity, can be renewed, and are requeued after expiry. A bounded retry policy dead-letters repeatedly abandoned tasks. Events include actor identity, parent event identifiers, and merged vector clocks. Causal depth and repeated-topic gates stop looping message chains.

The bus is in-process and is intended as an architecture experiment. Applications should validate payload semantics and authorize actors at their own boundary.

## 中文

这是一个仅使用 Python 标准库实现的 asyncio 发布订阅总线和任务租约队列。

运行确定性离线示例：`python demo.py`，或使用 `python demo.py --trace trace.json` 导出回放事件。运行测试：`python -m unittest discover -s tests -v`。

订阅队列具有容量上限。默认发布会立即报告背压，也可带超时等待。任务租约通过租约对象身份进行隔离，可续期，过期后会重新排队。达到重试上限的遗弃任务会进入死信状态。事件包含执行者、父事件标识和合并后的向量时钟。因果深度与主题重复门控用于阻止循环消息链。

总线运行于单进程内，适合作为架构实验。应用应在自身边界校验载荷语义并授权执行者。
