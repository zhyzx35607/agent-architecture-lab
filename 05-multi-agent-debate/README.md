# 05 · Multi-Agent Debate / 多智能体辩论

A deterministic, standard-library-only prototype of adversarial proposal review and jury synthesis. The offline example concerns a community garden. It makes no network requests and requires no credentials.

这是一个仅依赖 Python 标准库的确定性多方辩论原型。离线示例讨论社区花园灌溉，不访问网络，也不需要凭证。

## Protocol / 协议

For each bounded round, multiple proposers submit claims and evidence. Every critic reviews every claim. Proposers answer objections, then jurors compare every unordered proposal pair in both presentation orders. Pairwise swap averaging cancels preference that depends only on presentation position. Scores combine preference with juror confidence and are averaged across the panel. A configurable margin and consecutive-round threshold provide early convergence. The final record retains objections, replies, round scores, and the winning claim's evidence.

每轮由多位提案者提交主张与证据，所有批评者逐一审查全部提案。提案者回应质疑后，陪审员对每组提案按两个展示顺序分别评估，并取平均以抵消单纯由位置造成的偏好。投票分数按置信度加权，再在陪审团间求均值。可配置的胜差门槛和连续稳定轮数用于早停。结果保留质疑、回应、各轮分数和胜出提案证据。

## Run / 运行

```sh
python3 demo.py
python3 demo.py --trace /tmp/debate-trace.json
python3 -m unittest discover -s tests -v
```

The trace is a JSON event sequence consumable by the repository replay viewer. Participant text and round counts are bounded. The implementation provides interfaces for deterministic participants so applications can supply their own logic without adding dependencies.

轨迹为可由仓库回放器读取的 JSON 事件序列。参与者文本和轮数均有界。实现通过确定性参与者接口允许应用注入自身逻辑，同时保持零第三方依赖。

## Files / 文件

- `debate.py` implements the debate protocol and pairwise jury scoring.
- `mock.py` defines offline deterministic garden participants.
- `tests/` covers phases, position balancing, confidence scoring, convergence, and input boundaries.
