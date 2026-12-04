# 发给DS：Reflection＋③ 检查与运行

本目录中旧的 `DS执行指令.md` 是历史文件，本次不按它操作。先读《Reflection+3版本说明.md》。

## 工作边界

- 不修改代码、提示词、评分或已有实验输出；不显示或复制 API 密钥。
- 代码未经执行验证。检查报错时保留完整输出，停止并反馈，不要自行修改。
- 不重跑 baseline；不运行 `run_mathhard_parallel.py --group full/both`（①②在本次实验中不得开启）。
- 不提高 2048 上限，不修复截断；出现截断导致的失败照实记录。
- 未运行的检查不能称为通过。

## 0. 位置与环境

- 版本目录：`C:\Users\Maxence Edward\Documents\ChatGPT\rsi ai 学长\output\versions\reflection_plus3_v1`
- 可以原地运行，也可以复制到新的 D 盘目录（例如 `D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048-reflection-plus3`）。复制时：
  - 不得覆盖 `D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048`，也不得覆盖＋①、＋②的目录；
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
& $py -B -m unittest tests.test_twostage tests.test_solve_budget -v
& $py -B tests\verify_mathhard_parallel.py
```

需要确认：
- `test_twostage`、`test_solve_budget` 原有测试全部通过（③代码未改，应与基准一致）。
- `verify_mathhard_parallel.py` 原有检查和新增的 `test_reflection_plus3_entry_reuses_baseline_with_1_and_2_off` 通过。新增项检查：
  - 只出现题目筛选、求解、挑选笔记、改写、原版总结调用；没有标注、①、②调用，也没有基线单次回答；
  - 题目筛选和求解请求中不含笔记，求解请求中不含格式纠正原话，求解请求 `max_tokens = 2048`；改写请求中含笔记；
  - 会后笔记就是原版总结的输出，没有 `evidence`、`boundary_audit` 等字段；
  - 每条回复的 `locked_answer` 正确，`fallback` 为空；
  - 配置：`mechanisms = ["twostage"]`、`evidence_source = null`；同时原 baseline 为 `null`、full 仍为 `"public"`（原组未变）；
  - 对比报告含按步骤的截断计数和分母说明；五方法脚本输出正确的表头和说明，输入不一致时报错且不写文件；
  - 基线不匹配时零请求。

可选：`& $py -B tests\check_checkout.py`。任何一项失败都停止，并完整报告。

## 2. 准备检查（不调用模型）

```powershell
& $py -u run_reflection_plus3_mathhard.py --users 5 --sessions 20 --user-workers 5 --api-concurrency 10 --run-name mathhard_reflection_plus3_prepare_5x20_<日期> --env-file 'D:\Research\MultiSessionCollab\.env' --prepare-only
```

需要确认：
- 不报 "Reused baseline differs"；
- 输出目录 `config.json` 中：`mechanisms = ["twostage"]`、`mechanisms_fixed_off = ["contrast","boundary"]`、`evidence_source = null`、`internal_solve_max_tokens = 2048`、`default_collaborator_max_tokens = 2048`、`thinking = "disabled"`、`max_user_workers = 5`、`api_concurrency = 10`；`method` 含 "mechanism 3 only"；
- `baseline_reference` 有内容，`rerun = false`；记下基线的 `max_user_workers`、`api_concurrency`，与 5/10 不同时在汇报中注明（对比报告会自动列出）；
- `version_vs_baseline_snapshot.changed_files` 应恰好是 2 个：`run_mathhard_parallel.py`、`tests/verify_mathhard_parallel.py`；`removed_files` 为空；不应出现 `twostage.py`、`collaborator_agent.py`、`prompts.py`、`experiment_summary.py`；
- `added_files` 应恰好是 6 个：
  - 本次新增 4 个：`run_reflection_plus3_mathhard.py`、`compare_five_methods.py`、`Reflection+3版本说明.md`、`DS执行指令-Reflection+3.md`；
  - 从基准副本继承 2 个：`副本来源记录.json`、`副本说明.md`（不在 `副本来源记录.json` 自身清单中，所以列为"新增"，属预期；`副本说明.md` 只在开头加了指向说明）。

不一致就停止并报告。

## 3. 小规模真实检查

入口要求题数和用户数与复用的基线（5×20）一致，2 题小规模检查会因 `session_count` 不一致被拦下（零请求）。以第 1、2 步作为启动前检查；如果 Anti 要求先做小规模真实检查，请先请示。

## 4. 正式运行（5 用户 × 20 题）

```powershell
& $py -u run_reflection_plus3_mathhard.py --users 5 --sessions 20 --user-workers 5 --api-concurrency 10 --run-name mathhard_reflection_plus3_5x20_<日期> --env-file 'D:\Research\MultiSessionCollab\.env'
```

- 中断后先确认进程已结束、检查 `.run.lock`，再用相同参数加 `--resume` 继续，不要换 run-name 重新启动。
- 达到预算停止时报告 pending，不宣称实验已完成。
- 求解截断导致的会话失败是本次需要记录的结果，**不是停止条件**；大量 429、超时或其他传输错误时停止并报告。

## 5. 五方法对比（只读已有结果，不调用模型）

在＋③正式运行完成后执行。五个目录按实际位置填写（No Memory、＋①、＋② 的结果目录请核对后填入）：

```powershell
& $py -u compare_five_methods.py `
  --no-memory-dir '<No Memory 结果组目录>' `
  --baseline-dir 'D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048\outputs\experiments\mathhard_main5x20_dual_2048_20261203\baseline' `
  --plus1-dir '<Reflection+1 结果>\reflection_plus_1' `
  --plus2-dir '<Reflection+2 结果>\reflection_plus_2' `
  --plus3-dir 'outputs\experiments\mathhard_reflection_plus3_5x20_<日期>\reflection_plus_3' `
  --out 'outputs\experiments\mathhard_five_methods_<日期>'
```

- 脚本检查五组的分组名、机制和相同输入字段（题目、用户、模型、thinking、轮数、重试、上限等），不一致就报错，不写文件。
- 输出 `comparison_five.md/json`。表格：方法｜答对／计划｜未完成｜平均提醒次数｜平均消息数。

## 6. 汇报

输出位置：`outputs\experiments\<run-name>\reflection_plus_3\`、`<run-name>\comparison_vs_baseline.md/json`，以及五方法对比目录。

汇报内容：
- 计划、完成、失败、pending 数；两种成功率；平均提醒次数；平均消息数；笔记更新失败数和评分失败数；429 数；API 调用数和 tokens；墙钟耗时；
- `summary.json → counts.failed_session_attempts`、`mechanism.failed_attempt_causes`（失败在哪一步）、`mechanism.reply_steps`（`solve_retried`、`presentation_retried`、`fallback_draft`、`presenter_disputes`、`clarify_replies`）；
- `comparison_vs_baseline.json → collaborator_calls_by_stage`：各步骤调用数和达到上限次数，特别是 `solve`；
- 五方法表全文，并原样保留关于分母的说明：**平均提醒次数和平均消息数只以完成会话为分母；如果＋③失败较多，不能仅凭这两项较低就说交互改善**；
- 预期版本差异（代码哈希不同）和运行设置差异；
- 抽查若干条 `full_conversation_log[k].two_stage`：`task_spans` 是否只含题目、`locked_answer` 与发出回复是否一致、改写是否在其他行写了不同答案（冲突检查对数值答案不生效）、`fallback="draft"` 的回复内容；
- 说明：基线没有重跑；各组不是同时运行。

不要根据分数修改代码或追加实验。
