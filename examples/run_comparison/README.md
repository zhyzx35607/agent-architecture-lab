# 已保存记录比较：脱敏样例

这里的六份 JSON 都是人工编写的脱敏记录，不包含密钥、真实项目内容或模型请求；工具的参数和结果只是已保存的数据。比较它们不会重新执行 Agent、调用工具或请求模型。

## 三组场景

| 场景 | 基线记录 | 当前记录 | `code_scout` 的预期结果 |
| --- | --- | --- | --- |
| 有差异 | `baseline.json` | `current.json` | 工具调用 4 → 3；顺序变化；回答不同；耗时 2.5 → 1.25 秒，差值 -1.25 秒 |
| 无差异 | `identical-before.json` | `identical-after.json` | 工具调用均为 2 次；两次 `read_file` 都保留；回答、调用顺序和耗时一致 |
| 耗时缺失 | `missing-elapsed-before.json` | `missing-elapsed-after.json` | 调用与回答一致；当前记录省略 `elapsed_seconds`，耗时差值应显示“不可比较” |

有差异场景的基线调用顺序是 `list_files → read_file → search_text → read_file`，当前调用顺序是 `search_text → read_file → list_files`。每份记录还有一个 `architecture_mapper`，其调用、回答与耗时在同组内保持不变。

“无差异”指参与比较的 Agent 回答、工具调用记录和耗时相同，并非两份 JSON 的字节相同；它们仍保留各自的记录 ID 与创建时间。

## 使用正式 CLI

先按仓库根目录 README 安装项目，然后从仓库根目录运行。下面通过 Python 创建临时输出目录，优先使用 `TMPDIR`，未设置时使用系统临时目录：

```bash
comparison_dir="$(python -c 'import tempfile; print(tempfile.mkdtemp(prefix="saved-run-comparison-"))')"
agent-architecture compare-runs \
  --before examples/run_comparison/baseline.json \
  --after examples/run_comparison/current.json \
  --markdown-output "$comparison_dir/report.md"
```

也可以通过记录 ID 与显式记录目录比较：

```bash
agent-architecture compare-runs \
  --before identical-before \
  --after identical-after \
  --runs-dir examples/run_comparison

agent-architecture compare-runs \
  --before missing-elapsed-before \
  --after missing-elapsed-after \
  --runs-dir examples/run_comparison
```

记录采用 `version: 1`，使用相同的 `task`，按 Agent 的 `name` 配对。`events` 中只有 `kind: "tool_call"` 计为工具调用，顺序由事件列表保留；重复调用不能去重。`trace.events` 是同一记录的镜像，不应与 `events` 重复累计。`elapsed_seconds` 是秒数，差值方向为当前减基线；字段缺失不能按零处理。

## 离线冒烟

```bash
python scripts/smoke_agent_run_comparison.py
```

冒烟脚本使用当前 Python 安装环境中的 `agent-architecture` 可执行文件（也支持 `PATH` 中的正式入口），从临时工作目录启动真实子进程，并检查三组结果、Markdown 导出及重复调用顺序。它逐字节及通过 SHA-256 校验比较前后的输入记录，还会阻止子进程的网络连接与额外进程启动，避免请求模型或外部服务。临时报告在检查结束后自动清理，不会写入仓库。
