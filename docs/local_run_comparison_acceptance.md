# 本地架构比较复现与验收记录

## 复现方法

在仓库根目录使用 Python 3.12、Python Playwright 和已安装的 Chromium 运行完整比较与浏览器检查：

```console
python scripts/smoke_local_run_comparison.py
```

Windows PowerShell：

```powershell
py -3.12 scripts/smoke_local_run_comparison.py
```

脚本会生成临时输入，运行真实比较入口，核对两种架构的结果与轨迹，然后在 Chromium 中检查 `/replay/compare`。临时运行目录在检查结束后清理。默认将脱敏摘要写入 `docs/evidence/local-run-comparison/`，也可用 `--evidence-dir PATH` 指定目录。保留的 `smoke.json` 汇总运行指标和模型调用次数，完整提示词及响应可通过直接运行比较器并指定 `--output-dir` 查看：

```console
python scripts/compare_architectures.py --output-dir results/architecture-comparison/acceptance-run
```

比较结果中的每个 `stats.json` 和对应 `trace.json` 最终事件都记录模型调用方法、提示词和输出。本比较使用默认本地模拟模型，不需要密钥或网络，也不会产生服务费用。

## 本轮比较结果

2026 年 12 月 16 日的冒烟检查对同一组四个合成输入文件运行了两种架构。两侧均完成任务、产物正确，各生成四个输出文件，并各调用一次本地模拟模型。

| 架构 | 轨迹事件 | 模型调用 | 完成状态 | 产物正确性 | 输出文件 | 实测耗时 |
| --- | ---: | ---: | --- | --- | ---: | ---: |
| 状态图 Agent | 3 | 1 | 已完成 | 正确 | 4 | 27.684 ms |
| Agent 交接运行时 | 5 | 1 | 已完成 | 正确 | 4 | 7.262 ms |

本轮调用使用各架构默认方法。状态图 Agent 使用 `generate`，输出为 `offline-stub: model calls are disabled`。Agent 交接运行时使用 `respond`，输出以 `offline: ` 开头并附上共同提示词。冒烟检查核对了两侧提示词一致、提示词与响应记录在统计文件和轨迹最终事件中一致。脱敏 smoke 摘要保留调用次数，不包含完整提示词和响应。

提示词按扩展名将本地文件归入 `markdown`、`table`、`text` 或 `other`，并检查整理结果。四个输入的相对路径为 `batch/records.csv`、`batch/summary.md`、`notes/readme.txt` 和 `opaque/sample.bin`。耗时仅描述本轮本地运行。

## Chromium 浏览器检查

本轮浏览器记录来自新生成的比较结果，并检查了 `/replay/compare` 页面。两侧分别载入 3 条和 5 条事件，均显示 7 项记录指标和最终输出。逐步控制与播放、暂停交互均通过；浏览器 console error、page error 和 HTTP 5xx 计数均为 0。查看器请求和浏览器交互期间结果文件保持不变，交互前后的结果目录 SHA-256 相同。

本轮记录保存在 [smoke.json](evidence/local-run-comparison/smoke.json) 和 [browser-acceptance.json](evidence/local-run-comparison/browser-acceptance.json)。

## 事前审批状态

当前材料未提供可核验的开工前“双单放行”记录，因此无法确认事前审批状态。
