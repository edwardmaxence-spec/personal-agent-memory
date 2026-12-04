# 发给DS：Reflection＋③内部求解8192预算诊断

本文件优先于本目录所有旧DS指令。Anti已授权：检查通过后运行同一批5用户×20题，无需再次询问。Codex只编辑文件，未执行Python、测试或API。

## 独立版本与范围

C盘源：C:/Users/Maxence Edward/Documents/ChatGPT/rsi ai 学长/output/versions/reflection_plus3_8192_v1

建议独立D盘目录：D:/Research/MultiSessionCollab-mathhard-reflection-plus3-8192-v1

原2048版和结果不得覆盖或续写。请复制本目录到全新的D盘目录，逐文件核对本包预算变更记录.json。若目标已存在先检查，不覆盖。旧BUILD_MANIFEST文件仅为继承历史记录，新版本相对2048版的准确信息看预算变更记录.json和SOURCE_MANIFEST.json。

唯一研究运行参数改变：SOLVE_MAX_TOKENS由2048变成8192。TASK_VIEW、PRESENT、选笔记、会后Reflection、模拟用户、评分仍2048。输入截断函数已经按实际求解预算预留输出空间；未改上下文总长16384。未改提示词、JSON协议、重试、锁定、fallback、评分。仅开启twostage，contrast/boundary关闭。thinking显式disabled。

## 先检查

1. 使用已健康的D:/Research/envs/mathhard-py312/Scripts/python.exe；若不存在，先报告/核实可复用环境，不修改系统Python。
2. 工作目录必须为新8192版本。检查源码、来源记录、清单，原2048目录不动。检查本包全部Python语法，执行无网络假API检查：
   - python -B -m unittest tests.test_twostage tests.test_solve_budget -v
   - python -B tests/verify_mathhard_parallel.py
   预算相关测试预期已同步为8192和非求解2048，未改变测试要验证的机制。检查失败停止并报告，不自行修代码。
3. 下方准备命令不调用模型。确认same samples/profiles哈希、5用户×20题、5workers、API上限10、default_collaborator_max_tokens=2048、internal_solve_max_tokens=8192、budget_diagnostic.equal_budget_comparison=false、thinking=disabled、mechanisms=[twostage]。源码哈希和组名不得冒充旧版本；group仍reflection_plus_3，以目录和预算字段区分批次。
4. 版本差异应对应预算变更记录.json，不再使用旧③指令的changed_files=2标准。SOURCE_MANIFEST仅更新twostage.py和test_solve_budget.py的许可哈希，其他保护文件原值不变。
5. 参考基线与原③2048结果均只读。核实没有同批次进程、输出和锁，避免重复启动。所有输出使用新run-name。禁止打印、复制或提交密钥。

## 命令（PowerShell，DS按实际新部署目录执行）

~~~powershell
Set-Location -LiteralPath 'D:\Research\MultiSessionCollab-mathhard-reflection-plus3-8192-v1'
$env:PYTHONIOENCODING = 'utf-8'
$py = 'D:\Research\envs\mathhard-py312\Scripts\python.exe'
& $py -u .\run_reflection_plus3_mathhard.py --users 5 --sessions 20 --user-workers 5 --api-concurrency 10 --run-name mathhard_reflection_plus3_8192_prepare_5x20_20261204 --env-file 'D:\Research\MultiSessionCollab\.env' --prepare-only
~~~

以上检查通过后正式运行一次：

~~~powershell
& $py -u .\run_reflection_plus3_mathhard.py --users 5 --sessions 20 --user-workers 5 --api-concurrency 10 --run-name mathhard_reflection_plus3_8192_5x20_20261204 --env-file 'D:\Research\MultiSessionCollab\.env'
~~~

准备目录与正式目录不同。别用旧2048 run-name或--resume。持续跟进已启动进程，不重复启动。仍有截断或solve失败时如实计入，不提高额度或改变重试。大量连接/限流错误时保留结果并报告。

## 完成后：重点比较③2048与③8192

~~~powershell
& $py -u .\compare_solve_budget.py --old-dir 'D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048-reflection-plus3\outputs\experiments\mathhard_reflection_plus3_5x20_20261204\reflection_plus_3' --new-dir '.\outputs\experiments\mathhard_reflection_plus3_8192_5x20_20261204\reflection_plus_3' --out '.\outputs\experiments\mathhard_reflection_plus3_8192_5x20_20261204\budget_comparison'
~~~

该报告只读新旧结果。若找不到旧目录先查实际位置，不拿其他批次代替。原五方法2048表保留，不把8192覆盖为同名③成绩。若额外生成带8192的五方法表，方法明确标“Reflection＋③（solve8192预算诊断）”，注明其他组预算不同。默认只需上面的两预算比较及自动生成的与Reflection参考比较。

汇报：方法｜答对／计划｜未完成｜平均提醒次数｜平均消息数；两种成功率、各步骤截断尤其solve次数、全部失败原因、求解输出最大长度/是否仍length、重试/fallback、笔记更新/评分失败、API调用、tokens、墙钟。原2048结果为71/100、22未完成；引用原文件核对，不硬编码成新成绩。完成集合不同，平均提醒/消息不代表同一批完成会话。

这是预算诊断，不是相同预算的主实验。对No Memory、Reflection、＋①、＋②的提升不能全部归因于③。不要修复其他机制或追加运行。记录实际Git提交（若新建独立Git记录，不提交输出/密钥）。
