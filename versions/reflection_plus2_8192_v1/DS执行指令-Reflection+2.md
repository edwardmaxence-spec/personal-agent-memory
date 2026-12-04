# 发给DS：Reflection＋② 检查与运行

本目录中旧的 `DS执行指令.md` 是历史文件，本次不按它操作。先读《Reflection+2版本说明.md》。

## 工作边界

- 不修改代码、提示词、评分或已有实验输出；不显示或复制 API 密钥。
- 代码未经执行验证。检查报错时保留完整输出，停止并反馈，不要自行修改。
- 不重跑 baseline；不运行 `run_mathhard_parallel.py --group full/both`（①③在本次实验中不得开启）。
- 未运行的检查不能称为通过。

## 0. 位置与环境

- 版本目录：`C:\Users\Maxence Edward\Documents\ChatGPT\rsi ai 学长\output\versions\reflection_plus2_v1`
- 可以原地运行，也可以复制到新的 D 盘目录（例如 `D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048-reflection-plus2`）。复制时：
  - 不得覆盖 `D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048`，也不得覆盖 Reflection＋① 的目录；
  - 复制后先对比文件清单。
- 如需建立 Git 记录，在新目录中单独提交，不要提交 `.env`、`outputs`、`.venv`。
- Python 使用上次已确认健康的实验虚拟环境，下文记为 `$py`。工作目录必须是本版本目录（入口会检查 `collaborativeagents` 是否从本目录导入）。
- 运行时要能读取复用的基线目录 `D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048\outputs\experiments\mathhard_main5x20_dual_2048_20261203\baseline`。

```powershell
$env:PYTHONIOENCODING = 'utf-8'
Set-Location '<本版本目录>'
$py = '<健康虚拟环境>\Scripts\python.exe'
```

## 1. 离线检查（禁止网络，假 API）

```powershell
& $py -B -m unittest tests.test_boundary -v
& $py -B tests\verify_mathhard_parallel.py
```

需要确认：
- `test_boundary` 原有测试和新增的 `ReflectionPlus2RecordTests`（5 项）全部通过。这 5 项检查：`source` 写入正反例但不出现在任何模型请求中；有无 `source` 时发给模型的请求逐字节相同；默认情况下不写 `source`；`parse_failed` 只记录、不重试、不改变结果；三类改动记录正确。
- `verify_mathhard_parallel.py` 原有检查和 `test_reflection_plus2_entry_reuses_baseline_with_1_and_3_off` 通过。这一项检查：只出现标注、②提议、②核验和原回复调用，没有原总结、①、③调用；所有请求都不含 `session_index`；第二题回复提示词含 `- [范围] 规则`，不含正反例；正反例带 `source`；基线不匹配时零请求。

可选：`& $py -B tests\check_checkout.py`。任何一项失败都停止，并完整报告。

## 2. 准备检查（不调用模型）

先查看基线的 `config.json`，记下其中的 `user_indices`（应为 5 个用户）、`session_count`（20）、`max_user_workers`、`api_concurrency`。新组使用相同的并发设置：

```powershell
& $py -u run_reflection_plus2_mathhard.py --users 5 --sessions 20 --user-workers <基线max_user_workers> --api-concurrency <基线api_concurrency> --run-name mathhard_reflection_plus2_prepare_5x20_<日期> --env-file 'D:\Research\MultiSessionCollab\.env' --prepare-only
```

需要确认：
- 不报 "Reused baseline differs"；
- 输出目录的 `config.json` 中 `mechanisms = ["boundary"]`、`mechanisms_fixed_off = ["contrast","twostage"]`、`evidence_source = "public"`、`internal_solve_max_tokens = null`、`thinking = "disabled"`；`method` 含 "mechanism 2 only"；
- `baseline_reference` 有内容，`rerun = false`；
- `version_vs_baseline_snapshot.changed_files` 应恰好是这 7 个文件：`SOURCE_MANIFEST.json`、`collaborativeagents/agents/collaborator_agent.py`、`collaborativeagents/boundary.py`、`experiment_summary.py`、`run_mathhard_parallel.py`、`tests/test_boundary.py`、`tests/verify_mathhard_parallel.py`；`removed_files` 应为空；不应出现 `contrast.py`、`twostage.py`、`prompts.py`、`public_evidence.py`。
- `added_files` 应恰好是下面 5 个文件：
  - 本次真正新增的 3 个：`run_reflection_plus2_mathhard.py`、`Reflection+2版本说明.md`、`DS执行指令-Reflection+2.md`；
  - 从基准副本继承的 2 个：`副本来源记录.json`、`副本说明.md`（它们不在 `副本来源记录.json` 自己的清单中，所以被列为"新增"，属于预期；`副本说明.md` 本次只在开头加了一段指向说明）。

如果基线不匹配或者出现多余的改动文件，停止并报告。

## 3. 关于小规模真实检查

入口要求题数和用户数与复用的基线（5×20）完全一致，无法用 2 题做真实小规模检查（会因 `session_count` 不一致被拦下，且不发送请求）。本次以第 1 步离线检查加第 2 步准备检查作为启动前的检查。如果 Anti 要求先做小规模真实检查，请先请示。

## 4. 正式运行（5 用户 × 20 题，与基线一致）

```powershell
& $py -u run_reflection_plus2_mathhard.py --users 5 --sessions 20 --user-workers <同上> --api-concurrency <同上> --run-name mathhard_reflection_plus2_5x20_<日期> --env-file 'D:\Research\MultiSessionCollab\.env'
```

- 中断后先确认进程已结束、检查 `.run.lock`，再用相同参数加 `--resume` 继续，不要换 run-name 重新启动。
- 达到预算停止时报告 pending，不宣称实验已完成。
- 大量 429、超时或截断时，停止并报告。

## 5. 汇报

输出位置：`outputs\experiments\<run-name>\reflection_plus_2\` 和 `<run-name>\comparison_vs_baseline.md/json`。

汇报内容：
- 计划、完成、失败、pending 数；两种成功率；平均纠正次数；平均消息数；笔记更新失败数和评分失败数；429 和截断数量；API 调用数和 tokens；墙钟耗时；
- `summary.json → mechanism.memory_update`（纠正对、声明数）、`boundary_audit_status`，以及 `mechanism.boundary_alone` 的全部计数，特别是 `parse_failed_propose`、`parse_failed_check`（非零时说明这些是格式读不出、不是核验不通过）、三类改动、`unused_statements`；
- 最终存下的规则数（`stored_rules_at_end`）；
- 预期版本差异（代码哈希不同）和运行设置差异；
- 抽查若干条 `sessions[i].agent_notes.boundary_audit`：
  - 通过的规则：正反例摘录是否真的体现规则所说的差别，范围是否过宽，是否把题目内容记成了偏好；
  - 失败的核验：看 `verdict` 中哪一项不过（当前正反例、历史正例、历史反例）；
  - 用正反例的 `source.session_index` 和 `turns` 回到 `users\user_XX.json` 核对原回复；
- 说明：基线没有重跑；笔记长度与基线不可比；主动声明未使用。

不要根据分数修改代码或追加实验。
