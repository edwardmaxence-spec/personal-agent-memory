# 发给DS：Reflection＋① 检查与运行

本目录中旧的 `DS执行指令.md` 是历史文件，本次不按它操作。先读《Reflection+1版本说明.md》。

## 工作边界

- 不修改代码、提示词、评分或已有实验输出；不显示或复制 API 密钥。
- 代码未经执行验证。检查报错时保留完整输出，停止并反馈，不要自行修改。
- 不重跑 baseline；不运行 `run_mathhard_parallel.py --group full/both`（②③在本次实验中不得开启）。
- 未运行的检查不能称为通过。

## 0. 位置与环境

- 版本目录：`C:\Users\Maxence Edward\Documents\ChatGPT\rsi ai 学长\output\versions\reflection_plus1_v1`
- 可以原地运行，也可以复制到新的 D 盘目录（例如 `D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048-reflection-plus1`）。复制时：
  - 不得覆盖 `D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048`；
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
& $py -B -m unittest tests.test_contrast_memory -v
& $py -B tests\verify_mathhard_parallel.py
```

需要确认：
- 原有测试和新增的 `ReflectionPlusOneAuditTests` 全部通过；
- `test_reflection_plus1_entry_reuses_baseline_with_2_and_3_off` 通过。这一项检查：只出现标注和①提炼调用，没有原总结、②、③调用；笔记格式为 `- [范围] 规则`；日志里有来源和轮次；基线不匹配时零请求。

可选：`& $py -B tests\check_checkout.py`。任何一项失败都停止，并完整报告。

## 2. 准备检查（不调用模型）

先查看基线的 `config.json`，记下其中的 `user_indices`（应为 5 个用户）、`session_count`（20）、`max_user_workers`、`api_concurrency`。新组使用相同的并发设置：

```powershell
& $py -u run_reflection_plus1_mathhard.py --users 5 --sessions 20 --user-workers <基线max_user_workers> --api-concurrency <基线api_concurrency> --run-name mathhard_reflection_plus1_prepare_5x20_<日期> --env-file 'D:\Research\MultiSessionCollab\.env' --prepare-only
```

需要确认：
- 不报 "Reused baseline differs"；
- 输出目录的 `config.json` 中 `mechanisms = ["contrast"]`、`mechanisms_fixed_off = ["boundary","twostage"]`、`internal_solve_max_tokens = null`、`thinking = "disabled"`；
- `baseline_reference` 有内容；
- `version_vs_baseline_snapshot.changed_files` 应恰好是这 7 个文件：`SOURCE_MANIFEST.json`、`collaborativeagents/agents/collaborator_agent.py`、`collaborativeagents/contrast.py`、`experiment_summary.py`、`run_mathhard_parallel.py`、`tests/test_contrast_memory.py`、`tests/verify_mathhard_parallel.py`；`removed_files` 应为空。
- `added_files` 应恰好是下面 5 个文件，分两类核对：
  - 本次真正新增的 3 个：`run_reflection_plus1_mathhard.py`、`Reflection+1版本说明.md`、`DS执行指令-Reflection+1.md`；
  - 从基准副本继承的 2 个：`副本来源记录.json`、`副本说明.md`。它们是建立基准副本时生成的，没有写进 `副本来源记录.json` 自己的文件清单，所以会被列为"新增"，这是预期情况，不是本次的代码改动。其中 `副本说明.md` 本次只在开头加了一段说明（指向新版本说明），不影响运行。
- 源码校验逻辑本身不改动；以上只是人工核对的标准。

如果基线不匹配或者出现多余的改动文件，停止并报告。

## 3. 关于小规模真实检查

入口要求题数和用户数与复用的基线（5×20）完全一致，所以无法用 2 题做真实小规模检查：会因 `session_count` 不一致被拦下，且不发送请求。本次以第 1 步离线检查加第 2 步准备检查作为启动前的检查，不为此修改代码，也不重跑基线。如果 Anti 要求先做小规模真实检查，请先请示。

## 4. 正式运行（5 用户 × 20 题，与基线一致）

```powershell
& $py -u run_reflection_plus1_mathhard.py --users 5 --sessions 20 --user-workers <同上> --api-concurrency <同上> --run-name mathhard_reflection_plus1_5x20_<日期> --env-file 'D:\Research\MultiSessionCollab\.env'
```

- 中断后先确认进程已结束、检查 `.run.lock`，再用相同参数加 `--resume` 继续，不要换 run-name 重新启动。
- 达到预算停止时报告 pending，不宣称实验已完成。
- 大量 429、超时或截断时，停止并报告。

## 5. 汇报

输出位置：`outputs\experiments\<run-name>\reflection_plus_1\` 和 `<run-name>\comparison_vs_baseline.md/json`。

汇报内容：
- 计划、完成、失败、pending 数；两种成功率；平均纠正次数；平均消息数；笔记更新失败数和评分失败数；429 和截断数量；API 调用数和 tokens；墙钟耗时；
- `summary.json → mechanism.memory_update` 中①的计数：纠正对、声明、跨题结论、按来源和原因分类的拒收、新增笔记的会话数；
- 预期版本差异（代码哈希不同）和运行设置差异；
- 抽查若干条 `sessions[i].agent_notes` 中的 `findings` 和 `rejected_findings`，看 `difference`、`scope`、`turns` 是否合理，是否把题目内容记成了偏好；
- 说明：新提示词可能影响判断和输出长度；基线没有重跑。

不要根据分数修改代码或追加实验。
