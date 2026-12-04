# Reflection＋② 版本说明

来源：从 `reflection_baseline_snapshot_v1` 原样复制（复制后 `diff -rq` 无差异），再做下列修改。原基准副本未改动；没有使用 Reflection＋① 版本的任何代码。代码由 Claude 编写，**未执行任何测试、实验或 API**；检查与实验由 DS 执行。

## 定义

在原版 Reflection 系统中，只把会后偏好学习这一步替换为基准中已有的创新点②（单开 `boundary` 分支）：

`公开对话标注 → y⁻→u→y⁺ 纠正对 → ②提议规则（PROPOSE_RULES）→ 代码核对摘录是原文 → 独立核验（CHECK_BOUNDARY）：排除当前反例、允许当前正例、与全部历史正例兼容、修改旧规则时仍排除该规则的历史反例 → 全部通过才写入规则和证据`

- 原 `update_agent_notes`（整段对话总结）不再调用，也不新增 Reflection 整合调用（决定 A）。
- 回复时读取笔记的方式（系统提示词 + 挑选相关笔记）不变；只显示 `- [范围] 规则`，正反例只在更新时使用。
- ①提炼（`infer_contrast`）、③求解与表达分离（`twostage`）固定关闭。
- 纠正对识别（`public_evidence`）是 ①② 共用的证据层，不属于①；本版使用它，但不调用①的提炼。
- 证据只来自公开对话（`public`），不读取模拟用户的隐藏偏好，不接入此前诊断用的项目符号程序核验。

## 已确认的决定（Anti，2026-12-04，全部按推荐方案）

| | 决定 |
|---|---|
| A | ②替换 Reflection 会后总结；没有合格纠正对的会话笔记不变 |
| B | 主动声明不使用（判断适用范围是①的职责），只计数 `unused_statements` |
| C | 提议步骤不提供历史正反例；历史证据只在核验时约束候选规则 |
| D | ②的 JSON 读取保持原样（不重试、不去代码块标记）；只新增 `parse_failed` 记录 |
| E | 摘录体现不出差别时核验仍可能放行，本次不修 |
| F | 只复查目标规则的历史反例，保持原样 |
| G | ②的笔记长度是含正反例的 JSON，不能与基线文字笔记直接比较；在对比报告中注明 |

## 修改清单

| 文件 | 改动 | 用途 |
|---|---|---|
| `collaborativeagents/boundary.py` | 新增 `_ask_recorded`（请求与解析和 `_ask` 完全相同，另返回是否解析失败），`_ask` 改为调用它并只取结果；新增 `_change_kind`；`update_boundaries` 增加 `source=None` 参数。核验通过的正反例在 `source` 非空时多存 `source`；审计记录多出 `parse_stage`/`parse_failed`，核验通过的多出 `change`（`new_rule`/`revised_rule`/`evidence_attached`），核验失败的多出两项历史条数 | 来源可追溯；区分“格式读不出”与“核验不通过” |
| `collaborativeagents/agents/collaborator_agent.py` | 仅单开②分支：把 `{session_index, evidence_source}` 作为 `source` 传入 | 同上 |
| `experiment_summary.py` | 新增 `boundary_alone` 计数（只在单开②的结果中出现）：会话数、笔记有变化的会话数、未使用声明数、进入②的纠正对数、核验次数、通过/失败/无候选/结构或摘录不合格、两类 `parse_failed`、三类改动、核对的历史正反例总条数 | 汇总②的内部过程 |
| `run_mathhard_parallel.py` | 新增 `GROUPS`/`METHODS`（含 `reflection_plus_2: ('boundary',)`）；`internal_solve_max_tokens` 改为看是否开启 twostage；`run_group` 增加 `extra_config`（只能新增键） | 新分组能运行并被如实标注；baseline/full/both 的配置值与命令行不变 |
| `run_reflection_plus2_mathhard.py`（新） | 专用入口，没有 `--group`/`--mechanism`/`--evidence-source`；强制 public。运行前核对复用的基线，不一致就停止、零请求。记录基线与本版代码哈希、相对 `副本来源记录.json` 的逐文件差异、记录字段说明。完成后写 `comparison_vs_baseline.md/json` | 只允许 Reflection＋② |
| `SOURCE_MANIFEST.json` | `approved_overrides` 登记 4 个受保护文件的新 SHA256 | 否则启动前源码检查会拒绝运行 |
| `tests/test_boundary.py` | 新增 `ReflectionPlus2RecordTests`（5 项） | 离线检查 |
| `tests/verify_mathhard_parallel.py` | 新增新入口全链路离线检查（假 API） | 离线检查 |
| `副本说明.md` | 开头加一段指向本说明 | 追溯 |

## 新增字段不会进入任何模型提示词（逐条核对）

- 发给模型的内容只由以下函数挑选字段构造：`_aliases`（id/scope/rule）、`_positive_history`、`_negative_history`（固定字段列表）、`render_rules`（只有规则行）、`PROPOSE_RULES` 的输入（legacy/rules/pair/scope_basis）、`CHECK_BOUNDARY` 的输入（proposal/pair/previous_rule/scope_basis/历史正反例）。`source` 不在其中任何一个列表里。
- 发给模型的输入字典，键和顺序都与原来相同，所以提示词逐字节不变。
- 单开②时原总结（会读整段笔记）不调用，③关闭；笔记在 `CollaboratorAgent.__init__` 中先经 `render_rules` 渲染再进系统提示词和挑选笔记步骤。
- 审计字段（`parse_failed`、`change` 等）只写入结果记录，不回传给模型。
- 测试：`test_source_is_stored_but_never_sent_to_a_model`、`test_model_inputs_are_byte_identical_with_and_without_source`，以及全链路检查中“所有请求均不含 `session_index`”。

## `parse_failed` 的含义

只做记录。模型回复不能被 `json.loads` 读成一个 JSON 对象时为 `true`（包括被 ```json 包裹的情况）。处理方式与原来完全相同：提议步骤记为 `invalid_proposals`，核验步骤记为 `failed_boundary_check`（verdict 为 `{}`），规则不变、不重试、不判会话失败。

## 未改动

纠正对识别窗口与接受信号、标注提示词与 3 次重试、②的提议/核验提示词、摘录原文核对、通过条件、历史正反例范围、`_commit` 的合并逻辑、笔记渲染格式、回复提示词、挑选笔记步骤、并发、重试、超时、JSON 解析、2048 输出上限、关闭 thinking、模型、用户、题目、评分、失败处理，以及 `run_mathhard_parallel.py` 原有 baseline/full/both 功能。完整版本的提示词和判定也未改变（只是其审计记录同样多出上述记录字段）。

## 行为影响（如实说明）

- 与基线相比，会后更新的调用结构不同：基线每场 1 次总结；本版每场 1 次标注，每个纠正对 1 次提议，每个合格提议 1 次核验。
- 没有纠正对的会话零更新；从不纠正的用户，笔记可能一直为空。
- 与以前单开②相比，提示词和判定逐字节相同；只多了记录字段。

## 已知但未处理的局限（按要求不修改）

1. ②的提议与核验使用 `boundary._ask`：不重试，不去代码块标记；读不出的回复静默变为“不更新”（现可通过 `parse_failed` 统计）。完整版本 5×20 实验中未出现。
2. `_ask` 不截断输入；历史证据越积越多，核验输入变长，而核验输出要逐条列出每个历史 id，受 2048 输出上限约束，可能被截断而读不出。
3. 提议步骤看不到历史正反例，历史证据只在核验时把关（决定 C）。
4. 历史正反例只以摘录 + 纠正原话/反馈的形式交给核验器，不是完整回复。
5. 只复查目标规则的历史反例；新规则或其他规则的旧反例不复查（决定 F）。
6. 摘录体现不出规则所说的差别时，核验器仍可能放行（决定 E，此前已观察到）。
7. 单开②没有①的适用范围判断，范围由②自定，`scope_basis` 为空；主动声明不使用（决定 B）。
8. 只认相邻四轮窗口；“继续推进”是弱接受信号；语义判断全靠模型，代码只核对引用是原文和结构完整。
9. 标注输入是整段对话；MATH-Hard 长解答可能 `input_too_long`，该场笔记更新失败（按原规则：笔记不变，记录失败，照常评分）。
10. 挑选相关笔记那一步全部失败时返回 None，会引发 TypeError 并触发整场重试（原有行为）。
11. 规则没有删除操作；相互矛盾的规则只能靠核验阻止，无法事后清理。
12. 笔记长度类指标（如 `notes_before_chars`）与基线不可比（决定 G）。
