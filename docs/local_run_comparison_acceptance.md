# 本地架构比较与轨迹回放验收记录

## 验收结论

第二轮真实比较和独立验收均已完成。两种架构从同一任务和摘要一致的输入副本运行，状态均为完成且产物正确。步骤按各自轨迹的原始顺序呈现，不按名称或数量强行配对；耗时只记录本次实测值，不据此判定胜负。

**事前审批状态：无法证实。** 当前仓库和收到的任务材料中未发现开工前“双单放行”记录，也没有可核验的单号、审批人、审批时间或原始工作日志。此项证据缺失在本记录中明确保留；本次事后实验、验收文档和提交都不能替代或证明事前审批。若需满足该审计要求，应补充原始审批系统记录，而不能追补或推定审批。

## 已落地提交与工作记录

- 功能提交为 `ad9c2e8fad94ddef5f45832ad52a6984ff55da60`，父提交为 `ea8a2ce8812acd13d422d6db7993f822644ab6f1`，提交时间为 `2026-12-16T04:15:52Z`。
- 第二轮实验记录时间为 `2026-12-16T04:37:22.960009Z`，晚于功能提交约 21 分 31 秒。轨迹、统计和独立 smoke 结果是对该提交的事后验收材料，不是原提交中的事前工作日志或放行凭证。
- `docs/evidence/local-run-comparison-round2/ad9c2e8-full.diff` 保存功能提交相对父提交的完整差异，供复核，不以摘要代替原始 diff。该功能提交的测试变更仅涉及两个新增测试：`tests/test_architecture_comparison.py` 增加 26 行、`tests/test_replay.py` 增加 60 行；逐项查看测试差异未发现删除或改写原有断言。
- 本文及 `docs/evidence/local-run-comparison-round2/` 是本轮补充的工作记录和验收证据，与已落地功能提交分开；其 Git 归档提交时间只能证明补充材料何时入库，不能反向证明事前审批。

## 第二轮真实比较

入口为 `python scripts/compare_architectures.py`。证据目录中的两份 `trace.json` 和 `stats.json` 均由该真实比较入口生成；`comparison.json` 汇总同一轮的数据。

| 项目 | 状态图 Agent | Agent 交接运行时 |
| --- | --- | --- |
| 任务 | `local-file-sort` | `local-file-sort` |
| 开始时间（UTC） | `2026-12-16T04:37:22.774332Z` | `2026-12-16T04:37:22.881774Z` |
| 输入摘要一致 | 是 | 是 |
| 事件数 | 3 | 5 |
| 执行步骤数 | 1 | 2 |
| 工具调用数 | 1 | 1 |
| 完成状态 / 产物正确性 | 已完成 / 正确 | 已完成 / 正确 |
| 实测耗时 | 102.976 ms | 73.941 ms |

两者均处理相同的三个文件，产物路径与 SHA-256 摘要一致；任务没有调用模型。耗时为各自实际记录的运行值，受该次本地运行环境影响，不作为稳定性能结论。

步骤视图保留各自的事件序列：状态图轨迹为 `start`、`node`、`completed`，最终事件包含最终输出和工具调用指标；交接运行时轨迹为两个 `register_agent`、`register_tool`、`tool_call`、`handoff`。后者有显式 `tool_call` 事件，前者没有；两者事件结构不同，因此仅分别按原序展示，不构造一对一步骤对应关系。最终输出及轨迹中实际存在的工具调用可查看，未将状态图的指标伪装为显式工具事件。

## 独立验收

独立验收入口为 `python scripts/smoke_local_run_comparison.py`。留存的 `independent-smoke.json` 记录该次独立运行及 HTTP/API 检查通过：比较页载入两份轨迹、提供两套独立步骤控制，查看请求前后结果文件未变化。它本身不执行浏览器端 JavaScript。随后使用实际 Chromium 无头浏览器打开回放比较页，载入本节第二轮保存的脱敏轨迹，逐项检查各自事件次序、两侧控件独立推进、交接轨迹中的显式工具调用、最终输出和界面耗时；结果记录在 `independent-browser-acceptance.json`。这是对留存轨迹的界面验收，并非重新运行架构实验。HTTP/API smoke 是另一轮运行，其耗时分别为 28.374 ms 和 61.146 ms；这两个数值不与上表的第二轮真实比较耗时混用。

## 脱敏与材料索引

- `docs/evidence/local-run-comparison-round2/comparison.json`：同轮比较汇总、同任务和输入摘要一致性。
- `docs/evidence/local-run-comparison-round2/01-stategraph-agent/trace.json` 与 `stats.json`：状态图 Agent 的原始顺序轨迹和指标。
- `docs/evidence/local-run-comparison-round2/02-agent-handoff-runtime/trace.json` 与 `stats.json`：交接运行时的原始顺序轨迹和指标。
- `docs/evidence/local-run-comparison-round2/independent-smoke.json`：独立入口的验收结果。
- `docs/evidence/local-run-comparison-round2/independent-browser-acceptance.json`：对保存轨迹执行的真实浏览器界面验收结果。
- `docs/evidence/local-run-comparison-round2/ad9c2e8-full.diff`：功能提交完整差异。

轨迹中的临时运行根目录已统一替换为 `<RUN_ROOT>`；相对文件名、输出、事件、摘要、状态和真实测量值保持不变。对补充证据、本文和两份 CLI 文件执行了 `gitleaks detect --no-git`，结果为 `no leaks found`；轨迹 JSON 的本机绝对路径扫描只命中预期的 `<RUN_ROOT>` 占位符。`python scripts/compare_architectures.py --help` 与 `python -m replay_viewer --help` 均已实跑，帮助标题、选项描述和示例说明为简体中文，未显示密钥或内部工作区路径。

## CI 与本地复现

CI 命令来源为 `.github/workflows/ci.yml`。本地逐条执行了该工作流中适用于 Linux runner 的全部 `run` 步骤，结果和逐步日志索引见 `docs/evidence/local-run-comparison-round2/ci-linux.json`；本机环境为 Python 3.12.3、Node v22.23.1。为适配本地 Chromium 安装布局，浏览器步骤通过 `CHROME_BIN` 显式指向已安装的 Chromium；为避免默认长临时目录造成浏览器 Unix socket 超长，本地设置 `TMPDIR=/tmp`。工作流命令中的 `${{ runner.temp }}` 在本地替换为 `/tmp/local-run-comparison-ci-runner`。这些是本地环境调整，没有更改工作流命令主体或测试断言。Linux 本地全绿不能代替 Windows runner 结果；本记录不声称 Windows 平台已通过。

架构比较冒烟检查可单独重跑：

```console
python3 scripts/smoke_local_run_comparison.py
```

Windows PowerShell：

```powershell
py -3.12 scripts/smoke_local_run_comparison.py
```
