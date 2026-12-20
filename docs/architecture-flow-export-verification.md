# 架构定义流程图导出：第三轮验证记录

验证日期：2026-12-20。以下区分本地实际执行结果、远程 CI 和无法取得的原始日志，不以其中一项替代另一项。

## 第三轮 Windows 失败与修复

失败提交为 `1955e9562b6dfde7932a406311c529442a5cdd2d`，GitHub Actions 运行编号为 `50651632394`，Windows Python 3.12 作业编号为 `156294302585`，失败步骤为“验证架构定义流程图导出”。

已取得该作业上传的 `architecture-flow-export-windows-latest-python-3.12` 工件，编号为 `17377010471`。其中 `failure.txt` 保留完整失败堆栈，`commands.json` 与 `commands/` 保留失败前全部三条子命令的参数、退出码及完整标准输出和标准错误；本地证据位于 `/data/factory-tmp/auto-20261220-architecture-definition-flow-export/round3-ci-origin/windows-artifact/`。创建干净虚拟环境、安装 `.[workflow]` 均成功，第三条 `installed-loader-probe` 返回 1，尚未进入 Mermaid 导出和浏览器渲染。关键错误为：

```text
File "<string>", line 17, in <module>
File "C:\hostedtoolcache\windows\Python\3.12.10\x64\Lib\encodings\cp1252.py", line 19, in encode
UnicodeEncodeError: 'charmap' codec can't encode characters in position 2734-2739: character maps to <undefined>
```

根因是加载器探针使用 `python -I -c`：隔离模式忽略 `PYTHONUTF8`、`PYTHONIOENCODING` 等 `PYTHON*` 环境变量，Windows 管道输出仍使用 cp1252，无法编码 `ensure_ascii=False` 的中文 JSON。修复仅在探针启动参数中显式加入 `-X utf8`，保持 `-I`、原始中文输出、严格 UTF-8 解码及非零退出码检查；不通过 ASCII 转义掩盖问题，不忽略编码错误，也不移除环境隔离。

新增回归测试实际启动同一隔离命令，在 `PYTHONUTF8=0`、`PYTHONIOENCODING=cp1252` 以及冲突 `PYTHONHOME`、`PYTHONPATH` 下，检查显式 UTF-8 选项、隔离标志、标准输出编码、用户包禁用、工作目录不进入导入路径、中文与特殊字符逐字往返及空标准错误。现有 Windows 源路径严格断言、五案例逐项核对、本地 Mermaid 渲染和 CI 双平台矩阵均保留。

**上述工件中的完整失败堆栈与子命令日志，不等同于 GitHub 的完整作业级原始日志。** 当前环境没有已认证的 GitHub API 凭据；本轮作业日志下载接口重试返回 HTTP 403（API 限流），网页要求登录后查看日志。取得授权后可补取原始作业日志：

```console
gh run view 50651632394 --repo zhyzx35607/agent-architecture-lab --job 156294302585 --log
```

原始 HTTP 响应头可能含匿名会话信息，仅保存在仓库外，不提交、不分享。

## 第二轮路径修复回顾

原提交为 `b1df3280b198b2e84027c197706cfbc2432fb335`，GitHub Actions 运行编号为 `50644893139`，Windows Python 3.12 作业编号为 `156273140204`。公开失败注解指向 `Run all prototype unit tests and offline demos` 中的 `test_documents_the_definition_and_embeds_the_existing_mermaid`：预期 `源示例：examples/客服.yaml`，实际导出使用了经过 Markdown 转义的 Windows 反斜杠。

修复在导出边界统一源路径格式：路径对象调用 `as_posix()`，字符串中的路径分隔符转换为 `/`，然后才进行 Markdown 转义。现有严格断言保持不变；新增 Windows 路径对象及反斜杠字符串回归测试。真实命令冒烟也严格比较标准化后的完整源路径，另有测试确认文件名不同仍然失败。节点、标签和连线的转义行为不变，工作流矩阵没有修改。

**原始完整失败日志尚未取得。** 作业和运行日志下载接口返回 HTTP 403（`Must have admin rights to Repository.`），当前环境没有已认证的 GitHub API 凭据；公开逐步日志端点返回 404。已保存的公开失败注解不是完整日志，不能冒充完整日志。原始 HTTP 响应头含匿名会话信息，仅保留在忽略目录，不提交、不分享。取得授权后可使用：

```console
gh run view 50644893139 --repo zhyzx35607/agent-architecture-lab --job 156273140204 --log
```

## 本地 CI 命令复核

修复后按 `.github/workflows/ci.yml` 逐项执行所有 **55 条** `run` 命令，全部返回 0；覆盖 `Run all prototype unit tests and offline demos` 及最后的流程图导出冒烟。精确命令、逐条退出码和标准输出摘要保存在 `/data/factory-tmp/auto-20261220-architecture-definition-flow-export/architecture-round2-ci-dplzsgtv/local-ci.json`。这次本地执行器使用 Linux、Python 3.12.3；它复核了 YAML 命令，但不替代 GitHub 上的 Windows Python 3.12 作业。

同一修复版本下，`python run_checks.py` 与 `python -m pytest -q` 也均通过，pytest 为 **440 passed、98 subtests passed**。上述结果只说明本地验证状态；推送后仍需检查远程 Windows 和 Ubuntu 必需作业。

## 已完成的本地真实命令冒烟

使用 Python 3.12.3、Node.js 22.23.1、npm 10.9.8、Playwright 1.66.1、Mermaid 12.4.1 和真实 Chromium 160.0.8195.19，在 16:15:19–16:18:23 UTC 执行成功：

```bash
CHROME_BIN=/root/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome \
python scripts/smoke_architecture_flow_export.py \
  --output-dir /data/factory-tmp/auto-20261220-architecture-definition-flow-export/flow-export-focused
```

该记录对应已准备好上述依赖的 Python 虚拟环境，不代表任何其他机器无需安装依赖即可运行。脚本在不继承系统包的临时虚拟环境中实际执行 `pip install -e '.[workflow]'`，从仓库之外运行安装后的 `agent-architecture export-workflow`，使用 `python -I` 调用安装后的加载器，而不是以源码导入或手工构造结果替代正式命令。11 个子进程命令全部退出 0；16 项检查全部通过；没有模型调用。

证据根目录为上述 `--output-dir`，保留 `summary.json`、`commands.json`、`installed-loader-probe.json`、`render-results.json`、`browser-errors.json` 和 `artifacts-manifest.json`。每个案例目录均保留 `source.yaml`、`loaded-workflow.json`、`workflow.mmd`、`workflow.md`、`workflow.svg`。临时安装环境已清理，证据未删除。

## 节点与连接逐项核对

以下每一项均比较加载器结果、正式命令的 Mermaid、Markdown 清单和浏览器真实渲染后的 SVG；不是只比较总数。节点检查 ID、类型和标签；连接检查起点、终点、方向、条件和输入。`未声明` 表示源定义没有该字段，不补造条件或默认输入。

### primary：客服分流

源文件：`agent_architecture_lab/workflow_canvas/example.yaml`。

| 节点 ID | 类型 | 标签 | 结果 |
| --- | --- | --- | --- |
| prepare_ticket | prompt | Prepare ticket context | 一致 |
| classify_ticket | tool | Classify request | 一致 |
| route_ticket | router | Choose queue | 一致 |
| review_triage | reviewer | Review triage | 一致 |
| triage_result | output | Triage summary | 一致 |

| 起点 → 终点 | when | input | 结果 |
| --- | --- | --- | --- |
| prepare_ticket → classify_ticket | 未声明 | text | 一致 |
| classify_ticket → route_ticket | 未声明 | triage | 一致 |
| route_ticket → review_triage | 未声明 | triage | 一致 |
| review_triage → triage_result | 未声明 | review | 一致 |

### conditional-canvas：申请金额分流

源文件：`agent_architecture_lab/workflow_canvas/conditional_branches_example.yaml`。

| 节点 ID | 类型 | 标签 | 结果 |
| --- | --- | --- | --- |
| application | tool | 准备申请信息 | 一致 |
| amount_condition | condition | 判断是否需要人工确认 | 一致 |
| review_application | approval | 高金额人工确认 | 一致 |
| standard_receipt | file_write | 生成普通申请回执 | 一致 |
| high_receipt | file_write | 生成人工确认回执 | 一致 |

| 起点 → 终点 | when | input | 结果 |
| --- | --- | --- | --- |
| application → amount_condition | 未声明 | application | 一致 |
| amount_condition → review_application | true | gate | 一致 |
| amount_condition → standard_receipt | false | gate | 一致 |
| review_application → high_receipt | 未声明 | approved | 一致 |

### conditional-orders：订单金额分流

源文件：`examples/conditional_branches/order-routing.yaml`。

| 节点 ID | 类型 | 标签 | 结果 |
| --- | --- | --- | --- |
| amount_condition | condition | 判断订单金额 | 一致 |
| detailed_order | output | 大额订单详细处理 | 一致 |
| standard_order | output | 常规订单处理 | 一致 |

| 起点 → 终点 | when | input | 结果 |
| --- | --- | --- | --- |
| amount_condition → detailed_order | true | route | 一致 |
| amount_condition → standard_order | default | route | 一致 |

### human-edit：人工编辑通知

源文件：`examples/human_edit_step/notification-workflow.yaml`。

| 节点 ID | 类型 | 标签 | 结果 |
| --- | --- | --- | --- |
| draft_notice | prompt | 生成维护通知草稿 | 一致 |
| edit_notice | human_edit | 人工编辑通知 | 一致 |
| write_notice | file_write | 写出通知文件 | 一致 |

| 起点 → 终点 | when | input | 结果 |
| --- | --- | --- | --- |
| draft_notice → edit_notice | 未声明 | content | 一致 |
| edit_notice → write_notice | 未声明 | content | 一致 |

### special-characters：特殊字符

复制申请金额分流定义，仅更改流程名、首个节点标签和首条连线条件，未改写原示例。以下以 `特殊文本` 代表实际完整字符串：

```text
中文 "引号" | 管道 \ 路径 & <tag> [方括号]
```

流程名为 `特殊字符回归：` 加上述字符串，也逐字核对通过。

| 节点 ID | 类型 | 标签 | 结果 |
| --- | --- | --- | --- |
| application | tool | 特殊文本 | 一致 |
| amount_condition | condition | 判断是否需要人工确认 | 一致 |
| review_application | approval | 高金额人工确认 | 一致 |
| standard_receipt | file_write | 生成普通申请回执 | 一致 |
| high_receipt | file_write | 生成人工确认回执 | 一致 |

| 起点 → 终点 | when | input | 结果 |
| --- | --- | --- | --- |
| application → amount_condition | 特殊文本 | application | 一致 |
| amount_condition → review_application | true | gate | 一致 |
| amount_condition → standard_receipt | false | gate | 一致 |
| review_application → high_receipt | 未声明 | approved | 一致 |

## 本地 Mermaid 渲染证据

五个案例合计 **21 个节点、16 条有向连接和 16 个实际前向箭头**，全部一致；SVG 边界有效，没有缺失节点、反向连线或额外节点。`browser-errors.json` 为 `[]`。以下为证据根目录中实际 SVG 的 SHA-256，可结合 `render-results.json` 的节点文本、连线端点和几何信息复核：

| SVG 相对路径 | 节点 / 连接 / 箭头 | SHA-256 |
| --- | --- | --- |
| primary/workflow.svg | 5 / 4 / 4 | `36f8037dd438a5f728114840d287b470d6513ca02a2d06c83fd74456a3c7d88e` |
| conditional-canvas/workflow.svg | 5 / 4 / 4 | `1566784638a70c0999a49fe6a9febb3c8f475cd3c4436a795016b1130fb2c8f2` |
| conditional-orders/workflow.svg | 3 / 2 / 2 | `78d0a732df7771dd60bc676fd771c0176b4026ebdbd0f4b20abb09bcacfd9db6` |
| human-edit/workflow.svg | 3 / 2 / 2 | `facadffec5121b759829e7916bb89632fea475a6b07778a2aa9caa61232d75b9` |
| special-characters/workflow.svg | 5 / 4 / 4 | `e3acf3dbb62d5c5824bd7746df7aa4190079508f71e34d3bc4b12b56ab1ade3e` |

SVG 是本地真实 Mermaid 渲染产物，不是手画图或仅生成源码。不同浏览器版本再次渲染时 SVG 字节可能不同，应重新记录哈希，不把本次哈希当作跨版本快照断言。
