# Agent 架构实验室

[![持续集成](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/zhyzx35607/agent-architecture-lab/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![核心实验无需依赖](https://img.shields.io/badge/核心实验-无需第三方依赖-10B981)

这是一个用于学习和验证 Agent 控制流的 Python 3.12 实验仓库，包含八个可独立运行的架构原型、离线轨迹回放器、本地工作流编辑器 Workflow Studio，以及从架构配置导出角色职责清单的 CLI。可以通过内置样例观察状态迁移、角色交接、工具执行、搜索与协作过程，再查看源码、测试和事件轨迹。

八个原型的演示使用本地数据或模拟数据，只依赖 Python 标准库，可在没有模型密钥的环境中离线运行。Workflow Studio 另需安装 YAML 依赖。配置 OpenAI 兼容服务后可执行模型步骤，模型调用需要网络并可能产生服务费用。

本文中的离线示例和本地冒烟检查不会连接真实的 OpenAI 兼容服务，因此不能验证外部模型服务的连通性、响应或实际费用。需要网络的模型调用和外部服务行为，应在相应服务环境中单独验证。

## 功能一览

| 项目 | 架构主题 | 主要能力 |
| --- | --- | --- |
| [01 状态图 Agent](01-stategraph-agent/) | 条件状态迁移与可恢复检查点 | 图校验与步骤上限 |
| [02 Agent 交接运行时](02-agent-handoff-runtime/) | 角色交接与工具执行 | 显式允许列表、批准与调用预算 |
| [03 浏览器研究 Agent](03-browser-research-agent/) | 多页面证据收集 | HTTPS 主机白名单与页面预算 |
| [04 安全编码 Agent](04-safe-coding-agent/) | 审核仓库内补丁 | 路径限制与一次性摘要批准 |
| [05 多 Agent 辩论](05-multi-agent-debate/) | 提案、质询、审查与裁决 | 轮数限制、来源记录与置信度校验 |
| [06 MCTS 搜索](06-mcts-tree-search-agent/) | UCB1 选择、批量预留与奖励验证 | 搜索预算与无效分支剪枝 |
| [07 分层记忆](07-hierarchical-memory-agent/) | 工作、情景、语义与程序记忆 | 租户隔离检索与事实校验 |
| [08 事件驱动协作总线](08-event-driven-swarm-bus/) | 异步订阅、租约与因果追踪 | 背压、租约过期与循环限制 |
| [Workflow Studio](workflow_studio/) | 本地可视化编辑与运行 | 项目文件工作流、连线画布、历史输入完整重跑与结果对比、失败步骤重试、运行记录星标与备注、人工编辑与确认、模型用量与费用估算、架构决策记录与 Markdown 评审清单 |
| [Agent 角色交接图](#导出-agent-角色交接图) | 从显式 JSON 配置导出 Mermaid Markdown | 显示角色、单向交接与孤立节点，不从角色描述猜测关系 |
| [Agent 职责清单](#导出-agent-职责清单) | 从架构 JSON 配置导出中文 Markdown 表格 | 按配置顺序列出角色与职责，空职责显示“未提供职责” |
| [离线交互式 Agent 架构图](#导出离线交互式-agent-架构图) | 导出可本地打开的独立 HTML | 展示分支、循环和孤立角色，不依赖网络 |
| [Python 模块依赖环分析](#检查模块依赖环路) | 通过正式 CLI 按循环组分析模块依赖环 | 显示组成员、代表闭环路径及导入源文件行号，并导出 Markdown 报告 |
| [Python 模块依赖路径查询](#查询模块依赖路径) | 通过正式 CLI 查询两个本地模块间的依赖路径 | 区分直接与间接依赖，报告稳定选择的最短路径及等长最短路径数量 |
| [Python 架构变更影响分析](#分析架构变更影响) | 通过正式 CLI 比较基线与当前工作区的模块依赖变化 | 显示直接变更模块、受影响下游模块及依赖路径；无代码变更时成功退出 |
| [Agent 运行记录比较](#比较两次-agent-工具调用记录) | 通过正式 CLI 回放比较两份已有运行记录 | 保留重复工具调用，区分可比较耗时与缺失数据，不重新执行 Agent |

每个实验都可以单独运行。在实验目录执行 `python demo.py` 可运行离线示例；添加 `--trace path.json` 可保存事件轨迹。浏览器研究原型中的 URL 对应 `MockBrowser` 内存页面，演示使用本地模拟数据。

## 安装与离线快速体验

### 冷安装：Ubuntu 24.04 LTS 与 Windows 10/11

核心原型只需要 Git 和 Python 3.12，不需要先安装模型服务或第三方 Python 包。下面从新机器开始；Ubuntu 命令按 24.04 LTS 编写，Windows 命令在 PowerShell 中执行。获取仓库需要能访问 GitHub。

Ubuntu 安装 Git、Python 3.12 和创建虚拟环境所需的组件：

```bash
sudo apt update
sudo apt install -y git python3.12 python3.12-venv
git --version
python3.12 --version
```

Windows 可用 Windows Package Manager 安装 Git 和 Python 3.12：

```powershell
winget install --id Git.Git -e
winget install --id Python.Python.3.12 -e
```

安装完成后关闭并重新打开 PowerShell，让 PATH 更新，再检查版本：

```powershell
git --version
py -3.12 --version
```

克隆仓库并进入根目录。以下命令可在 Ubuntu 终端和 PowerShell 中使用：

```console
git clone https://github.com/zhyzx35607/agent-architecture-lab.git
cd agent-architecture-lab
```

### 导出 Agent 角色交接图

在仓库根目录执行以下命令：先在系统临时目录创建全新虚拟环境，再通过 `pip install .` 安装正式命令行入口。导出功能只使用 Python 标准库，没有运行时第三方依赖，不需要模型密钥、网络请求或启动服务；首次安装时，pip 可能需要访问包源以准备构建工具。

Ubuntu：

```bash
ARCHITECTURE_TMP="$(mktemp -d "${TMPDIR:-/tmp}/agent-architecture-export.XXXXXX")"
python3.12 -m venv "$ARCHITECTURE_TMP/venv"
"$ARCHITECTURE_TMP/venv/bin/python" -m pip install .
"$ARCHITECTURE_TMP/venv/bin/agent-architecture" export-architecture \
  --config examples/architecture_diagram/architecture.json \
  --output "$ARCHITECTURE_TMP/architecture.md"
printf 'Markdown 文件：%s\n' "$ARCHITECTURE_TMP/architecture.md"
cat "$ARCHITECTURE_TMP/architecture.md"
```

Windows PowerShell：

```powershell
$architectureTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("agent-architecture-export-" + [guid]::NewGuid().ToString("N"))
py -3.12 -m venv "$architectureTmp\venv"
& "$architectureTmp\venv\Scripts\python.exe" -m pip install .
& "$architectureTmp\venv\Scripts\agent-architecture.exe" export-architecture --config .\examples\architecture_diagram\architecture.json --output "$architectureTmp\architecture.md"
Write-Output "Markdown 文件：$architectureTmp\architecture.md"
Get-Content -Raw -Encoding utf8 "$architectureTmp\architecture.md"
```

命令退出码为 `0` 时，输出是一份带有 `mermaid` 代码围栏的完整 Markdown。用编辑器打开终端显示的 `architecture.md`，或将文件的完整内容（包括代码围栏）复制到支持 Mermaid 的 Markdown 预览中，即可查看有向图；仅支持普通 Markdown 的预览会显示源码而不是图形。也可先查看仓库中已生成的[示例图](examples/architecture_diagram/architecture.md)。上述命令不需要激活虚拟环境，也不修改系统 Python。

[示例配置](examples/architecture_diagram/architecture.json)包含四个角色，只有“规划助手 → 执行助手”和“执行助手 → 复核助手”两条边，“归档助手”为孤立节点。每个 Agent 使用 `name` 表示名称、`role` 表示角色说明，`can_handoff_to` 列出允许交接的目标名称；箭头从当前 Agent 指向列表中的目标，空列表表示不发起交接。角色说明中故意提到了其他角色，但这些文字不会生成额外边。配置仅含演示数据，请勿写入密钥或其他敏感信息。

真实离线原型 `02-agent-handoff-runtime/demo.py` 与导出功能共用[运行时配置](02-agent-handoff-runtime/architecture.json)。Ubuntu 可继续使用刚才安装的命令导出该原型：

```bash
"$ARCHITECTURE_TMP/venv/bin/agent-architecture" export-architecture \
  --config 02-agent-handoff-runtime/architecture.json \
  --output "$ARCHITECTURE_TMP/handoff-architecture.md"
```

导出仅取 `name`、`role` 和 `can_handoff_to`，不会将其他凭据、消息或环境字段写入生成文档。

这里的 `export-architecture` 绘制显式 Agent 角色与交接关系，与[扫描 Python 模块导入关系](#导出-python-模块关系图为-mermaid)的 `export-mermaid` / `mermaid` 命令不同。

### 导出 Agent 职责清单

`export-role-roster` 从架构 JSON 的 `agents` 数组读取 `name`、`role` 和 `can_handoff_to`，沿用架构配置校验后生成中文 Markdown 表格。表格只包含“角色名称”和“职责”两列，按配置顺序列出全部 Agent。缺失或仅含空白的 `role` 显示为“未提供职责”，Markdown 特殊字符会安全转义，配置中的凭据、消息和其他字段不会写入清单。

安装完成后可以直接导出仓库中的[职责清单样例配置](examples/role_roster/architecture.json)。Ubuntu 复用上一节创建的虚拟环境：

```bash
"$ARCHITECTURE_TMP/venv/bin/agent-architecture" export-role-roster \
  --config examples/role_roster/architecture.json \
  --output "$ARCHITECTURE_TMP/role-roster.md"
cat "$ARCHITECTURE_TMP/role-roster.md"
```

Windows PowerShell：

```powershell
& "$architectureTmp\venv\Scripts\agent-architecture.exe" export-role-roster --config .\examples\role_roster\architecture.json --output "$architectureTmp\role-roster.md"
Get-Content -Raw -Encoding utf8 "$architectureTmp\role-roster.md"
```

不指定 `--output` 时，Markdown 表格写入标准输出，状态信息写入标准错误。指定输出文件时，父目录会自动创建，成功后终端会显示导出路径。命令成功退出码为 `0`，配置或读写失败退出码为 `2`，输出文件不能覆盖输入配置。

### 导出离线交互式 Agent 架构图

[脱敏 JSON 样例](examples/offline_architecture/architecture.json)包含简体中文角色，展示调度助手向两个角色分支、执行与复核之间的循环，以及不连接其他角色的归档助手。归档助手故意省略 `role`，页面会明确提示未提供职责说明，不根据名称或交接关系补写职责。图中的连线只来自 `can_handoff_to` 显式声明；角色说明文字不会生成交接关系。当前配置没有边级交接说明字段，因此页面也不虚构交接说明。样例仅含演示数据，请勿写入密钥或其他敏感信息。

在仓库根目录，先按[导出 Agent 角色交接图](#导出-agent-角色交接图)中的对应平台步骤，通过 `pip install .` 安装正式 CLI。下例复用该节创建的临时目录和虚拟环境：Ubuntu 使用 `$ARCHITECTURE_TMP/venv`，Windows PowerShell 使用 `$architectureTmp\venv`，无需重复创建或激活环境。两个命令分别导出原有样例和下文的职责搜索样例，输出均放在系统临时目录。

Ubuntu：

```bash
"$ARCHITECTURE_TMP/venv/bin/agent-architecture" export-architecture --format html \
  --config examples/offline_architecture/architecture.json \
  --output "$ARCHITECTURE_TMP/architecture.html"
"$ARCHITECTURE_TMP/venv/bin/agent-architecture" export-architecture --format html \
  --config examples/offline_architecture/role_search.json \
  --output "$ARCHITECTURE_TMP/role-search.html"
xdg-open "$ARCHITECTURE_TMP/role-search.html"
```

Windows PowerShell：

```powershell
& "$architectureTmp\venv\Scripts\agent-architecture.exe" export-architecture --format html --config .\examples\offline_architecture\architecture.json --output "$architectureTmp\architecture.html"
& "$architectureTmp\venv\Scripts\agent-architecture.exe" export-architecture --format html --config .\examples\offline_architecture\role_search.json --output "$architectureTmp\role-search.html"
Start-Process "$architectureTmp\role-search.html"
```

导出后可断开网络，也可使用文件管理器打开临时目录中的 `architecture.html` 或 `role-search.html`。HTML 文件自包含，浏览器通过本地 `file://` 地址打开即可查看、搜索和交互；不需要启动服务、模型密钥或加载在线资源。

单击角色节点，或按 `Tab` 聚焦节点后按 `Enter` / 空格键，即可查看职责及直接上游、直接下游，并突出显示与该角色相连的显式交接边。再次选择同一节点，或使用“清除选择”按钮，可恢复未选择状态。

搜索框按角色名称 `name` 和配置原始职责 `role` 做字面子串匹配，支持直接输入中文，英文字母忽略大小写；这不是语义搜索或智能推荐。页面显示匹配数量和结果列表。点击一条结果，会定位并选中对应节点，展示原始职责及显式声明的直接上游、直接下游，不会推断额外交接。搜索只帮助定位角色，完整图中的所有节点和交接边始终保留。

[职责搜索样例](examples/offline_architecture/role_search.json)仅包含四个合成角色，显式关系为“需求协调员 → 接口排查员 → 发布复核员”和“日志排查员 → 发布复核员”。在 `role-search.html` 中可依次尝试：

| 搜索词 | 匹配数量 | 预期结果 |
| --- | --- | --- |
| `错误码` | 2 | 接口排查员、日志排查员，均在职责中匹配 |
| `请求链路` | 1 | 仅接口排查员，按职责匹配 |
| `日志排查员` | 1 | 日志排查员，按名称匹配 |
| `api` 或 `API` | 1 | 接口排查员，英文忽略大小写 |
| `不存在的职责` | 0 | 显示无匹配提示，完整图仍可查看和选择 |

清空搜索框或使用清空搜索按钮可重置搜索结果，不会删除角色或交接关系。点击“接口排查员”的结果，可核对原始职责“沿请求链路排查接口错误码，整理 API 调用证据。”，其直接上游为“需求协调员”，直接下游为“发布复核员”；“日志排查员”虽也匹配“错误码”，但不与接口排查员产生额外交接。样例不含真实业务数据或凭据。

浏览器已安装的环境可在仓库根目录运行搜索交互的浏览器冒烟检查：

```console
uv run --with playwright python scripts/smoke_architecture_offline_search.py
```

### 查询 Agent 角色交接路径

`handoff-path` 查询两个角色之间沿 `can_handoff_to` 显式声明的单向交接关系。它只使用配置中的有向边，不会根据角色职责文字、反向关系或运行时行为猜测路径；输出一条稳定的最短路径，并报告所有等长最短路径的数量。

[交接路径示例配置](examples/handoff_path/architecture.json)中，“规划助手”到“复核助手”有两条等长最短路径：`规划助手 → 执行助手 → 复核助手` 和 `规划助手 → 研究助手 → 复核助手`。命令只展示其中一条，并明确说明还有其他等长方案；“复核助手”到“规划助手”则不可达，因为没有反向的显式声明。“归档助手”的 `can_handoff_to` 为空，因此保持孤立。

Ubuntu 使用上一节创建的正式安装环境运行查询，并同时导出 Markdown 与 Mermaid：

```bash
"$ARCHITECTURE_TMP/venv/bin/agent-architecture" handoff-path \
  --config examples/handoff_path/architecture.json \
  --from 规划助手 \
  --to 复核助手 \
  --markdown-output "$ARCHITECTURE_TMP/handoff-path.md" \
  --mermaid-output "$ARCHITECTURE_TMP/handoff-path.mmd"
cat "$ARCHITECTURE_TMP/handoff-path.md"
cat "$ARCHITECTURE_TMP/handoff-path.mmd"
```

Windows PowerShell：

```powershell
& "$architectureTmp\venv\Scripts\agent-architecture.exe" handoff-path --config .\examples\handoff_path\architecture.json --from 规划助手 --to 复核助手 --markdown-output "$architectureTmp\handoff-path.md" --mermaid-output "$architectureTmp\handoff-path.mmd"
Get-Content -Raw -Encoding utf8 "$architectureTmp\handoff-path.md"
Get-Content -Raw -Encoding utf8 "$architectureTmp\handoff-path.mmd"
```

查询反向方向可验证不可达结果：

```console
agent-architecture handoff-path \
  --config examples/handoff_path/architecture.json \
  --from 复核助手 \
  --to 规划助手
```

完整说明见[交接路径示例](examples/handoff_path/README.md)。该示例只包含演示数据，请勿在架构 JSON 中写入密钥或其他敏感信息。

### 比较 Agent 架构配置

完成上一节的安装后，在仓库根目录比较两份 Agent 架构 JSON。比较只检查配置中的 Agent 名称、角色/职责，以及 `can_handoff_to` 显式声明的单向交接关系；不会从职责文字推断交接，也不描述运行时行为。当前格式没有独立稳定 ID，因此按 Agent 名称精确匹配；重命名会显示为移除和新增。Agent 名称增删、职责修改和显式交接增删会分别列出；方向反转会显示为旧方向移除、新方向新增。也可继续使用 `compare-architecture` 作为命令名。

Ubuntu：

```bash
"$ARCHITECTURE_TMP/venv/bin/agent-architecture" compare \
  --before examples/architecture_compare/baseline.json \
  --after examples/architecture_compare/current.json \
  --markdown-output "$ARCHITECTURE_TMP/architecture-compare.md"
cat "$ARCHITECTURE_TMP/architecture-compare.md"
```

Windows PowerShell：

```powershell
& "$architectureTmp\venv\Scripts\agent-architecture.exe" compare --before .\examples\architecture_compare\baseline.json --after .\examples\architecture_compare\current.json --markdown-output "$architectureTmp\architecture-compare.md"
Get-Content -Raw -Encoding utf8 "$architectureTmp\architecture-compare.md"
```

命令会在终端显示分类差异，并将完整 Markdown 报告写入 `--markdown-output` 指定的文件。可查看[基线配置](examples/architecture_compare/baseline.json)、[当前配置](examples/architecture_compare/current.json)和对应的[预期差异报告](examples/architecture_compare/expected-report.md)。

以上样例会显示如下交接方向变化；完整职责差异和其他分类见 Markdown 报告：

```text
新增显式交接（1）：
  - 任务执行师 → 需求分析师

移除显式交接（1）：
  - 需求分析师 → 任务执行师
```

### 比较两次 Agent 工具调用记录

`agent-architecture compare-runs` 读取两份已有的 Agent 运行 JSON，离线回放并比较工具调用记录，而不是重新执行代理、重放工具的副作用或重新请求模型。它与[同一任务比较两种架构](#同一任务比较两种架构)中实际运行架构的比较器不同，也不同于读取架构整理产物的[历史运行比较](#比较两次历史运行)。

先按[冷安装步骤](#冷安装ubuntu-2404-lts-与-windows-1011)准备 Git、Python 3.12 并克隆仓库。然后在仓库根目录创建临时虚拟环境，通过 `pip install .` 安装正式命令行入口；不需要安装 Workflow Studio 的 YAML 依赖、配置模型密钥或启动服务。首次安装时，pip 可能需要访问包源以准备构建工具，安装后的样例比较本身不需要联网。

Ubuntu：

```bash
RUN_COMPARISON_TMP="$(mktemp -d "${TMPDIR:-/tmp}/agent-run-comparison.XXXXXX")"
python3.12 -m venv "$RUN_COMPARISON_TMP/venv"
"$RUN_COMPARISON_TMP/venv/bin/python" -m pip install .
"$RUN_COMPARISON_TMP/venv/bin/agent-architecture" compare-runs \
  --before examples/run_comparison/baseline.json \
  --after examples/run_comparison/current.json \
  --markdown-output "$RUN_COMPARISON_TMP/run-comparison.md"
cat "$RUN_COMPARISON_TMP/run-comparison.md"
```

Windows PowerShell：

```powershell
$runComparisonTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("agent-run-comparison-" + [guid]::NewGuid().ToString("N"))
py -3.12 -m venv "$runComparisonTmp\venv"
& "$runComparisonTmp\venv\Scripts\python.exe" -m pip install .
& "$runComparisonTmp\venv\Scripts\agent-architecture.exe" compare-runs --before .\examples\run_comparison\baseline.json --after .\examples\run_comparison\current.json --markdown-output "$runComparisonTmp\run-comparison.md"
Get-Content -Raw -Encoding utf8 "$runComparisonTmp\run-comparison.md"
```

命令在终端显示报告，并通过 `--markdown-output` 保存 Markdown。此示例中 `code_scout` 的工具调用由 4 次变为 3 次，耗时从 2.5 秒变为 1.25 秒；报告中的耗时差值按当前减基线计算，为 -1.25 秒。

输入格式和可复用的脱敏记录见[运行记录比较示例](examples/run_comparison/README.md)。换成自己的记录时，只需替换 `--before` 和 `--after` 的 JSON 路径；不要在记录中写入密钥或其他敏感信息。

阅读报告时注意：

- 工具调用按记录中的次序逐次保留；同名工具的重复调用不会被去重、合并成一次或覆盖，因此应结合调用次序查看差异。
- 只有双方都提供同口径、有效的 `elapsed_seconds` 时才比较耗时；任一侧缺失或口径不一致时均不可比较，不将缺失值当作 `0`，也不拿整次运行耗时替代单次工具耗时。
- 耗时差异只描述这两份记录；运行环境、输入、缓存等条件可能不同，更快或更慢不代表结果质量更好或更差，也不自动选出优胜代理。

可在同一虚拟环境中运行[离线冒烟检查](scripts/smoke_agent_run_comparison.py)，验证正式 CLI 与样例报告；该检查同样不重新执行代理或请求模型：

```bash
"$RUN_COMPARISON_TMP/venv/bin/python" scripts/smoke_agent_run_comparison.py
```

Windows PowerShell 使用 `& "$runComparisonTmp\venv\Scripts\python.exe" scripts/smoke_agent_run_comparison.py`。

### 运行八个离线原型

核心实验使用 Python 标准库。Ubuntu 运行统一的离线冒烟检查，无需安装第三方包或配置 API 密钥：

```bash
python3.12 scripts/smoke_offline_demos_recovery.py --output-dir results/offline-demos
```

Windows PowerShell 使用 Python Launcher 运行同一检查：

```powershell
py -3.12 scripts/smoke_offline_demos_recovery.py --output-dir results/offline-demos
```

命令会逐个运行八个原型，核对预期输出与轨迹内容，无需安装第三方包或配置 API 密钥。预期终端逐项显示 `PASS`，最后显示 `Offline demos passed: 8/8`，进程退出码为 `0`。本例将结果保存在仓库根目录下的 `results/offline-demos/`：每个原型的 `stdout.txt`、`stderr.txt` 和 `trace.json` 位于对应架构子目录，汇总文件为 `results/offline-demos/summary.json`。终端中的 `Artifacts saved to` 行也会显示本次结果目录的绝对路径。省略 `--output-dir` 时，结果会保留在系统临时目录下新建的 `offline-demos-recovery-*` 子目录中。

还可通过 `--timeout SECONDS` 设置每个演示的运行超时，默认值为 60 秒。

也可单独体验状态图的暂停与恢复，并保存一份可回放轨迹。

```bash
python3.12 01-stategraph-agent/demo.py --trace stategraph-trace.json
```

Windows PowerShell 将命令中的 `python3.12` 换成 `py -3.12`。终端会先显示 `First pass: paused`，随后显示 `Resume: completed` 和 `result=approved`。轨迹保存在仓库根目录的 `stategraph-trace.json`。启动本地回放器的方法见[检查与回放](#检查与回放)。

### 安装并启动 Workflow Studio

Workflow Studio 使用 PyYAML 读取 YAML 工作流，安装依赖需要访问 Python 包源。虚拟环境放在系统临时目录，避免改动系统 Python 或污染仓库。八个离线原型和命令行架构比较仍可在不安装 PyYAML 的情况下运行。

Ubuntu 在系统临时目录创建虚拟环境，然后安装依赖并启动本地编辑器：

```bash
WORKFLOW_VENV="${TMPDIR:-/tmp}/agent-architecture-lab-venv"
python3.12 -m venv "$WORKFLOW_VENV"
"$WORKFLOW_VENV/bin/python" -m pip install -r workflow_studio/requirements.txt
"$WORKFLOW_VENV/bin/python" -m workflow_studio serve
```

Windows PowerShell 在系统临时目录创建虚拟环境，然后安装依赖并启动服务：

```powershell
$workflowVenv = Join-Path $env:TEMP "agent-architecture-lab-venv"
py -3.12 -m venv $workflowVenv
& "$workflowVenv\Scripts\python.exe" -m pip install -r .\workflow_studio\requirements.txt
& "$workflowVenv\Scripts\python.exe" -m workflow_studio serve
```

打开终端输出的本地地址，默认是 `http://127.0.0.1:8766/`。默认项目目录是启动命令时的当前目录。需要操作其他目录时，使用带引号的完整路径；Ubuntu 示例为 `python -m workflow_studio serve --directory "/path/to/project"`，PowerShell 示例为：

```powershell
python -m workflow_studio serve --directory "C:\path\to\my-project"
```

服务会持续占用当前终端窗口，按 `Ctrl+C` 停止；再次启动时使用相同的项目目录即可继续读取已保存的工作流和运行记录。若 PowerShell 不允许执行虚拟环境的激活脚本，可改用 `.\.venv\Scripts\python.exe -m pip install -r .\workflow_studio\requirements.txt` 安装，并以 `.\.venv\Scripts\python.exe -m workflow_studio serve` 启动，无需激活环境。

### 常见安装与启动问题

- **Python 版本不符或命令找不到**：先运行 `python3.12 --version`（Ubuntu）或 `py -3.12 --version`（Windows）。不要依赖可能指向其他版本的 `python` 命令；Windows 安装后重新打开终端。
- **提示 `No module named yaml`**：在 Workflow Studio 的虚拟环境中重新执行 `python -m pip install -r workflow_studio/requirements.txt`。仅运行八个离线原型时不需要安装 YAML 依赖。
- **提示系统 Python 不允许安装包**：使用上述 `$TMPDIR`（Ubuntu）或 `$env:TEMP`（Windows）下的虚拟环境运行 pip，不要向系统 Python 全局安装依赖。
- **端口 8766 已被占用**：停止占用该端口的旧服务，或改用 `python -m workflow_studio serve --port 8767`，然后打开终端显示的新地址。
- **路径含空格或使用不同 Shell**：含空格的目录路径要用引号括起。`source .venv/bin/activate` 是 Ubuntu Shell 命令；PowerShell 使用 `.\.venv\Scripts\Activate.ps1`。
- **PowerShell 阻止激活脚本**：使用上面的 `.\.venv\Scripts\python.exe` 完整路径执行 pip 和 Studio 命令，不必更改执行策略。
- **模型步骤报密钥或网络错误**：离线示例不需要密钥；只有调用外部模型时才设置 `OPENAI_API_KEY` 并确认服务地址和网络可用。不要把密钥提交到仓库。

本地 Chromium 浏览器冒烟检查另需 Node.js 22.12 或更高版本和 Chromium；部分检查还使用 Python Playwright。安装与运行方法见[浏览器检查说明](#验证-cli-http-与真实-svg-渲染)和[首页恢复浏览器烟测](#首页恢复浏览器烟测)。

## 示例索引

以下示例使用本地数据，可在无模型密钥的环境中体验。Workflow Studio 示例需先安装其依赖。

| 示例 | 入口 | 预期结果 |
| --- | --- | --- |
| 八个架构原型 | [离线快速体验](#运行八个离线原型) | 各原型的输出、事件轨迹和汇总结果 |
| 导出 Agent 角色交接图 | [复制即跑](#导出-agent-角色交接图)、[JSON 配置](examples/architecture_diagram/architecture.json)、[生成的 Markdown](examples/architecture_diagram/architecture.md) | 四个角色、两条显式单向交接边和一个孤立节点 |
| 离线交互式 Agent 架构图 | [导出命令与离线打开步骤](#导出离线交互式-agent-架构图)、[JSON 配置](examples/offline_architecture/architecture.json) | 分支、循环、孤立角色和简体中文标签 |
| 查询 Agent 角色交接路径 | [复制即跑](#查询-agent-角色交接路径)、[JSON 配置](examples/handoff_path/architecture.json)、[示例说明](examples/handoff_path/README.md) | 稳定展示一条最短路径、报告等长路径数量，并区分不可达方向 |
| 比较 Agent 架构配置 | [比较命令](#比较-agent-架构配置)、[基线 JSON](examples/architecture_compare/baseline.json)、[当前 JSON](examples/architecture_compare/current.json)、[预期报告](examples/architecture_compare/expected-report.md) | 分类列出角色与显式单向交接的配置差异 |
| 比较 Agent 工具调用记录 | [安装与比较命令](#比较两次-agent-工具调用记录)、[脱敏记录与说明](examples/run_comparison/)、[冒烟检查](scripts/smoke_agent_run_comparison.py) | 离线比较已有记录，保留重复调用，只比较双方同口径的已知耗时 |
| 并排比较架构方案 | [浏览器比较页](#并排比较架构方案) | 浏览器中查看两个方案的组件、控制流程、记忆机制和工具能力 |
| 同一任务比较两种架构 | [文件整理示例](#同一任务比较两种架构) | 两套真实架构的整理产物、正确性与调用统计 |
| 查看架构运行趋势 | [运行历史趋势](#运行历史趋势) | 汇总历史比较中的完成率、正确率和运行指标 |
| 检查架构运行评分卡 | [架构运行评分卡](#架构运行评分卡) | 将完成率和产物正确率与默认目标对照，并导出 Markdown |
| 检查 Python 模块依赖环 | [依赖环路分析](#检查模块依赖环路) | 查看环路模块、闭环路径，并导出 Markdown 报告 |
| 查询 Python 模块依赖路径 | [模块依赖路径查询](#查询模块依赖路径) | 查询有向依赖链，识别直接或间接依赖，并统计等长最短路径 |
| 分析架构变更影响 | [架构变更影响分析](#分析架构变更影响) | 查看直接变更模块、受影响下游模块及依赖路径；无代码变更时显示提示并成功退出 |
| 离线工单批处理 | [工作流](workflows/offline-ticket-triage.yaml)、[样例 CSV](workflow_studio/support-tickets.csv) | 每行工单的分类结果，运行方式见[CSV 批量运行](#已发布工作流与-csv-批量运行) |
| 人工编辑通知 | [运行说明](examples/human_edit_step/README.md) | 暂停等待修改维护日期，继续后写出通知文件 |
| 订单条件分流 | [运行说明](examples/conditional_branches/README.md) | 根据订单金额选择命中或默认路线 |
| 名单列表循环 | [运行说明](examples/list_iteration/README.md) | 按输入顺序生成逐项回执并汇总结果 |

## Agent 人设比较

可将多个本地适配器放到同一任务和上下文中比较。比较 CLI 会保存各个人设的回答、独立事件轨迹、工具调用、耗时及生成文件；浏览器工作区用于查看报告。

```console
python -m agent_architecture_lab.agent_comparison personas
python -m agent_architecture_lab.agent_comparison run \
  --task "检查仓库入口并总结各自职责。" \
  --personas architecture_mapper code_scout \
  --context "请给出维护者可核对的证据。" \
  --workspace . --timeout 30 --max-tool-calls 10 --output-dir comparisons \
  --mermaid-output comparisons/comparison.mmd
```

报告保存在 `comparisons/<id>.json` 与 `comparisons/<id>.md`，人设生成文件位于 `comparisons/<id>/<persona>/`。添加 `--json` 可将完整报告输出到标准输出。若要打开浏览器工作区，可单独启动回放服务器：

```console
mkdir -p traces
python -m replay_viewer --traces ./traces --workspace ./my-local-project
```

将 `./my-local-project` 替换为要分析的本地项目目录。打开 `http://127.0.0.1:8765/` 查看比较工作区，或打开 `/replay` 查看轨迹。每次比较都会扫描配置工作区中的 Python 本地模块导入关系；报告及 JSON、Markdown 导出均包含关系数据。点击关系图节点可查看对应文件源码；在同一工作区重新运行比较会刷新关系图，没有边时页面会显示明确提示。浏览器报告和生成文件保存在 `traces/comparisons/`。确定性适配器和仓库检查示例见 [人设比较说明](agent_architecture_lab/agent_comparison/WALKTHROUGH.md)。

### 导出 Python 模块关系图为 Mermaid

上面的比较命令通过 `--mermaid-output` 将关系图写入 `comparisons/comparison.mmd`。在浏览器比较工作区运行比较后，点击“导出 Mermaid”可下载当前报告的 `agent-comparison.mmd`。两处导出均使用报告的 `module_map`，生成可直接渲染的 `flowchart TD` 源码。节点标签包含模块 ID 和相对文件路径。Mermaid `subgraph` 按模块 ID 中第一个点号前的部分分组，无点号时使用整个 ID，前缀为空时使用 `root`。例如，仓库中的 `01-stategraph-agent.demo` 归入 `01-stategraph-agent`。分组、节点和有向导入边按稳定顺序输出。

在默认终端输出中，无可分析模块时会显示“未发现可分析的 Python 模块”，导出的 Mermaid 文件包含注释 `%% 未发现可绘制的 Python 模块依赖关系`。有模块但没有本地导入边时，终端会显示“未发现项目内 Python 模块导入关系”，Mermaid 文件仍包含模块节点。无法读取或解析的 Python 文件记录在报告的 `module_map.skipped` 中。

需要只扫描项目并导出关系图时，可以使用独立命令 `export-mermaid`，也可以使用别名 `mermaid`。

```console
python -m agent_architecture_lab.agent_comparison export-mermaid --workspace <项目目录>
python -m agent_architecture_lab.agent_comparison mermaid --workspace <项目目录> --output <关系图路径>
```

命令从 `--workspace` 指定的目录递归扫描 `.py` 文件。隐藏目录、`__pycache__`、`build`、`dist`、`node_modules`、虚拟环境和第三方依赖目录会被跳过，符号链接也不会跟随。`src/` 会从模块 ID 中去掉，`__init__.py` 表示所在的包。文件无法读取或存在语法错误时会记录为跳过项，其余文件继续生成关系图。省略 `--output` 时，完整 Mermaid 源码直接写入标准输出，便于管道传递或复制。指定 `--output` 时，命令创建所需的父目录并以 UTF-8、LF 换行写入文件。

下面的示例创建一个临时项目，展示标准输出和文件输出两种用法。

```bash
project_dir="$(mktemp -d)"
mkdir -p "$project_dir/src/shop"
cat > "$project_dir/src/shop/api.py" <<'PY'
from shop.auth import authorize
from shop.orders import submit
PY
cat > "$project_dir/src/shop/auth.py" <<'PY'
from shop.core import validate

def authorize():
    return validate()
PY
cat > "$project_dir/src/shop/orders.py" <<'PY'
from shop.core import validate

def submit():
    return validate()
PY
cat > "$project_dir/src/shop/core.py" <<'PY'
def validate():
    return True
PY

# 省略 --output，Mermaid 源码直接显示在终端
python -m agent_architecture_lab.agent_comparison export-mermaid \
  --workspace "$project_dir"

# 指定 --output，将 Mermaid 源码保存到文件
python -m agent_architecture_lab.agent_comparison export-mermaid \
  --workspace "$project_dir" \
  --output "$project_dir/modules.mmd"
cat "$project_dir/modules.mmd"
```

扫描结果中的模块 ID 为 `shop.api`、`shop.auth`、`shop.orders` 和 `shop.core`，因为示例的 `src/` 前缀会被移除。将终端输出或 `.mmd` 文件内容粘贴到 Markdown 的 Mermaid 代码块即可。

````markdown
```mermaid
flowchart TD
    shop_api["shop.api<br/>src/shop/api.py"]
    shop_auth["shop.auth<br/>src/shop/auth.py"]
    shop_orders["shop.orders<br/>src/shop/orders.py"]
    shop_api --> shop_auth
    shop_api --> shop_orders
```
````

将这段 Markdown 提交到 GitHub 或 GitLab 后，在支持 Mermaid 的预览中查看图形。普通编辑器只显示源代码时，可把从 `flowchart TD` 开始的内容复制到在线编辑器，或使用编辑器提供的 Mermaid 预览功能。[Mermaid Live Editor](https://mermaid.live/)

Windows PowerShell 使用同一 CLI，包含中文或空格的路径请加引号。

```powershell
py -3.12 -m agent_architecture_lab.agent_comparison run --task "检查仓库入口并总结各自职责。" --personas architecture_mapper code_scout --workspace . --output-dir ".\results\人设比较" --mermaid-output ".\results\人设比较\comparison.mmd"
```

### 查看模块耦合热点

`hotspots` 会扫描项目内的 Python 模块导入关系，在终端表格中列出排名靠前的模块，并将同一结果导出为 Markdown。`fan-in`（被依赖模块数）表示导入该模块的不同本地模块数；`dependencies`（依赖模块数）表示该模块导入的不同本地模块数；`total` 是两者之和。每条模块间导入关系只计一次。

结果先按 `total` 降序、`fan-in` 降序、`dependencies` 降序排列，再按模块 ID 和相对路径升序排列；最后的字典序规则使并列结果保持稳定。`--limit` 指定最多显示和导出的行数。

```console
python -m agent_architecture_lab.agent_comparison hotspots --workspace <项目目录> --limit 10 --markdown-output <报告路径>
```

例如，分析当前目录下的项目，并把前 10 个热点写入 Markdown 报告：

```console
python -m agent_architecture_lab.agent_comparison hotspots \
  --workspace . --limit 10 \
  --markdown-output reports/coupling-hotspots.md
```

### 对比两版项目依赖

`dependency-diff` 分别扫描基线版和当前版目录中的 Python 静态导入，报告新增、移除的普通依赖及各自的源文件、目标文件和导入行号；新出现或已消除的循环会单独列出闭环路径及每条边的位置。循环专属边不会在普通依赖列表中重复计数。扫描只读取项目文件，JSON 报告写到终端，Markdown 报告写入指定路径。

将两个真实项目目录传给 `--before` 和 `--after`，例如比较 `./releases/before` 与 `./releases/after`，并保存可审阅报告：

```bash
python -m agent_architecture_lab.agent_comparison dependency-diff \
  --before ./releases/before \
  --after ./releases/after \
  --markdown-output ./reports/dependency-diff.md
```

终端 JSON 中，`added_dependencies` 和 `removed_dependencies` 的每项都含 `source_path`、`target_path` 与 `line`；`added_cycles`、`removed_cycles` 含闭合的 `path`，以及 `edges` 中逐条可定位的 `path`、`line`。将同一目录同时传给两项参数，可确认项目没有架构依赖变化：

```bash
python -m agent_architecture_lab.agent_comparison dependency-diff \
  --before ./releases/before \
  --after ./releases/before
```

### 检查模块依赖环路

需要 Python 3.10 或更新版本。先在仓库根目录创建并激活虚拟环境，再安装项目：

```console
export TMPDIR="${TMPDIR:-/tmp}"
python3 -m venv "$TMPDIR/agent-architecture-lab-venv"
source "$TMPDIR/agent-architecture-lab-venv/bin/activate"
python -m pip install -e .
```

`cycles` 扫描指定工作区的 Python 模块依赖，并按循环组报告结果。每组包含成员模块及其源文件、单条代表闭环路径，以及该路径每条导入边在源文件中的位置。下面先创建三个互相导入的 Python 模块，再通过公开 CLI 分析这个临时项目，并把报告写到 Markdown 文件：

```bash
PROJECT_DIR="$(mktemp -d)"
mkdir -p "$PROJECT_DIR/src"
cat > "$PROJECT_DIR/src/alpha.py" <<'PY'
import beta
import gamma
PY
cat > "$PROJECT_DIR/src/beta.py" <<'PY'
import gamma
PY
cat > "$PROJECT_DIR/src/gamma.py" <<'PY'
import alpha
PY

agent-architecture cycles \
  --workspace "$PROJECT_DIR" \
  --markdown-output "$TMPDIR/dependency-cycles.md"
```

上述文件构成 `alpha → beta → gamma → alpha` 的闭环。将 `PROJECT_DIR` 替换为其他本地项目目录也可执行分析；省略 `--markdown-output` 时只显示终端报告，提供该选项时还会将报告写入 `$TMPDIR` 中的 Markdown 文件并打印文件路径。报告正文如下：

```text
# 模块循环依赖报告

- 循环组数：1

## 循环组 1

成员模块：
- alpha（src/alpha.py）
- beta（src/beta.py）
- gamma（src/gamma.py）

代表闭环路径：alpha -> beta -> gamma -> alpha

闭环导入位置：
- src/alpha.py:1：alpha -> beta
- src/beta.py:1：beta -> gamma
- src/gamma.py:1：gamma -> alpha
```

成员列表说明哪些模块处于同一强连通循环组；代表路径展示一条可核对的闭环，不枚举该组内所有可能路径。每条闭环导入位置的 `文件路径:行号` 指向源模块中声明该导入的位置，可据此定位并拆分模块耦合。没有循环时，终端和 Markdown 报告都显示“未发现循环依赖。”；无效工作区会报告失败，不会误报为无环。

在仓库根目录运行冒烟检查，可验证真实 CLI 对多个闭环、终端及 Markdown 报告的输出，以及移除一条导入边后的无环结果：

```console
python scripts/smoke_dependency_cycles.py
```

### 查询模块依赖路径

`path` 会扫描 `--workspace` 指定的本地 Python 项目，然后按有向导入关系查询起点模块到终点模块的最短路径。边的方向是“源模块 → 目标模块”，表示“源模块依赖目标模块”；因此只有沿此方向可达才算存在依赖路径，反向依赖不会被当作正向路径。一个导入边是直接依赖，多条边组成的是间接依赖。若存在多条等长最短路径，命令会稳定地选出按模块 ID 字典序最小的一条作为示例路径，并报告等长最短路径总数；结果不枚举所有路径。

下面用 shell here-doc 建立真实的临时 Python 项目。扫描在每次 `path` 查询时自动执行，不需要单独运行扫描命令：

```bash
PROJECT_DIR="$(mktemp -d)"
mkdir -p "$PROJECT_DIR/src/shop"
cat > "$PROJECT_DIR/src/shop/api.py" <<'PY'
from shop.auth import authorize
from shop.orders import submit
PY
cat > "$PROJECT_DIR/src/shop/auth.py" <<'PY'
from shop.core import validate
PY
cat > "$PROJECT_DIR/src/shop/orders.py" <<'PY'
from shop.core import validate
PY
cat > "$PROJECT_DIR/src/shop/core.py" <<'PY'
def validate():
    return True
PY

python -m agent_architecture_lab.agent_comparison path \
  --workspace "$PROJECT_DIR" --start shop.api --end shop.orders
python -m agent_architecture_lab.agent_comparison path \
  --workspace "$PROJECT_DIR" --start shop.api --end shop.core
```

第一条查询是一条边的直接依赖 `shop.api → shop.orders`。第二条查询是两条边的间接依赖；此项目中有两条等长最短路径：`shop.api → shop.auth → shop.core` 和 `shop.api → shop.orders → shop.core`。终端会显示稳定选出的第一条，以及“共有 2 条等长最短路径”的提示。`--start` 与 `--end` 接受扫描得到的模块 ID；`src` 目录会被省略，因此本例 ID 是 `shop.api` 等，而不是文件路径。

若起点或终点不存在，终端分别显示“起点模块不存在”或“终点模块不存在”；若两个模块都存在但沿依赖方向不可达，则显示“沿依赖方向从起点到终点不可达”，这和查询反向依赖不是一回事。起点与终点相同会显示零条边，并说明它们是同一模块，不属于直接或间接依赖。工作区必须是存在的普通目录且不能是符号链接；无效工作区会显示“依赖路径分析失败：工作区必须是存在的普通目录（不接受符号链接）”，命令以非零状态退出。模块不存在或路径不可达是有效查询结果，会分别给出中文说明，不会混同为扫描失败。

### 分析架构变更影响

`change-impact` 将 `--base` 指定的 Git 引用作为基线，与 `--workspace` 中当前工作树的最终状态比较，覆盖已暂存、未暂存，以及未被 Git 忽略的未跟踪 Python 文件。命令沿反向依赖报告直接变更模块和下游受影响模块，并按模块 ID 稳定排序。`--base` 默认是 `HEAD`；指定分支或提交可查看相对该基线的影响。

分析范围与现有架构扫描一致，仅包含工作区内可解析的 Python 模块及静态导入关系，不分析动态导入、运行时调用或第三方库内部依赖。命令合并基线与当前依赖图，因此删除模块或移除导入关系后仍能追踪原有影响。显示的路径保持导入方向，例如 `受影响模块 → 中间模块 → 变更模块`；一条边标记为直接影响，多条边标记为间接影响。

从仓库根目录分析当前工作区相对 `main` 基线的影响（请将 `main` 替换为本地实际存在的分支或提交）：

```bash
python -m agent_architecture_lab.agent_comparison change-impact \
  --workspace . --base main
```

Windows PowerShell：

```powershell
py -3.12 -m agent_architecture_lab.agent_comparison change-impact --workspace . --base main
```

若要检查工作区相对默认 `HEAD` 的结果，可省略 `--base`。相对所选基线未发现 Python 模块变更时（例如仅修改 README），命令会显示无变更提示，并以状态码 `0` 正常退出：

```bash
python -m agent_architecture_lab.agent_comparison change-impact --workspace .
```

Windows PowerShell：

```powershell
py -3.12 -m agent_architecture_lab.agent_comparison change-impact --workspace .
```

在仓库根目录运行真实 Git 变更冒烟检查，会创建临时 Python 项目，验证直接与间接依赖路径、默认与历史基线、暂存及未跟踪变更，以及提交后的无变更结果：

```bash
python scripts/smoke_change_impact.py
```

#### 中文路径 CI 恢复冒烟检查

`scripts/smoke_architecture_ci_recovery.py` 专门验证人设比较的中文项目路径、中文 Python 模块依赖及 UTF-8 Mermaid 导出。它会创建 `中文项目/src/订单服务/` 样例，以子进程真实调用公开 CLI，检查两个离线人设完成、3 个模块节点、`订单服务.入口 → 订单服务.价格` 有向导入关系，以及 JSON、Markdown 和 Mermaid 中的中文内容；Mermaid 文件还必须使用 LF 换行。此检查不调用模型或付费服务，只依赖 Python 标准库，不需要 Node.js、Chromium 或 Playwright；它不替代下一节的 HTTP 与真实 SVG 渲染检查。

在已安装 pytest 的 Python 3.12 环境中，从仓库根目录执行以下验收命令；检查环境的安装方法见[检查与回放](#检查与回放)。Ubuntu：

```bash
python -m pytest -q && python scripts/smoke_architecture_ci_recovery.py
```

Windows PowerShell 5.1 不支持 `&&`，应仅在 pytest 成功后运行冒烟检查：

```powershell
py -3.12 -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "pytest 检查失败，退出码：$LASTEXITCODE" }
py -3.12 scripts/smoke_architecture_ci_recovery.py
```

若使用[检查与回放](#检查与回放)中创建的 Windows 检查虚拟环境，将两处 `py -3.12` 换为 `& $python`，即可直接使用已安装依赖的解释器，无需激活脚本。

成功时会显示 `Architecture CI recovery smoke passed: real CLI, Unicode module map, and UTF-8 Mermaid export.`，并打印 `Retained artifacts` 与 `Audit summary` 的绝对路径；失败时返回非零退出码，并保留执行阶段已产生的诊断文件。默认产物保存在系统临时目录中新建的 `architecture-ci-recovery-*` 目录，遵循 Python `tempfile` 的有效 `TMPDIR`、`TEMP`、`TMP` 设置，不写入仓库。也可用 `--output-dir` 指定不存在或为空的目录；已有非空目录会被拒绝，避免覆盖上次证据。

产物包含 `cli.command.json`、`cli.stdout.txt`、`cli.stderr.txt`、`summary.json`、中文项目样例、`比较产物/` 下的 JSON/Markdown 报告及人设生成文件，以及 `exports/模块关系图.mmd`。`summary.json` 记录每项断言结果与运行产物范围；其中 `diff_scope.repository_files` 仅记录冒烟开始时的未提交路径，不是提交或 PR 的完整差异清单。CI 在 Ubuntu 与 Windows Python 3.12 矩阵中运行同一脚本，将结果写入 `${{ runner.temp }}/architecture-ci-recovery`，并通过 `architecture-ci-recovery-<系统>-python-3.12` 产物保留；不能仅凭本地通过就声称某个提交的 Windows CI 已通过。

2026 年 12 月 19 日，在 Linux、Python `3.12.3` 环境中实际执行上述 Ubuntu 验收组合命令，退出码为 `0`：pytest 报告 `388 passed, 66 subtests passed in 77.40s (0:01:17)`，随后冒烟脚本显示上述成功提示。完整终端记录保留在本轮 `$TMPDIR/readme-prescribed-validation-20261219T112300Z.log`，冒烟产物和逐项断言保留在 `$TMPDIR/architecture-ci-recovery-wpdf68cm/summary.json`（本轮 `$TMPDIR` 为 `/data/factory-tmp/auto-20280202-architecture-ci-recovery`）。这是当前工作树的本地实测结果，不是官方失败首因的确认，也不是 Windows CI 通过记录；远程结果必须按对应提交 SHA 单独核实。

#### 验证 CLI、HTTP 与真实 SVG 渲染

在仓库根目录运行 `python scripts/smoke_module_dependency_map.py` 可验证 CLI 导出的分组、跨组导入关系和空状态提示。

从仓库根目录运行下面的冒烟检查，会在中文样例项目路径中调用真实 CLI 和 HTTP 比较、重复导出并核对报告，再使用 Mermaid 12.4.1 和本机 Chromium 将两份导出分别渲染成 SVG，逐项核对所有节点标签、全部有向边及箭头方向，并要求浏览器错误为零。此检查不调用模型或付费服务，但每次运行都需要访问 npm 软件源以获取渲染模块。

渲染检查需要 Node.js 22.12.0 或更高版本（含 npm）、Python Playwright 和已安装的 Chromium。可用 `node --version`、`npm --version` 检查 Node.js 环境，再安装 Python 渲染依赖；已有可用 Chromium 时无需重复安装浏览器：

```console
python -m pip install playwright
python -m playwright install chromium
python scripts/smoke_architecture_export.py --output-dir results/architecture-export
```

安装 Playwright 和 Chromium 需要访问对应下载源；若 Linux 缺少 Chromium 系统依赖，可在安装浏览器时使用 `python -m playwright install --with-deps chromium`。冒烟脚本本身不会安装或更新浏览器，按 `CHROME_BIN`、`PLAYWRIGHT_BROWSERS_PATH`、`~/.cache/ms-playwright` 的顺序查找已安装的 Chromium。`CHROME_BIN` 应是可执行文件完整路径；自定义浏览器缓存时，安装与运行需使用相同的 `PLAYWRIGHT_BROWSERS_PATH`。浏览器从渲染临时目录启动并使用相对临时路径，避免 Linux 上过长的 `TMPDIR` 触发 Unix socket 路径长度限制。

Windows PowerShell 可显式指定 Playwright 的浏览器缓存目录，然后运行同一检查：

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $env:LOCALAPPDATA "ms-playwright"
py -3.12 -m pip install playwright
py -3.12 -m playwright install chromium
py -3.12 scripts/smoke_architecture_export.py --output-dir ".\results\架构导出"
```

成功时逐项显示 `PASS`，最后显示 `Mermaid 导出烟测通过`，退出码为 `0`；任何断言或依赖失败时退出码非零，并保留诊断信息。`scripts/smoke_mermaid_export.py` 是相同检查的兼容入口，也接受 `--output-dir`。

示例产物保留在 `results/architecture-export/`（Windows 示例为 `results/架构导出/`）：`comparison.mmd` 是实际 HTTP 导出，`architecture.svg` 是它的真实渲染结果，`report.json` 是实际比较报告，`exports/shop-map.mmd` 与 `cli-architecture.svg` 保存 CLI 导出及渲染，另有 CLI 日志、原始 JSON/Markdown 报告、`render-results.json`、`browser-errors.json` 和 `summary.json`。终端 `Artifacts saved to` 行及主要文件列表给出可直接查看的绝对路径。省略 `--output-dir` 时，脚本通过 Python `tempfile` 创建并保留系统临时目录中的 `architecture-export-*` 产物目录，遵循有效的 `TMPDIR`、`TEMP`、`TMP` 等系统设置，不会在退出时删除产物。下载的 Mermaid 包、Node/npm 缓存及渲染临时文件另放临时目录，结束后清理，不写入仓库或用户的 npm 缓存。

#### Windows 换行回归与验证记录

2026 年 12 月 14 日，历史 Windows Python 3.12 作业 `49275546053 / 151604634297` 的公开错误注解指出：`python run_checks.py` 在 `test_modules_are_served_without_hiding_missing_files` 中失败，预期字节为 `b'export default {};\n'`，实际为 `b'export default {};\r\n'`。这是测试样例通过默认文本写入发生的平台换行转换，不是 HTTP 服务应当改写文件内容。修复为样例显式使用 UTF-8 和 LF；原有响应字节、MIME、缺失文件及 favicon 断言全部保留，并增加默认 CRLF 写入的回归验证。历史完整作业日志需要登录读取，此处不将公开注解或本地模拟称为完整 Windows 日志。

本地 Python 3.12 验证结果（Windows CI 结果需另按提交 SHA 核对，不能用本地模拟替代）：

| 命令或检查 | 修复前 | 修复后 |
| --- | --- | --- |
| 原测试在本地模拟 Windows 默认 CRLF 写入 | 1 项失败、1 项通过，退出码 1，复现相同字节差异 | 4 项通过，退出码 0 |
| `python -m unittest discover -s tests -p test_smoke_mermaid_export.py -v` | 原测试未显式固定样例换行 | 原生与模拟 CRLF 两组共 4 项通过，退出码 0 |
| `python run_checks.py` | 历史 Windows 作业退出码 1 | 本地 8 个原型及共享组件共 314 项测试通过，退出码 0 |
| `python scripts/smoke_architecture_export.py` | 主分支缺少该入口 | 真实 CLI、HTTP 及两份 SVG 渲染通过，每图 5 个节点、2 条有向边，浏览器错误为 0 |

## 同一任务比较两种架构

人设比较针对同一架构里的不同适配器；下面的命令则直接运行仓库现有的状态图和 Agent 交接入口，让它们处理同一批本地文件：

命令行比较直接使用仓库内的两个架构原型和 Python 标准库，无需安装第三方包、启动 Workflow Studio 或设置模型密钥。从仓库根目录运行以下命令，可直接用脱敏样例完成一次比较：

```console
python3 scripts/compare_architectures.py
```

Windows PowerShell 使用 Python Launcher 运行同一个比较器：

```powershell
py -3.12 scripts/compare_architectures.py
```

默认比较 `01-stategraph-agent` 与 `02-agent-handoff-runtime`，结果写入 `results/architecture-comparison/` 下按运行时间命名的新目录。要换成自己的文件，可将文件放入本地目录并指定 `--input-dir`，例如：

```console
python3 scripts/compare_architectures.py \
  --input-dir ./my-files \
  --output-dir results/architecture-comparison/my-run
```

PowerShell 指定输入和输出目录时使用相同的参数：

```powershell
py -3.12 scripts/compare_architectures.py --input-dir ".\my-files" --output-dir ".\results\architecture-comparison\my-run"
```

示例中的 `./my-files` 应替换为包含待整理文件的目录。任务会把文件按扩展名归入 `markdown`、`table`、`text` 或 `other` 目录。比较器分别保存每个方案实际收到的输入副本、整理产物和 `stats.json`，并在 `comparison.json` 中记录两份输入摘要是否一致。终端以并列表格展示两方案的产物清单、完成状态、正确性、文件操作调用次数和实测耗时；完成与正确性是不同指标，耗时只供参考，不会自动选出胜者。该任务完全离线，不调用模型或付费服务；`model_calls` 明确记录为 `0`。脱敏样例的实际运行结果保存在 `examples/architecture_comparison/sample-run/`。

每次常规比较也会在本次运行目录生成 Markdown 对比报告 `comparison-report.md`。若要从已有运行目录中的 `comparison.json` 重新生成报告并在终端查看 Markdown，可指定 `--export-report` 和包含该结果的 `--output-dir`，例如：

```console
python3 scripts/compare_architectures.py --export-report --output-dir results/architecture-comparison/my-run
```

Windows PowerShell：

```powershell
py -3.12 scripts/compare_architectures.py --export-report --output-dir ".\results\architecture-comparison\my-run"
```

若指定目录中没有可用的比较结果，比较器会提示先运行一次架构比较。

### 运行历史趋势

比较器默认将每次运行保存在 `results/architecture-comparison/` 下的新目录。要查看这些历史记录的汇总和按时间排列的指标，从仓库根目录运行：

```console
python scripts/architecture_run_trends.py
```

默认汇总所有有历史记录的架构方案。也可只查看一个方案，或指定其他历史根目录：

```console
python scripts/architecture_run_trends.py 01-stategraph-agent
python scripts/architecture_run_trends.py --history-dir ./my-architecture-history
```

方案标识是可选的位置参数，可选值为 `01-stategraph-agent` 和 `02-agent-handoff-runtime`。省略该参数会显示历史中有记录的全部方案。`--history-dir` 可与方案筛选、CSV 导出参数组合使用。

可用 `--from` 和 `--to` 按运行记录时间筛选，并用 `--metrics` 选择要展示和导出的指标。日期使用 `YYYY-MM-DD` 格式，按 UTC 解释，结束日期包含当天整天；也支持带时区的 ISO 时间，例如 `2026-01-01T08:00:00+08:00`，起止时刻均包含在范围内。默认历史目录为 `results/architecture-comparison/`。例如筛选 2026 年内的记录，只导出文件操作调用、执行步骤和耗时指标：

```console
python scripts/architecture_run_trends.py \
  --from 2026-01-01 --to 2026-12-31 \
  --metrics tool_calls,execution_steps,elapsed_ms \
  --export-csv ./architecture-run-trends.csv
```

可选指标名为 `tool_calls`（文件操作调用）、`execution_steps`（执行步骤）、`event_count`（事件数）、`elapsed_ms`（实测耗时，毫秒）和 `model_calls`（模型调用）。

要同时保留终端趋势表并将运行明细导出为 CSV，可指定输出文件；也可在导出时筛选一个方案：

```console
python scripts/architecture_run_trends.py --export-csv ./architecture-run-trends.csv
python scripts/architecture_run_trends.py 01-stategraph-agent --export-csv ./stategraph-agent-trends.csv
```

输出包含每个方案的历史记录数、完成率、产物正确率，以及所选指标的有效记录数、平均值、最小值与最大值。详细记录按 UTC 时间列出任务、完成状态、产物正确性及所选指标。CSV 使用 UTF-8（含 BOM），包含运行标识、比较文件、运行时间、任务状态和所选指标；`run_id` 标识运行所在路径，`comparison_file` 给出对应 `comparison.json` 相对历史根目录的路径。缺失指标在 CSV 中留空，终端汇总会标为无有效数据。若历史目录为空、日期范围内没有记录或筛选的方案没有记录，命令会提示没有匹配的架构运行记录；指定 CSV 时仍会生成仅含字段标题的文件，并提示没有可导出的运行记录。日期格式无效、起止日期不合法或指标名不在上述列表中时，命令会提示筛选条件无效。

运行端到端冒烟检查会调用这两个真实架构入口，在 `$TMPDIR` 中生成并清理本次结果，同时核对输入摘要、文件内容、工具调用次数及非零实测耗时：

```console
bash scripts/smoke_architecture_comparison.sh
```

### 架构运行评分卡

评分卡读取 `results/architecture-comparison/` 中已有的 `comparison.json` 历史记录，不会重新运行架构。省略方案 ID 时汇总所有有记录的方案；也可指定一个方案，并将评分卡导出为 Markdown：

```console
python scripts/architecture_run_scorecard.py
python scripts/architecture_run_scorecard.py 01-stategraph-agent --export-markdown ./scorecard.md
```

默认目标是完成率和产物正确率均达到 100%，两项都达标时总体判定为达标；评分卡不计算综合数值分数。终端会列出实际率、目标率、达标状态及达标记录数；文件操作调用、执行步骤、事件数、实测耗时和模型调用量会显示有效记录数及平均值、最小值和最大值，仅供参考，不参与判定。方案 ID 为 `01-stategraph-agent` 或 `02-agent-handoff-runtime`，指定的方案需在历史目录中有运行记录。若尚无历史记录，先运行上文的[同一任务比较两种架构](#同一任务比较两种架构)示例。

### 比较两次历史运行

要比较同一或不同架构在两次历史运行中的结果，可将历史目录名作为运行 ID：

```console
python scripts/architecture_run_compare.py run-1 run-2
python scripts/architecture_run_compare.py run-1 run-2 --export-markdown ./run-comparison.md
```

默认从 `results/architecture-comparison/` 读取运行记录。也可指定其他历史根目录、只比较一个架构，并将报告导出为 Markdown：

```console
python scripts/architecture_run_compare.py run-1 run-2 \
  --history-dir ./my-architecture-history \
  --architecture-id 01-stategraph-agent \
  --export-markdown ./run-comparison.md
```

每个运行 ID 对应历史根目录下包含 `comparison.json` 的目录。终端和 Markdown 报告会展示两次运行信息、架构结果、双方均有效的数值指标及“第二次 − 第一次”的差值；缺失或无效指标不会作为有效差值，只有一侧有效的指标会单独列出。该比较只报告数据，不据此自动评判或选择架构。

需要在本地运行架构比较 CI 恢复冒烟入口时，可从仓库根目录执行：

```console
python scripts/smoke_comparison_ci_recovery.py
```

该脚本会真实运行比较 CLI 两次：一次使用仓库脱敏样例，另一次使用自动生成的嵌套混合文件样例；它会核对两种架构收到相同输入、输出内容正确，并确认记录了一次工具调用和零模型调用。默认情况下，脚本会把 `summary.json`、命令记录、CLI 日志及比较产物保留在系统临时目录。也可用 `--output-dir` 指定一个空目录保存诊断产物，并用 `--timeout` 调整每次 CLI 运行的时限，例如：

```console
python scripts/smoke_comparison_ci_recovery.py --output-dir ./comparison-recovery-diagnostics --timeout 60
```

这与上面的 `bash scripts/smoke_architecture_comparison.sh` 不同：Shell 冒烟脚本结束时会清理临时结果；如需排查该 Shell 冒烟，可直接运行比较器并指定 `--output-dir`，再检查 `comparison.json` 和各架构目录中的 `stats.json`。

### 架构比较 CI 故障恢复记录

GitHub Actions 运行 `#166`（run ID `49743510848`）在 Linux 与 Windows 作业的架构比较 lint 步骤失败；对应提交为 `b619c4c96988b5987970ab86460ae742a533233f`。失败检查使用的命令是：

```console
python -m ruff check replay_viewer scripts/compare_architectures.py scripts/smoke_local_run_comparison.py tests/test_replay.py tests/test_architecture_comparison.py
```

当前无法读取该次作业日志，因此不能把推测写成日志确认的原因。本地用 Ruff `0.12.12` 执行上述检查通过，而未固定版本的较新 Ruff `0.17.7` 对同一组文件报告了 30 项 lint 诊断；这复现了版本漂移风险，但不是对原始日志的直接核实。为避免 CI 随包源上的最新 Ruff 规则漂移，检查环境固定安装 `ruff==0.12.12`。恢复检查另外通过 `scripts/smoke_comparison_ci_recovery.py` 两次实际调用现有比较 CLI，分别验证仓库脱敏样例和生成的嵌套混合文件样例；CI 会上传命令、CLI 日志、结果和 `summary.json` 作为 `comparison-ci-recovery-*` 产物。

2026 年 12 月 16 日，GitHub Actions 运行 `#167`（run ID `49758633713`）在 `windows-latest` 与 `ubuntu-latest` 的 Python 3.12 作业中都失败于 `Lint architecture comparison recovery changes`；运行元数据记录的提交 SHA 为 `28fb32e99b0e42ffdac573f68fe7102fd6d3624a`。GitHub 作业日志下载接口返回 HTTP 403（`Must have admin rights to Repository`），因此无法取得或核实完整原始日志；以下失败命令来自该提交工作流 `.github/workflows/ci.yml` 中配置的 `run`，不是声称从原始日志读取：

```console
python -m ruff check scripts/compare_architectures.py scripts/smoke_comparison_ci_recovery.py tests/test_architecture_comparison.py
```

将失败 SHA 检出到独立临时工作树后，以固定的 Ruff `0.12.12` 执行上述原样命令，本地复现 `scripts/compare_architectures.py:10` 的 `F401`：`import os` 未使用（退出码 `1`）。根因是比较器不再使用该导入，但源码仍保留它；修复仅删除该无用导入，未收窄 lint 文件范围或关闭规则。修复后的同一命令通过（退出码 `0`）。这确认了源码上的可重复根因，但不替代受权限限制、无法取得的 GitHub 原始日志。

本地按工作流命令 `python scripts/smoke_comparison_ci_recovery.py --output-dir "${{ runner.temp }}/comparison-ci-recovery"` 通过 `scripts/smoke_comparison_ci_recovery.py` 实际调用现有比较 CLI 两次；本轮结果保留在 `/tmp/runner-temp-rerun/comparison-ci-recovery/`：

| 样例 | 输入文件 | 每种架构的分类输出 | 真实比较 CLI 结果 |
| --- | --- | --- | --- |
| 仓库脱敏样例 | `inventory.csv`、`meeting-notes.md`、`readme.txt` | `table/`、`markdown/`、`text/` 各 1 个文件 | 两架构均完成且正确；实测耗时分别为 573.269 ms、5.990 ms |
| 嵌套混合文件样例 | `opaque.bin`、`批次二/fixture.csv`、`批次二/notes.md` | `other/`、`table/`、`markdown/` 各 1 个文件 | 两架构均完成且正确；实测耗时分别为 188.760 ms、71.321 ms |

两次命令均退出码 `0`，每个样例有 3 个输入文件、每种架构产生 3 个输出文件；`comparison.json` 记录两架构输入摘要相同，且对应输出 SHA-256 与原输入内容一致。每个架构各有 1 次工具调用、0 次模型调用，均无错误；比较结果不按耗时自动选胜者。CLI 命令、标准输出/错误、逐架构输入副本、输出摘要和 `summary.json` 均在上述目录留存，CI 也会上传同类证据。独立验收者以 Python `3.12.3` 和 Ruff `0.12.12` 独立重跑原样 lint 命令及冒烟命令，两者退出码均为 `0`；其 `2/2` 样例、清单与 SHA-256、输入副本、输出摘要、`stats.json`、`comparison.json` 和 CLI 输出交叉核对一致，stderr 为空，未改动仓库文件。

## 并排比较架构方案

Workflow Studio 提供架构方案并排比较页，可从工作台导航中的“架构方案比较”打开，也可直接访问 `http://127.0.0.1:8766/architecture-compare`。页面从本地仓库读取方案目录；在“方案一”和“方案二”中选择两个不同方案后，点击“比较方案”，即可开始比较。也可在“方案目录”中分别点击“设为方案一”和“设为方案二”；两栏都有方案后，页面会自动比较。

结果会并排显示两个方案的名称、标识、概要和可展开的来源文件，并按主要组件、控制流程、记忆机制、工具能力四个维度对照资料；有差异的维度会高亮显示。某个维度没有可显示的资料时，页面显示“暂无资料。”，不会推测或补造数值。当前方案目录未提供统一口径的成本和延迟指标，比较结果会明确提示暂时无法进行数值比较；未记录不代表零成本或性能相同。页面另附“本地样例实测”卡片，展示仓库中固定文件整理任务的一次已记录运行，包括完成状态、正确性、耗时和调用统计；该固定样例与当前选择无关，不代表其他任务，也不按耗时判胜。样例未记录费用，卡片会明确显示“估算费用：未采集”，不会将未记录费用当作零。如需重新运行同一任务并查看新结果，请使用上文的[同一任务比较两种架构](#同一任务比较两种架构)示例。方案目录名称和概要来自根目录 README，详细说明及 Python 源文件来自各架构目录；修改这些资料后，比较页会读取更新后的内容。

从仓库根目录安装 Workflow Studio 依赖并启动本地服务：

```console
python -m pip install -r workflow_studio/requirements.txt
python -m workflow_studio serve
```

启动后按以下步骤操作：

1. 访问 `http://127.0.0.1:8766/architecture-compare`。
2. 在“方案一”和“方案二”中选择两个不同架构，或在“方案目录”中分别点击“设为方案一”和“设为方案二”。
3. 点击“比较方案”，查看主要组件、控制流程、记忆机制和工具能力。有差异的内容会高亮显示，来源文件可展开查看。
4. 勾选要纳入记录的比较维度，选择最终方案，填写决策结论和可选的补充理由，然后点击“保存决策记录”。
5. 保存成功后点击“查看决策详情”查看记录，也可访问 `http://127.0.0.1:8766/architecture-decisions` 从列表打开。

例如比较“01 状态图 Agent”和“02 Agent 交接运行时”时，可选择控制流程、工具能力两个维度，记录当前任务更适合哪种控制方式，并说明角色交接或工具调用方面的取舍。

### 预览并导出 Agent 流程图

从仓库根目录可将 Workflow Canvas 的 YAML 工作流转换为 Mermaid 流程图。省略 `--mermaid-output` 时，Mermaid 源码输出到终端标准输出；指定该参数时，源码写入指定文件且标准输出保持为空：

命令依赖 PyYAML；可使用前文安装 Workflow Studio 依赖时创建的 Python 环境运行，也可在当前环境执行 `python -m pip install -r workflow_studio/requirements.txt`。

```console
python -m agent_architecture_lab.workflow_canvas graph agent_architecture_lab/workflow_canvas/example.yaml
python -m agent_architecture_lab.workflow_canvas graph agent_architecture_lab/workflow_canvas/example.yaml --mermaid-output workflow.mmd
```

空流程会显示明确提示；连线引用了不存在的节点时，诊断会指出缺失的节点标识，便于修正 YAML 中的节点或连线配置。

### 一键验证比较页

完成依赖安装后，可运行下面的一键冒烟检查。脚本会临时启动 Workflow Studio，检查比较页入口、方案目录、四类比较数据、差异高亮和本地样例指标，结束后自动停止服务。检查过程不会调用模型或付费服务。

```console
python -m pip install playwright
python scripts/smoke_architecture_comparison.py
```

脚本需要 Python Playwright 和已准备好的 Playwright Chromium。它不会下载或更新浏览器；运行前应确保 Playwright 能在默认缓存目录或 `PLAYWRIGHT_BROWSERS_PATH` 指定的缓存目录中找到 Chromium。Windows PowerShell 使用 `py -3.12` 替换上面命令中的 `python` 即可。若报告缺少 YAML 模块，请在启动 Workflow Studio 的同一 Python 环境中执行 `python -m pip install -r workflow_studio/requirements.txt`；若报告找不到浏览器，则安装 Chromium 并确保安装、运行时使用相同的 `PLAYWRIGHT_BROWSERS_PATH`。若只想验证离线 CLI 比较，不需要 Playwright，可运行上文的 `bash scripts/smoke_architecture_comparison.sh`。

详情页可下载 Markdown；文件会保留所选方案的实际资料、比较维度及结论和补充理由，方便在浏览器外继续审阅并追溯比较依据。

详情页还提供 Markdown 评审清单的预览和下载入口。打开记录后，在“评审清单”区域选择“预览 Markdown”可在浏览器中核对清单原文；确认内容后选择“下载 Markdown”即可保存 `.md` 文件，交给评审者或纳入评审材料。清单会带上方案对比、已选方案、决策结论、补充理由和评审跟进字段，空白字段也会保留为待填写项，便于线下补充后继续跟进。

在决策详情页的“评审跟进”区域，点击“新增评审跟进”或“编辑评审跟进”，填写评审人（每行一位）、风险、负责人和截止日期，再点击“保存跟进”。结束跟进时，勾选“已完成”后仍需点击“保存跟进”；仅勾选不会保存完成状态。

返回架构决策记录列表，可通过“评审跟进筛选”选择：

- “待跟进”：尚未完成且未逾期的记录，包含未设置截止日期或尚未填写跟进信息的记录。
- “已完成”：已勾选“已完成”并保存的记录，不受截止日期影响。
- “已逾期”：尚未完成且截止日期早于浏览器本地当天日期的记录；截止日期为当天不算逾期。

运行这项冒烟检查需要 Python Playwright 和已安装的 Chromium，安装说明见前文“验证 CLI、HTTP 与真实 SVG 渲染”中的 Playwright 和 Chromium 部分。脚本不会下载浏览器。在仓库根目录运行以下命令，可验证创建决策记录、编辑和完成跟进、列表筛选，以及刷新页面和重启服务后能否重新读取已保存的跟进信息：

```console
python scripts/smoke_decision_followups.py
```

如需打印或归档决策，可在详情页打开“打印友好视图”。该视图针对纸张排版整理决策结论和比较依据，适合打印或生成便于分享的 PDF；在浏览器中按 `Ctrl+P`（macOS 按 `⌘P`）打开打印对话框，选择“另存为 PDF”并保存即可。

需要通过网页分享已保存的决策时，从比较页创建并保存记录，再在该记录的详情页选择“复制分享链接”，将链接发给评审者。评审者无需登录，打开链接即可查看只读分享页面；查看不会更改原决策记录。分享页面由同一 Workflow Studio 服务提供，使用前按上面的命令启动服务；本地运行时，评审者需要能够访问该服务地址。

## Workflow Studio

从仓库根目录启动编辑器后，打开 `http://127.0.0.1:8766/`。Workflow Studio 默认以当前目录作为工作流可读写的项目目录。文件到简报示例见 `workflow_studio/example.yaml`；如果其中包含 `prompt_model` 步骤，需要设置 `OPENAI_API_KEY`。本地步骤和下面的人工确认示例无需外部密钥。

```console
python -m pip install -r workflow_studio/requirements.txt
python -m workflow_studio serve
```

编辑器可以将工作流保存在项目目录的 `workflows/` 中。主编辑器支持 `read_file`、`offline_triage`、`write_markdown` 和 `prompt_model` 步骤；文件读写限制在所选项目目录内。`offline_triage` 不联网，`prompt_model` 使用配置的 OpenAI 兼容服务，可能产生服务费用。模型默认为 `gpt-4o-mini`；可按工作流调整模型，并通过 `OPENAI_BASE_URL` 设置兼容服务地址。

运行结束后，从运行历史打开本次运行的详情页即可按执行顺序查看节点时间线。每个节点显示开始时间、耗时、运行状态以及输入和输出摘要；展开节点可查看完整输入与输出，遇到失败或停滞时可沿时间线定位对应步骤。详情页提供“下载运行记录”JSON、“导出 Markdown”和“导出 CSV”入口。Markdown 文件汇总工作流名称、运行状态和时间，并按顺序记录各步骤的状态、时间及输出，便于离线复盘和交付；CSV 文件以每个步骤一行为主，列出可读状态、开始与结束时间、耗时及输出，便于表格筛选和处理。选择“复制输出”可复制单个节点的完整输出。节点时间线和导出文件使用执行器保存的实际运行记录，运行中和失败的节点也会保留当时已记录的信息。

#### 查看步骤用量与预计费用

画布工作流运行结束后，从运行历史打开运行详情页，在“步骤用量与费用估算”区域查看每个步骤的模型、输入与输出 Token 及预计费用。区域上方汇总本次运行的输入、输出和总 Token，以及预计费用。使用排序下拉框可按执行顺序、步骤名称、费用从高到低或 Token 从高到低排列；展开某一行的“查看用量来源与估算说明”，可查看用量来源、模型价格来源和估算说明。

服务商返回用量时，详情会标明“服务商返回”；没有服务商用量时，运行器会根据步骤的输入与输出文本估算 Token，并标明“本地文本估算”。预计费用按输入 Token 乘以输入单价、输出 Token 乘以输出单价，再除以一百万计算，单价来自 USD 模型价格目录。离线运行时若为提示步骤选择了模型，也会按文本估算用量和费用，但不会调用模型服务。旧运行记录没有用量时仍保留步骤行，并显示“未采集”。模型没有录入价格目录时，步骤费用显示“未定价”，不会计入预计费用总计；总计仅包含已采集用量且有价格目录的步骤。

要在界面中查看用量与费用，可启动 Workflow Studio，在画布中运行包含已选模型的提示步骤，然后从运行历史打开该次运行详情。要用脚本内置的本地工作流端到端验证步骤汇总、排序及详情入口，在仓库根目录运行：

```console
python3 scripts/smoke_run_cost_view.py
```

#### 并排比较两次运行

在工作台载入要检查的工作流，分别使用不同输入运行两次。页面下方的“完整运行历史”会列出最近的运行记录；在“第一次运行”和“第二次运行”中选择同一工作流的两次记录，再点击“比较所选运行”。对比页并排显示两次运行的输入、最终结果，以及每一步的输入、输出摘要、执行状态和耗时；新增、删除或结果变化的步骤会单独标出，同时显示可计算的耗时差值。也可从历史列表打开单次运行详情继续查看完整记录。

真实浏览器冒烟检查会启动 Workflow Studio，以不同工单输入执行同一工作流两次，再从工作台历史选择这两次运行并打开对比页，核对运行输入、步骤输入和输出、状态、耗时及结果变化标记；另以同名临时版本检查新增和删除步骤标记。运行环境需提供 Node.js 和 Chromium：

```console
npx --yes playwright install chromium
python3 scripts/smoke_run_compare_browser.py
```

#### 从失败步骤重新运行

画布工作流失败后，从“运行历史”打开该次运行详情，在标记为失败的步骤下点击“从此步骤重新运行”。页面会把该步骤上次实际收到的 JSON 输入填入“步骤输入（JSON）”；可直接重试，也可先修正字段（例如文件路径）再启动。新运行沿用原记录中的全部工作流输入参数，从选中的失败步骤重新执行；该步骤成功后，执行器会继续运行后续步骤。此前已完成的上游步骤沿用原结果，并在新运行时间线标为“沿用上次结果”。

每次重试都会在“运行历史”中创建独立记录，并关联原失败运行和重试步骤。原记录及其中的失败输入、错误和上游结果保持不变；新记录展示重试步骤与后续步骤的实际结果，可分别打开两条记录核对差异。无需重新填写整套工作流输入。

真实 HTTP 冒烟检查会启动 Workflow Studio 并通过实际运行入口执行失败、修正失败节点输入、从该节点重试及完成后续步骤；同时检查原工作流输入沿用、上游结果复用、重跑和后续步骤输出，以及运行历史中的新旧记录。

```console
python3 scripts/smoke_workflow_retry.py
```

#### 复制历史输入并重新运行工作流

在画布的运行历史中打开一条真实运行详情，在“复制输入并重新运行”区域检查完整输入 JSON，按需修改后点击“检查输入并重新运行”。系统会使用该记录保存的工作流版本从头执行，不必先返回画布。

此操作会创建一条独立的完整运行记录，不会覆盖或修改原运行，也不会像“从此步骤重新运行”那样复用已完成步骤的结果。新运行详情提供返回原运行的入口，方便核对输入和结果；原记录仍可从运行历史重新打开。

需要验证完整用户流程时，可运行真实服务端与 Chromium 浏览器冒烟检查：

```console
python3 scripts/smoke_copy_run_browser.py
```

检查会从一条样例历史运行打开详情，修改完整输入并创建新记录，再从新运行详情进入对比页核对两次输入和结果。运行环境需提供 Node.js 和 Chromium。

#### 为重要运行添加星标和备注

在画布工作流的运行详情页，点击“☆ 标记为星标”将运行加入重点记录；在备注框中写下中文说明，再点击“保存备注”。星标和备注会保存到运行记录中，Workflow Studio 重启后仍可查看和筛选。可以用备注记录效果较好的版本、工具调用偏差等调试发现。

回到画布的运行历史，开启“仅显示星标”即可聚焦重要样本；列表会显示备注摘要。每条记录仍可打开详情，也可直接用于现有运行对比；失败记录保留“从失败步骤重跑”入口，便于继续检查或复现问题。

可以运行精简的真实服务端冒烟检查，验证运行记录重启后的保存、历史筛选、对比入口和失败重跑：

```console
python scripts/smoke_run_notes.py
```

安装 Chromium 后，还可以运行真实浏览器烟测，检查详情页编辑、刷新后的备注恢复、历史星标筛选与摘要、运行对比和失败步骤重跑：

```console
npx --yes playwright install chromium
python scripts/smoke_run_notes_browser.py
```

#### 收藏常用工作流

先将工作流保存到当前项目。在首页“已保存的工作流”列表中选中它并点击“收藏所选工作流”；勾选“仅显示收藏”可缩小列表范围。载入工作流后，也可在编辑区点击“收藏当前工作流”，同一按钮可取消收藏。画布工作流可在画布页的已保存列表中收藏，或在保存当前画布后收藏当前工作流，也可从当前画布配置中取消收藏。

回到工作台首页的“首页收藏”区域，每个收藏项都提供“打开配置”和“直接运行”入口。打开配置后可继续编辑；直接运行会使用已保存的定义，并沿用现有执行、运行详情和结果查看流程。普通工作流与画布工作流都可以从首页启动。

收藏保存在启动 Workflow Studio 时所选项目目录的 `.workflow-studio/workflow-favorites.json`，仅记录工作流类型和名称，并关联该项目中已有的定义；普通工作流文件仍位于 `workflows/`，画布工作流文件位于 `.workflow-studio/canvas-workflows/`。默认项目目录是启动命令时的当前目录，也可用 `--directory` 选择其他项目目录。刷新页面或重启服务后，收藏状态仍会保留。

Windows 下验证刷新后的恢复时，回到首页后按 `Ctrl+R`，等待“首页收藏”重新载入；收藏项应再次显示“打开配置”和“直接运行”。关闭服务窗口后，从同一个项目目录重新执行上面的 `py -3.12 -m workflow_studio serve` 命令，收藏仍从 `.workflow-studio\workflow-favorites.json` 读取。若启动时使用过 `--directory`，刷新或重启都要继续使用同一个路径。

#### 首页恢复浏览器烟测

这项检查会启动真实 Workflow Studio 服务和 Chromium，创建临时项目，验证首页能显示已收藏工作流、可直接运行，并在刷新后恢复收藏状态。它不调用模型；成功后会把脱敏首页截图写到 `windows-home-recovery.png`。需要 Node.js 22.12 或更高版本、npm、Chromium，以及已安装 PyYAML 的 Python 3.12 环境（例如前面创建的 Workflow Studio 虚拟环境）。浏览器缓存也应放在系统临时目录。

Ubuntu 在仓库根目录设置浏览器缓存目录、安装 Chromium 及所需系统库并运行检查：

```bash
export PLAYWRIGHT_BROWSERS_PATH="${TMPDIR:-/tmp}/playwright-browsers"
npx --yes playwright install --with-deps chromium
WORKFLOW_VENV="${TMPDIR:-/tmp}/agent-architecture-lab-venv"
"$WORKFLOW_VENV/bin/python" scripts/smoke_windows_home_recovery.py --output-dir "${TMPDIR:-/tmp}/windows-home-recovery"
```

Windows PowerShell 使用同一流程：

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $env:TEMP "playwright-browsers"
npx --yes playwright install chromium
$workflowVenv = Join-Path $env:TEMP "agent-architecture-lab-venv"
& "$workflowVenv\Scripts\python.exe" scripts/smoke_windows_home_recovery.py --output-dir (Join-Path $env:TEMP "windows-home-recovery")
```

如果虚拟环境尚未安装 Workflow Studio 依赖，先按[安装并启动 Workflow Studio](#安装并启动-workflow-studio)安装；`PLAYWRIGHT_BROWSERS_PATH` 在安装和运行时必须保持相同。也可以将其设为其他临时目录并传给 Chromium 安装命令。检查通过时终端会显示截图的完整路径；省略 `--output-dir` 时，截图写入系统临时目录下的 `workflow-windows-home-recovery/`。

以下服务端/API 冒烟检查会通过真实服务验证收藏与取消收藏、读取配置、执行工作流、检查结果及重启后的收藏持久化：

```console
python scripts/smoke_workflow_favorites.py
```

安装 Chromium 后，还可运行真实浏览器冒烟检查，验证首页收藏、筛选、打开配置、直接运行，以及刷新后的收藏状态：

```console
npx --yes playwright install chromium
python scripts/smoke_workflow_favorites_browser.py
```

#### 从工作流模板开始

从编辑器首页点击“浏览画布模板”，或打开 `http://127.0.0.1:8766/canvas#starters`，即可查看支持工单分类、申请单预审分流、客户回复草稿和批量工单分类四个模板。选择模板后可预览用途、流程、所需输入和输入示例。填写副本名称并点击“创建可编辑副本”，Workflow Studio 会立即保存一份独立工作流、载入画布并填入示例输入；默认名称为“模板标题（副本）”，创建前可改名，创建后可继续编辑节点和连线。同名时不会覆盖已有工作流，需换一个名称。副本保存在当前项目目录的 `.workflow-studio/canvas-workflows/`。

这些模板均使用本地节点，无需模型密钥。修改副本后可点击“保存当前工作流”，再使用“运行工作流”交给现有画布执行器。运行详情展示节点状态、路线和输出；已保存副本也会出现在画布的工作流列表中，可供后续载入和继续编辑。

模板脚本会启动真实 Workflow Studio 和 Chromium 浏览器，验证模板预览、创建已保存副本、载入后运行示例输入并查看结果。运行此检查前需安装 Chromium：

```console
python scripts/smoke_workflow_starters.py
```

#### 保存并复用自己的工作流模板

打开 `/canvas`，完成节点、配置和连线后，在侧栏“我的工作流模板”区域填写模板名称并点击“保存当前工作流为模板”；名称留空时会使用当前工作流名称。模板会保留节点配置、连接关系和布局。在“已保存的模板”列表中选择模板，可以使用“查看”检查完整定义、填写新名称后“重命名”，或选择“删除”。

要基于模板开始新流程，选择模板并填写“副本工作流名称”，然后点击“创建副本”。画布会创建并载入一份独立的工作流，副本也会出现在“已保存的画布工作流”列表中，可继续编辑、保存和运行。修改副本不会改变原模板。

副本直接使用画布的“运行工作流”入口交给现有执行器运行，不需要导出或转换格式。运行记录会出现在画布的运行历史中，打开记录可查看各节点的输入、输出和执行状态。模板保存在当前项目目录的 `.workflow-studio/workflow-templates/`，创建的画布工作流保存在 `.workflow-studio/canvas-workflows/`。

#### 用填写表单运行工作流

在编辑器载入或保存工作流后，可为已有输入设置中文字段名称、填写提示、默认值及单选项，并在预览中检查使用者将看到的表单。保存设置后，使用“打开运行表单”进入本地填写入口；使用者只需填写业务信息并提交，应用会沿用现有工作流步骤执行，随后打开真实运行结果。表单通过原工作流输入映射，工作流 YAML 格式无需更改。

“文本整理”示例无需 API 密钥。载入示例、填写标题、选择整理方式后即可运行，输出写入项目目录并可在结果页查看。工作流文件保存在 `workflows/`，表单字段和示例素材保存在项目目录的 `.agent-lab/workflow_forms/`；重新启动 Studio 后会继续使用已保存的设置和默认值。没有配置运行表单的工作流仍可使用编辑器原有运行入口。

```console
python -m pip install -r workflow_studio/requirements.txt
python -m workflow_studio serve
```

从编辑器点击“载入文本整理示例”后，设置三项字段并保存，打开表单预览并填写标题和整理方式即可检查完整流程。也可运行真实服务端检查，验证实际输入、输出文件、运行结果页、重启后的表单设置及未配置表单的旧工作流入口：

```console
python scripts/smoke_workflow_forms.py
```

运行已保存工作流的指定步骤时，可用 `--outputs-json` 提供前序步骤的结果：

```console
./agent-lab try-step \
  --workflow workflows/step-playground-text.yaml \
  --step triage_ticket \
  --input-json '{"ticket":"发票被重复扣款了。"}' \
  --directory .
```

中间步骤试跑可复用先前完整运行的输入；试跑结果与完整工作流历史分开保存。修改过的步骤配置需先应用到工作流，再运行整个流程。运行 HTTP 与 CLI 的真实步骤试跑检查：

```console
python -m workflow_studio.step_playground_smoke
```

### 连线画布与人工确认

画布支持编辑提示、工具、路由、条件、顺序列表循环、审核、人工编辑、人工确认、文件写入和输出节点。节点位置、输入连线和配置都可以导入或导出为 YAML。人工确认节点会暂停工作流，在运行详情中展示待审核字段；审核者可以直接批准、修改后批准或拒绝。待审核运行会持久保存，刷新页面或重启 Workflow Studio 后仍可从运行列表恢复并继续处理。

#### 为画布工作流输入添加填写提示

在 `/canvas` 打开或新建工作流后，在左侧“工作流输入”区域为每个输入填写“用途说明”和“填写示例”。说明用于解释需要提供什么内容，示例展示合适的格式或取值；这两项都是可选的。保存画布工作流后，提示会与工作流一同写入 `.workflow-studio/canvas-workflows/` 下的 YAML 文件，重开时仍可继续编辑。

例如，订单分流工作流的 `amount` 输入可填写说明“填写订单金额，单位为元”，示例填写 `1280`。保存后点击“打开运行表单”，运行者会在对应输入旁看到这两项提示；提交的值仍通过原有画布执行器运行，不需要了解节点内部配置。

可用精简的真实浏览器冒烟检查验证保存、重开、表单提示展示及按示例填写后成功运行。运行环境需提供 Node.js 和 Chromium：

```console
python3 scripts/smoke_workflow_input_guide_browser.py
```

#### 为运行步骤编写操作说明

在 `/canvas` 打开工作流，选择一个节点后，可在节点配置区填写“操作说明”“准备事项”和“预期结果”。操作说明告诉运行者当前步骤要做什么；准备事项列出开始前需要的信息、材料或权限；预期结果说明完成后应得到什么。保存工作流后，这些内容会与节点配置一起保存，也会随 YAML 导入和导出。

运行工作流后，可在画布的运行历史中打开运行记录，或从运行详情入口查看本次执行。详情按实际执行顺序在对应步骤旁展示已保存的操作说明、准备事项和预期结果，便于新成员跟着当前步骤操作并核对结果。未填写的说明项不会显示。

可运行真实画布浏览器冒烟检查，验证编辑说明、保存并重新打开工作流，以及在实际运行详情中查看说明。运行环境需提供 Node.js 和 Chromium：

```console
python3 scripts/smoke_workflow_operation_guide_browser.py
```

#### 打包并分享工作流

在工作流画布中打开或编辑流程，使用“导出配置”下载可分享的 `.yaml` 文件。文件保留工作流名称、节点顺序与类型、节点配置、位置、连线和分支条件。也可以在“已保存的画布工作流”列表中选择流程，点击“导出所选配置”下载文件。

在另一项目目录启动 Workflow Studio，在画布中选择“导入文件”，选取分享的 YAML 文件；也可以在“已保存的画布工作流”区域选择“导入配置文件”。预览会显示节点画布、步骤顺序、连线和缺少的必填配置。选择节点后，可在“所选节点配置（JSON）”中调整配置并应用，再检查必填项。输入新的工作流名称并选择“创建副本并打开画布”，导入结果会保存到目标项目的 `.workflow-studio/canvas-workflows/`，并载入现有画布编辑器。检查节点、修改配置和工作流输入后，点击“运行工作流”即可使用现有执行器启动。导入会创建独立副本，不会覆盖分享文件或已有工作流；需要外部服务密钥的节点仍须在目标环境配置相应密钥。

只想在当前项目复制一份时，也可导出后在同一项目重新导入，并为副本填写新名称；修改副本不会改变原工作流。

```console
python -m workflow_studio serve --directory /path/to/another-project
```

可运行真实 Chromium 浏览器冒烟检查，验证从一个隔离项目导出配置、在另一个项目预览步骤与缺失配置、创建独立副本、编辑并由画布执行器运行。命令会输出节点数、连接数和执行结果，无需模型密钥；运行环境需提供 Chromium 和 Node.js 22 或更新版本：

```console
python3 scripts/smoke_canvas_export_import_browser.py
```

选择保存后的画布工作流位于所选项目目录的 `.workflow-studio/canvas-workflows/`。YAML 文件可以作为项目文件提交、审阅或在多个 Workflow Studio 项目间传递；需要运行提示节点的模型调用时，目标项目仍需配置对应的模型服务密钥。

“人工编辑”节点适合先让工作流生成草稿，再由使用者修改后交给下游节点。可以设置提示说明和可编辑字段；运行到节点时，Studio 保存原始字段并暂停。使用者在运行详情中对照原文修改内容，点击“继续”后，下游收到提交的新值；此前完成的步骤从检查点恢复，不会重跑。与人工确认不同，人工编辑不包含批准或拒绝流程。

免密钥通知示例位于 [`examples/human_edit_step/`](examples/human_edit_step/)。它按固定模板生成系统维护通知，等待修改维护日期，再把提交后的正文写入项目目录中的 `通知文件/系统维护通知.txt`。可以在画布中选择“打开文件”导入 `notification-workflow.yaml` 并保存；也可在 Studio 已启动时直接运行命令保存并启动示例：

```console
python examples/human_edit_step/run.py --url http://127.0.0.1:8766 --open
```

命令会在当前 Studio 项目目录保存工作流并打开运行详情。默认草稿日期是 `2026年12月12日`；在待编辑字段中将其改为 `2027年1月15日`，然后继续。继续前不会生成通知文件，继续后可在项目目录核对修改后的日期。完整浏览器操作与检查步骤见[人工编辑通知示例说明](examples/human_edit_step/README.md)。

运行真实服务端冒烟检查，验证保存重开、暂停时下游文件尚不存在、修改值写入文件且上游草稿步骤只执行一次：

```console
python scripts/smoke_human_edit_step.py
```

安装 Playwright 和 Chromium 后，可额外自动操作浏览器中的画布与运行详情：

```console
python scripts/smoke_human_edit_step.py --browser
```

条件节点可直接引用工作流输入或上游输出字段，例如 `application.amount`。首版支持相等（`equals`）、数字大于（`greater_than`）和文本包含（`contains`）。将命中路线连到 `when: true` 出口，并用 `when: default` 配置默认路线。执行时只运行选中的后续节点，运行详情显示字段值、比较规则和路线选择，其他分支标为“未执行”。条件配置和连线会随工作流保存及导入、导出。

免密钥订单金额分流示例及画布导入、运行步骤见[订单分流示例](examples/conditional_branches/README.md)。

“列表循环”节点可从文本或数组读取列表，顺序执行配置好的子流程，并汇总带原始序号的结果。运行详情会逐项显示输入、状态和输出，空列表会明确显示无待处理项。名单回执示例使用多行姓名运行真实画布执行器，也可通过现有运行表单提交多行文本，无需模型密钥。创建、保存后重新打开及运行步骤见[顺序处理名单示例](examples/list_iteration/README.md)。

运行画布与列表循环冒烟检查：

```console
python examples/list_iteration/smoke.py
```

启动真实 Workflow Studio 并检查高金额、默认路线、缺失字段、保存重开及运行详情：

```console
python scripts/smoke_conditional_branches.py
```

画布中的“人工确认文件示例”会生成本地草稿文件，在人工确认处暂停，再将批准后的内容写入最终文件。第一次运行时，草稿已写出而最终文件尚不存在；编辑待审核内容并批准后，最终文件采用批准后的值。示例只操作所选项目目录，不需要 API 密钥。节点配置和工作流格式见[画布节点说明](agent_architecture_lab/workflow_canvas/README.md)。

运行真实服务端冒烟检查：

```console
python scripts/smoke_human_approval.py
```

画布的离线支持工单示例仍可从编辑器载入；它使用 `classify_ticket` 本地工具。提示节点没有配置模型或密钥时只展示渲染后的提示，不会调用外部服务。

### 已发布工作流与 CSV 批量运行

主编辑器可将工作流发布成本地 API。为 YAML 添加 `parameters`，并用 `{{input.name}}` 引用调用方输入。调用形式、OpenAPI 地址、运行历史和确定性 curl 示例见[已发布工作流说明](agent_architecture_lab/published_workflows/README.md)。编辑器运行期间，可从仓库根目录执行：

```console
./agent-lab publish workflow workflows/release-briefing-from-project-notes --name release-briefing-api
```

在 Workflow Studio 中选择“使用 CSV 运行”可将已保存工作流应用到 CSV 每一行、映射输入列、查看运行输出、重跑选中行，并导出保留原始列和步骤输出的 CSV。离线示例工作流是 `workflows/offline-ticket-triage.yaml`，样例数据是 `workflow_studio/support-tickets.csv`。也可以从命令行运行：

```console
python -m workflow_studio run-csv \
  --workflow workflows/offline-ticket-triage.yaml \
  --csv workflow_studio/support-tickets.csv \
  --map ticket=description \
  --output batch-results.csv
```

选择“比较工作流”可用相同文本输入运行两套已保存设计。页面会显示输入映射、常规运行详情链接、最终输出、文本差异、已执行步骤及运行方提供的用量信息，也可命名并保存比较或导出 Markdown。示例为 `workflows/compare-quick-triage.yaml` 和 `workflows/compare-review-brief.yaml`。真实 HTTP 检查命令：

```console
python scripts/smoke-workflow-compare.py
```

## 检查与回放

八个离线原型的冒烟检查只需要 Python 3.12 标准库，不需要第三方包或模型密钥。`run_checks.py` 还会发现并运行 Workflow Studio 测试，因此完整检查环境需要 PyYAML；CI 全集另需 pytest。以下命令把验证虚拟环境和离线结果放在系统临时目录，不会在仓库中创建 `.venv` 或结果文件。

Ubuntu：

```bash
CHECK_VENV="${TMPDIR:-/tmp}/agent-architecture-lab-checks"
python3.12 -m venv "$CHECK_VENV"
source "$CHECK_VENV/bin/activate"
python -m pip install -r workflow_studio/requirements.txt pytest ruff==0.12.12
python -m ruff check scripts/compare_architectures.py scripts/smoke_comparison_ci_recovery.py tests/test_architecture_comparison.py
python scripts/smoke_ci_architecture_recovery.py
python scripts/smoke_comparison_ci_recovery.py
python scripts/smoke_offline_demos_recovery.py --output-dir "${TMPDIR:-/tmp}/offline-demos-recovery"
python run_checks.py
python -m pytest -q
python scripts/smoke_architecture_ci_recovery.py
ruff check .
```

Windows PowerShell：

```powershell
$checkVenv = Join-Path $env:TEMP "agent-architecture-lab-checks"
py -3.12 -m venv $checkVenv
$python = Join-Path $checkVenv "Scripts\python.exe"
& $python -m pip install -r .\workflow_studio\requirements.txt pytest ruff==0.12.12
& $python -m ruff check .\scripts\compare_architectures.py .\scripts\smoke_comparison_ci_recovery.py .\tests\test_architecture_comparison.py
& $python scripts/smoke_ci_architecture_recovery.py
& $python scripts/smoke_comparison_ci_recovery.py
& $python scripts/smoke_offline_demos_recovery.py --output-dir (Join-Path $env:TEMP "offline-demos-recovery")
& $python run_checks.py
& $python -m pytest -q
& $python scripts/smoke_architecture_ci_recovery.py
& (Join-Path $checkVenv "Scripts\ruff.exe") check .
```

PowerShell 若阻止激活脚本，可直接用 `& $python` 执行上述 pip 和 Python 命令；这里的 `$python` 指向系统临时目录中的检查虚拟环境。离线冒烟检查应显示 `Offline demos passed: 8/8` 并以退出码 `0` 结束。`run_checks.py` 会运行各原型的测试和离线示例、校验轨迹，运行共享 SDK、回放器、画布序列化及工具计划测试并统计源代码覆盖；测试总数必须不少于 200。可追加 `--traces ./traces` 保存生成的轨迹。该命令会更新[架构矩阵](docs/architecture-matrix.md)，运行前可先提交或保存已有修改。`python -m pytest -q` 运行 Workflow Studio 等服务端模块的全套测试。

`scripts/smoke_ci_architecture_recovery.py` 检查首页模板创建离线画布工作流、完成运行，以及 Workflow Studio 重启后恢复结果；它验证的是画布运行恢复，不是架构比较。`scripts/smoke_comparison_ci_recovery.py` 验证状态图与交接架构处理相同文件的比较；`scripts/smoke_architecture_ci_recovery.py` 则验证人设比较 CLI 的中文路径、模块依赖和 Mermaid 导出。三项检查用途不同，不应混为一谈。

GitHub Actions 还会执行服务端、浏览器及示例检查，包括 Workflow Studio 检查和八个离线原型的冒烟检查。

启动本地回放服务器以查看一组 JSON 轨迹：

```console
python -m replay_viewer --traces ./traces
```

打开终端输出的本地地址，或在浏览器中选择轨迹文件。查看器提供事件导航、搜索树布局、Agent 泳道和沙箱补丁差异。启动 Workflow Studio 后，也可从查看器中的入口打开编辑器。

Workflow Studio 的隔离工作流步骤检查也可单独运行：

```console
python -m workflow_studio.step_playground_smoke
```

## 可选的 OpenAI 兼容 API

`shared_sdk.openai_stdlib.OpenAIClient` 基于 `urllib`，支持非流式 Chat Completions、Responses 和函数调用。未显式传入密钥时，它从环境变量 `OPENAI_API_KEY` 读取。模型调用需要网络，且可能产生服务费用；离线示例和测试不会调用模型。当前不支持流式响应；若服务返回 token 用量会记录该值，否则可使用离线估算。

## 参考资料与适用范围

[研究来源](sources/AGENT_PROJECTS.md)记录了 27 个 GitHub 仓库的元数据快照和许可证标识。上游项目仅作为架构参考；本仓库不宣称与它们兼容，也不复制其实现。这些示例用于学习，不代表模型效果或生产隔离能力。

## 许可证

MIT，详见 [LICENSE](LICENSE)。
