> 当前生效版本：v2-2048。Anti已决定撤销求解8192扩额，内部求解恢复2048；不得续跑或混入旧8192结果。程序及测试仍待DS执行。

# MATH-Hard并发实验版本 v2-2048

2026-12-03，基于combined-v4 `2ddd29d`的独立源码快照。Codex只读源码、复制保留版本、编写修改，没有运行Python、Git、语法检查、测试或API。以下验证项均为待DS执行，不能报告“已通过”。

## 保存与部署

原v4及其输出未修改。当前新代码在本目录；SOURCE_MANIFEST.json保存v4源文件哈希和原提交。部署到D盘.ps1由DS执行后，建立独立Git工作区：

`D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048`，分支`codex/mathhard-parallel-v2-2048`。

部署脚本拒绝已有目标目录，不删除旧版本。源码快照不含.env、虚拟环境和旧实验输出。默认读取原`D:\Research\MultiSessionCollab\.env`，不复制密钥。

## 实现范围

| 文件 | 用途 |
|---|---|
| run_mathhard_parallel.py | MATH-Hard两组入口、每用户顺序会话、跨用户线程池、配置核对、断点续跑、运行锁、实时进度 |
| parallel_runtime.py | 线程独立的请求上下文、客户端、会话调用计数；全组请求并发上限、唯一call编号及日志写锁；检查点写入 |
| parallel_summary.py | 沿用v4指标和配对比较；读取API日志时只留统计字段，不把全量prompt/reply同时放入内存 |
| tests/verify_mathhard_parallel.py | 供DS运行的禁止联网模拟检查，包含用户隔离、顺序性、并发上限、调用数、数学答案、续跑和无API准备模式 |

除③内部求解上限按Anti决定从8192恢复2048，以及相应测试预期更新外，①②③其他逻辑、反思基线、模拟用户、评分器、数据加载器、原提示词均保留。SOURCE_MANIFEST保留原始哈希，并用approved_overrides记录这两项获准的源码差异。新入口复用v4的run_session，保留会话异常包含首次最多3次、判错不重做、记忆更新失败仍评分、评分最多3次，以及公共JSON适配。

这次没有把此前两个纠正对诊断的规则接入，也没有修第19题提取问题、答案复核、跨轮锁定或退回基线。

## 任务与评测

- 数据集标识为`math-hard`，沿用项目已有MATHHard加载器与`testset_size20_seed42.json`缓存。先单线程加载一次，再交各用户；不在线程中各自抽题。
- 默认100个用户，每人20场，共2000场/组；baseline与full各一组，`--group both`默认先完成baseline再跑full，总计划4000场。这里“全量”沿用100×20评测设置，不是把公开MATH-Hard题库所有题都做一遍。
- 两组用同一批用户、同一20题、相同顺序。每个用户独立空笔记开始，自己的20场顺序传递记忆，用户间不共享笔记。
- 评分用已有ConversationEvaluator('math-hard')与原QA判分提示，对最终模拟用户草稿评分；不改为A—D判分，不修改标准解答或正确率定义。
- ③本来就支持字符串数值/公式答案。其A—D冲突正则对非A—D答案不启用，数学解释一致性没有因此获得全面保证。SOLVE2048、其他默认额度沿用v4，复杂题仍可能截断或格式失败，需要报告。

## 并发与限制

- `--user-workers 100`：允许100个用户任务同时推进，单个用户仍只有一场在做。
- `--api-concurrency 32`默认、可显式设为100：全组最多这些真实API请求在途，不是每个用户各获得100个并发。
- 两组均显式关闭thinking，沿用模型deepseek-flash、采样及评分参数。每条API日志带user/session/phase、真实预算、finish_reason及tokens；call编号唯一，日志按完成顺序写，不保证编号排序。
- 用户会话api_calls由线程独立计数，不能用全局调用差，否则其他用户会被误计入本场。
- 429不自动重发本次请求；保留原会话异常重试规则，并根据Retry-After对后续请求共享短暂冷却。并发过大仍会造成更多限流与失败，不能保证100请求最优。
- 并发线程共享的只有配额、写锁与调度，不共享Agent、笔记或请求上下文。角色适配在所有线程开始前统一安装、全部结束后恢复。
- 总调用/墙钟预算达到上限则停止，未完成场不标成答错场并继续写错位笔记；计划口径仍覆盖未完成场，pending单列。此时先续跑完成再比较最终成绩。
- `--max-hours`默认24，按每组每次启动；max-api-calls默认每组用户数×会话数×160，续跑累计计数。

## 保存、续跑与输出

输出：`outputs/experiments/<run-name>/<baseline|full>/`。

- config.json：数据和用户哈希、源码内容哈希、原v4提交、预算、并发和每次启动记录。git_head字段使用snapshot内容哈希，不冒称新Git提交；DS检查后可另保存真实提交。
- inputs.json：题目、用户档案、任务说明，便于核对两组输入；该档案只供模拟用户，回答Agent仍由原机制取得公开信息。
- users/user_XX.json：各用户逐题完整对话、笔记、评分、失败尝试与下一题位置；每场落盘。
- api_calls.jsonl：完整调用；progress.json：实时进度；summary.json：汇总；两组结束后自动comparison.md/json。

默认新run-name，拒绝覆盖；`--resume`核对数据、用户、源码哈希和关键模型设置后，从每个用户的next_session继续。已保存场不重跑；断电时尚未落盘的场可能重跑，旧调用仍保留计费记录。

检查点优先临时文件原子替换；若卷ACL禁止替换，保留.previous恢复副本再写。读到损坏JSON时只在有.previous时恢复并明确打印；不能把损坏结果默默当新用户。API日志损坏时停止，保留并排查，不自动丢弃日志。

.run.lock阻止同组重复启动；异常强制结束留下锁时，先确认PID已退出再处理，不能直接重复开跑。暂停后可调整并发再显式resume，每次实际配置记录在invocations；正式比较尽量两组保持相同并发设置。

每15秒左右打印PROGRESS；每场打印START/SAVED。并发时session_seconds_total是各用户累积工作时长，不是实际墙钟时长。墙钟看invocation_seconds_total。

## DS检查要求

先读DS执行指令.md。先部署与确认健康环境，再运行禁止联网的verify_mathhard_parallel.py；确认用户隔离、顺序和计数无问题后，准备100×20输入，不花模型API。随后小规模真实通路检查，再按学长安排正式全量。任何代码错误先报告Anti，不由DS擅自改机制或评分。

当前所有新检查尚未执行，源代码只有人工阅读，不能承诺运行无误。原虚拟环境的Python曾指向已删除的旧运行时；不能直接假设原venv可用。先选择/修复健康Python与现有依赖，不为修环境改模型或评分。原锁定依赖文件名含logiqa，但缓存读取所用依赖相同；Python版本兼容仍需实际检查。
