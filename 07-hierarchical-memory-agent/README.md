# 07 · Hierarchical Memory Agent

A standard-library-only memory prototype with a bounded working window, SQLite FTS5 episodic log, time-aware semantic facts, and verified procedural strategies.

## English

Run the offline example with `python demo.py`. Run tests from this directory with `python -m unittest discover -s tests -v`. Use `python demo.py --trace trace.json` to write replay events. The SQLite build must include FTS5, which is available in standard CPython distributions.

Each scope handle isolates episodic, semantic, and procedural data. The caller is responsible for authorizing scope names before handing out handles. Episode retrieval filters future entries and discounts older entries by half-life. Facts are versioned by effective timestamp and can expire. Skills enter the cache only after an explicitly verified success and use an allowlist of actions.

## 中文

本原型仅使用 Python 标准库，包含有界工作记忆窗口、SQLite FTS5 情景记忆、支持生效与过期时间的语义事实，以及经过验证的程序性策略。

运行离线示例：`python demo.py`。在此目录运行测试：`python -m unittest discover -s tests -v`。使用 `python demo.py --trace trace.json` 导出回放事件。SQLite 编译版本需要启用 FTS5，标准 CPython 发行版通常已包含该功能。

每个作用域句柄会隔离情景、语义和程序性数据。调用方应在分发句柄前完成作用域授权。检索会过滤未来记录并按半衰期降低旧记录权重。事实依据生效时间版本化并可设置过期时间。策略只有在明确验证成功后才会写入缓存，且动作必须通过允许列表。
