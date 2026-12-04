# Reflection＋① 版本说明

来源：从 `reflection_baseline_snapshot_v1` 原样复制（复制后 `diff -rq` 无差异），再做下列修改。原副本未改动。代码由 Claude 编写，**未执行任何测试、实验或 API**；检查与实验由 DS 执行。

## 定义

在原版 Reflection 系统中，只把会后偏好学习这一步替换为创新点①：
`公开对话标注 → y⁻→u→y⁺ 纠正对 / 主动声明 → ①提炼（跨题 / 只限当前题 / 证据不足）→ 跨题结论直接写入笔记`。
原 `update_agent_notes`（整段对话总结）不再调用，也不新增 Reflection 整合调用。回复时读取笔记的方式（系统提示词 + 挑选相关笔记）不变。②边界、③求解与表达分离固定关闭。

## 修改清单

| 文件 | 改动 | 与①的关系 |
|---|---|---|
| `collaborativeagents/contrast.py` | 新增 `DETAIL_INSTRUCTIONS` 和 `_audit_fields`；`infer_contrast` 增加 `detailed=False` 参数。`detailed=True` 时，提示词末尾追加"审计记录"要求：每条结论写出 `difference`，非跨题条目尽量写出 `scope`/`rule`。日志记录：已采纳结论的 `turns`/`difference`，被拒条目的 `turns` 和模型给出的 `difference/scope/rule/evidence` | 记录差异、来源、轮次、适用范围 |
| `collaborativeagents/agents/collaborator_agent.py` | 单开①的分支改为调用 `infer_contrast(..., detailed=True)` | 只影响 Reflection＋①路径 |
| `experiment_summary.py` | 单开①时统计：提炼调用次数、重试、跨题结论、拒收条目、新增笔记的会话数，以及按来源和拒收原因分类的计数 | 原统计逻辑只读完整版字段，单开①时这些指标全为 0 |
| `run_mathhard_parallel.py` | 新增 `GROUPS`/`METHODS`（含 `reflection_plus_1: ('contrast',)`）；`internal_solve_max_tokens` 改为按是否开启 twostage 判断；`run_group` 增加 `extra_config`（只能新增键，不能覆盖已有键） | 让新分组能运行并被如实标注。baseline/full 的配置值和命令行选项都没有变 |
| `run_reflection_plus1_mathhard.py`（新） | 专用入口，没有 `--group`/`--mechanism` 选项。运行前核对复用的基线（同用户、题目、模型、轮数、重试等），不一致就停止，不发送请求。记录基线代码哈希、本版代码哈希，以及相对 `副本来源记录.json` 的逐文件差异。完成后写出 `comparison_vs_baseline.md/json` | 落实决定 3、4 |
| `SOURCE_MANIFEST.json` | 为上面 4 个受清单保护的文件登记新的 SHA256 | 否则启动前的源码检查会拒绝运行 |
| `tests/test_contrast_memory.py` | 新增 5 个测试：默认路径输出不变、审计字段只进日志、字段可缺省、拒收条目保留范围、零证据不调用模型 | 离线检查 |
| `tests/verify_mathhard_parallel.py` | 新增新入口的全链路离线检查（假 API）；基线不匹配时验证零请求 | 离线检查 |

**未改动**：配对窗口、"继续推进"算作接受、每场 1 次标注加 0–1 次提炼、原话核对、局部措辞正则、跨题判定标准与"证据不足"档、结构校验与 3 次重试、零更新、逐行去重、笔记格式 `- [范围] 规则`、并发与超时、2048 输出上限、关闭 thinking、模型、用户、题目、评分，以及原 `run_mathhard_parallel.py` 的 baseline/full/both 功能。

## 行为影响（如实说明）

- ①提炼提示词多了一段审计字段要求。这段要求不改变判定规则，字段也不是必填，但**可能影响模型的判断（相当于先写出差异分析）和输出长度**。因此不能声称新版与旧的单开①在行为上完全一致。
- 完整版本（①②③）走的是 `detailed=False`，提示词和输出与原来相同。
- 与基线相比，会后更新的调用结构不同：基线每场 1 次总结；本版每场 1 次标注，加上有证据时的 1 次提炼。

## 复用基线

- 默认目录：`D:/Research/MultiSessionCollab-mathhard-parallel-v2-2048/outputs/experiments/mathhard_main5x20_dual_2048_20261203/baseline`，不重跑。
- `config.json → baseline_reference`：记录基线目录、代码哈希、运行状态、核对过的键。
- `config.json → version_vs_baseline_snapshot`：记录改动、新增、删除的文件及新旧哈希，以及基线哈希是否等于副本记录的 Python 哈希。
  - `added_files` 的预期内容是 5 个文件。本次真正新增的有 3 个：`run_reflection_plus1_mathhard.py`、`Reflection+1版本说明.md`、`DS执行指令-Reflection+1.md`。另外 2 个是从基准副本继承的：`副本来源记录.json`、`副本说明.md`。它们没有写进 `副本来源记录.json` 自己的文件清单，所以会被列为"新增"，并不是本次的改动。
  - 新版本中的 `副本说明.md` 只在开头加了一段，说明本目录已实现 Reflection＋①，并指向本说明；其余内容保留原样。原基准副本未改动。
- 对比报告中，`git_head`/`code_sha256` 不同、组名不同属于预期差异，单独列出；并发设置不同列为运行设置差异。

## 已知但未处理的问题（按要求不修改）

- `annotate` 的输入是整段对话；MATH-Hard 长解答可能触发 `input_too_long`，导致该场①更新失败（按原规则：笔记不变，记录失败）。
- 挑选相关笔记那一步失败会返回 None，引发 TypeError，再触发整场重试。
- 只认相邻四轮窗口；拒收正则只认英文；规则只做逐行去重，矛盾规则会一起累积；没有跨会话累积可信度。
