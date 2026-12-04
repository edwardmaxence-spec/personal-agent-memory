> 当前生效版本：v2-2048。Anti已决定撤销求解8192扩额，内部求解恢复2048；不得续跑或混入旧8192结果。程序及测试仍待DS执行。

# 发给DS：部署并检查MATH-Hard并发版本

## 工作边界

你负责执行与跟进，不修改代码、①②③机制、评分或原实验输出，不显示/复制API密钥。代码由Codex编写但从未执行验证，有问题停止并反馈Anti。先读本目录《MATHHard并发版本说明.md》。不把未运行的检查称为通过。

## 1. 部署独立D盘版本

PowerShell：

```powershell
$stage = 'C:\Users\Maxence Edward\Documents\ChatGPT\rsi ai 学长\output\versions\mathhard_parallel_v2_2048'
& "$stage\部署到D盘.ps1"
```

预期建立：`D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048`，Git分支`codex/mathhard-parallel-v2-2048`，基于v4提交2ddd29d。已有目标或同名分支时停止核对，不能删除或覆盖旧目录。只部署一次。

## 2. 环境检查、离线验证

旧`D:\Research\MultiSessionCollab\.venv`曾引用已被删除的Python运行时，不要假设能用。先确认健康Python、依赖与本工作区导入路径。不更换DeepSeek模型，不为修环境改评分。需要安装/修复依赖时先说明具体方案。不要把未经验证的F:\Python311误当成已经有全套实验依赖。

环境就绪后，以实际健康虚拟环境Python替换下面变量。示例路径不是已存在的保证：

```powershell
$env:PYTHONIOENCODING = 'utf-8'
Set-Location 'D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048'
$experimentPython = 'D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048\.venv\Scripts\python.exe'
& $experimentPython -B tests\verify_mathhard_parallel.py
```

该验证使用假API并禁止网络，检查真实两组入口、math-hard任务路由、用户隔离、每用户顺序、最大并发、每场计数、数值答案、完整续跑无重复API及prepare-only无模型请求。如果报错，保留完整错误，停止，不擅自改脚本。通过前不启动全量。

原v4功能可补跑`tests/check_checkout.py`，但不反复重复已通过检查。验证后记录Git diff，提交新版本再启动真实实验（只提交本次部署新增文件，不提交.env/outputs/.venv）。源码内容哈希在新运行器自动保存，Git真实新提交也在汇报中注明；不要把原2ddd29d冒充新提交。

## 3. 准备100×20输入，不花模型API

```powershell
& $experimentPython -u run_mathhard_parallel.py --group both --users 100 --sessions 20 --user-workers 100 --api-concurrency 100 --run-name mathhard_prepare_100x20_2048_20261203 --env-file 'D:\Research\MultiSessionCollab\.env' --prepare-only
```

这步读取已有MATH-Hard的seed42、size20缓存，不调用模型。确认两组数据/用户哈希一致、实际100个用户和20道数学题、math-hard评分路由。准备目录与正式运行目录不同。它不是数学正确率测试。

若学长提供了其实际样本/用户哈希，应核对；当前代码只保证两组本地一致，不自动宣称与学长缓存完全一致。

## 4. 小规模真实通路检查

```powershell
& $experimentPython -u run_mathhard_parallel.py --group both --users 2 --sessions 2 --user-workers 2 --api-concurrency 2 --run-name mathhard_parallel_check_2x2_2048_20261203 --env-file 'D:\Research\MultiSessionCollab\.env'
```

确认数学题与数值/公式答案能完整走通、第二场有笔记、无导入/评分/格式故障，并保存该次结果。这里只检查通路，不把2题成绩当效果。若出现故障、字段错误、普遍截断或限流，先报告，不自动进入全量。

## 5. 正式全量，先基线再完整版本

学长要求100个用户可同时推进，本次运行支持100用户worker及最多100个真实API请求在途：

```powershell
& $experimentPython -u run_mathhard_parallel.py --group both --users 100 --sessions 20 --user-workers 100 --api-concurrency 100 --run-name mathhard_main_100x20_2048_20261203 --env-file 'D:\Research\MultiSessionCollab\.env'
```

合计baseline2000场＋full2000场。单用户20场严格顺序，不把同一用户20题并发。API并发上限可另设32等，100不是必须或必然更快；出现大量429/超时时停止并报告并发承载情况，不靠大量失败重试硬跑。调整并发需记录，两组应保持相同设置，不偷偷改其他参数。

程序有每组总调用和24小时墙钟上限，达到时保留检查点。若预算停止，报告pending/原因，需要继续时显式续跑，不宣称完整实验结束。

## 6. 监控与续跑

前台保持实时日志，观察`USER...START/SAVED`和`PROGRESS`。若工具转后台，继续跟进同一个进程，不重复启动。progress.json为本次启动的计数，续跑前的完成数在用户检查点和summary中。

中断后先确认旧进程已结束，再检查.run.lock与PID，不能盲目删除锁或重复开进程。安全确认后使用相同参数、同run-name加`--resume`。已保存场不重跑；尚未保存场可能重跑，原API日志保留用于成本统计。

```powershell
& $experimentPython -u run_mathhard_parallel.py --group both --users 100 --sessions 20 --user-workers 100 --api-concurrency 100 --run-name mathhard_main_100x20_2048_20261203 --env-file 'D:\Research\MultiSessionCollab\.env' --resume
```

API日志若损坏，停止报告，不自行删行。已有输出目录必须核对，不能换个名字重复付费启动来掩盖问题。

## 7. 汇报

输出根：`D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048\outputs\experiments\mathhard_main_100x20_2048_20261203`。

汇报两组计划/完成/失败/pending、两种成功率、平均纠正、平均消息、记忆更新和评分失败、429/截断数量、实际峰值并发、API调用与tokens、墙钟耗时、样本/用户/源码哈希及真实Git提交。保留完整case和机制日志，指出基线回答与完整版内部求解单次上限均为2048，但总调用数不同。

两组完成后会自动写comparison.md/json。若两组最终不完整，应标为未完成；不能只比较完成样本而隐藏失败/pending。不将累计会话工作时长当墙钟时长。不要根据当前分数自行修改代码或追加实验。
