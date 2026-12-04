# Reflection＋③ 版本说明

来源：从 `reflection_baseline_snapshot_v1` 原样复制（复制后 `diff -rq` 无差异），再做下列修改。原基准副本未改动；没有使用 Reflection＋①、＋② 版本的任何代码。代码由 Claude 编写，**未执行任何程序、测试、实验或 API**；检查与实验由 DS 执行。

## 定义

在原版 Reflection 系统中，只把**回复流程**替换为基准中已有的创新点③（`twostage`，原样复用）；会后仍用原版 Reflection 总结更新笔记。①②固定关闭，不整合。

每条助手回复：

`题目筛选 TASK_VIEW（公开对话，无笔记）→ 求解 SOLVE（只有逐字题目片段，无笔记/偏好，单次上限 2048）→ 锁定本次回复的答案 → 挑选相关笔记 → 改写 PRESENT（笔记 + 对话，答案只能写成 [[LOCKED]]，由代码填入）`

会后：`update_agent_notes`（原版总结提示词，输入旧笔记 + 公开对话），未改动。

| 阶段 | 能否看到笔记 |
|---|---|
| 题目筛选 | 否（只看公开对话） |
| 求解 | 否（只看题目片段） |
| 挑选笔记 | 是（全部笔记） |
| 改写 | 是（系统提示词中的全部笔记 + 对话开头挑选出的笔记） |
| 会后总结 | 旧笔记 + 公开对话；看不到 `solve_reasoning` 等内部步骤 |

- 答案只在本次回复内锁定；每个新的用户轮次重新筛选、重新求解。没有跨轮锁定、答案复核或退回基线。
- 改写 3 次都不合格时发出“求解说明 + 锁定答案”（`fallback="draft"`），这是③自己的输出，不是基线回复。
- ③开启时基线回复系统提示词不使用，由 `PRESENT` 取代（已有③的设计）。

## 已确认的决定（Anti，2026-12-04，按推荐方案）

| | 决定 |
|---|---|
| A | 冲突检查只识别 A–D 选项字母，对 MATH-Hard 数值答案不生效；锁定只靠代码填入 `[[LOCKED]]`。保持原样，列为局限 |
| B | 题目筛选能看到对话中的格式抱怨（只靠提示词剔除），摘录夹带格式要求时求解可见。保持原样，列为局限 |
| C | 对比报告中按步骤记录调用数和 `finish_reason=length` 次数（只读 `api_calls.jsonl`，不改行为、不进入模型输入） |
| D | `evidence_source = null` **只用于 ③ 专用组**（③不使用反馈证据）；baseline/full 原有配置值不变 |
| E | 新增只读脚本 `compare_five_methods.py` 生成五方法对比表 |

另按要求：保留已有③和 2048 上限；不修复截断、冲突检查、题目筛选和 fallback。

## 修改清单

| 文件 | 改动 | 用途 |
|---|---|---|
| `run_mathhard_parallel.py` | 新增 `GROUPS`（含 `reflection_plus_3: ('twostage',)`）、`METHODS`、`NO_EVIDENCE_GROUPS`；`run_group` 改用 `GROUPS`/`METHODS`，增加 `extra_config`（只能新增键）；`evidence_source` 对 ③ 专用组记 `None`；`internal_solve_max_tokens` 改为看是否开启 twostage | 新分组可运行并如实标注。baseline/full/both 的配置值（method、evidence_source、internal_solve_max_tokens）与命令行均不变 |
| `run_reflection_plus3_mathhard.py`（新） | 专用入口，没有 `--group`/`--mechanism`/`--evidence-source`；检查只开 twostage。默认 5 用户、5 个用户并行、API 并发 10。运行前核对复用的基线，不一致就停止、零请求。记录基线与本版代码哈希、相对 `副本来源记录.json` 的逐文件差异。完成后写 `comparison_vs_baseline.md/json`，含按步骤的截断计数和分母说明 | 只允许 Reflection＋③ |
| `compare_five_methods.py`（新） | 只读五个结果目录，用本版本同一套指标代码汇总；输入不一致就停止且不写文件；输出 `comparison_five.md/json` | 五方法对比 |
| `tests/verify_mathhard_parallel.py` | 新增 `test_reflection_plus3_entry_reuses_baseline_with_1_and_2_off`（假 API 全链路） | 离线检查 |
| `副本说明.md` | 开头加一段指向本说明 | 追溯 |

**未改动**：`twostage.py`、`collaborator_agent.py`、`prompts.py`、`structured.py`、`contrast.py`、`boundary.py`、`public_evidence.py`、`experiment_summary.py`、`parallel_summary.py`、`parallel_runtime.py`、`compare_runs.py`、`run_logiqa_experiment.py`。`SOURCE_MANIFEST.json` 不需要改（改动的两个 .py 不在受保护清单中）。也没有改动并发、重试、超时、JSON 解析、输出上限、thinking、模型、用户、题目、评分和失败处理。

## 截断风险（如实说明，不预测数量）

求解步骤使用与完整方法相同的 `SOLVE` 提示词、输入方式和 2048 单次上限，所以**存在相同的截断风险**：截断后末尾 JSON 缺失 → 同一输入最多重试 3 次 → 整场会话最多重试 3 次 → 仍失败则判为失败会话（“答对／计划”中算答错，并计入“未完成”）。**实际失败数量待实验确认。**原版回答不需要读取 JSON，截断只会让回复不完整，不导致会话失败。

## 指标口径

- 答对／计划：失败、未运行、未评分都算答错。
- 平均提醒次数、平均消息数：**只以完成的会话为分母**。各组完成的会话集合不同；如果＋③失败较多，这两项较低不能单独说明交互改善，须结合“未完成”和“答对／计划”解读。对比报告和五方法表中都写明了这一点。

## 已知但未处理的局限（按要求不修改）

1. 求解截断可导致会话失败（见上）。
2. 冲突检查只覆盖 A–D 字母；MATH-Hard 中改写方在其他行写出不同数值不会被拦下（决定 A）。
3. 题目筛选读取整段公开对话，格式要求只靠提示词剔除（决定 B）。
4. 锁定的答案本身可能是错的，改写阶段不能修正；`presenter_disputes` 只记录。
5. `fallback="draft"` 的回复不体现用户偏好。
6. 挑选笔记步骤只试 1 次（`COLLABORATOR_RETRIES=1`），失败即本次会话尝试失败（原有行为）。
7. 每轮调用次数多于基线（至少 4 次：筛选、求解、挑选笔记、改写），成本不可直接比较。
8. 笔记仍由原版总结生成；原版总结看不到内部求解过程，只看公开对话。
