# Anti 的 LogiQA 预实验准备

官方仓库：https://github.com/Shuhaibm/multisessioncollab

原版提交：88e1a4b3f4107230970de7bc1a4f9d3a527e8ef1。准备工作在 codex/logiqa-setup 分支，main 保留官方版本。

## 当前范围

以 Reflection Memory 为基线，先跑通 LogiQA，再分别实现三个候选机制。环境检查和离线模拟不属于正式实验结果。

本次只安装五类问答任务需要的依赖，不安装 human_eval/bigcodebench 编程任务工具；移除评测器中未使用的这两项导入。官方评测器缺少 evaluate_conversation 调度方法，增加对既有 evaluate_conversation_acc 的调用，不改 QA 评分提示词或计算口径。这属于运行修复，正式原版对照和新方法需共同使用。

## 本机命令（PowerShell，先切换到仓库目录）

```powershell
Set-Location 'D:\Research\MultiSessionCollab'
.\.venv\Scripts\python.exe preflight.py
.\.venv\Scripts\python.exe offline_check.py
```

不需要激活环境，不改变全局 Python。API Key 后续只填入本机 .env；.env.example 只是空白模板。模型准确标识、非思考参数以及用户模拟器/助教/裁判各角色配置需在首次联网前核实，不能将论文展示名直接当作 API 参数。尚未提供一键付费实验脚本，避免误启动全量。

## 从题目到结果的代码路径

1. run.py 的 load_user_profiles：载入用户和固定偏好；load_dataset 调用 LogiQA.get_dataset。
2. collaborativeagents/datasets/logiqa.py：默认读取 testset_size20_seed42.json。本机已有 20 题缓存；直接将 eval_size 改成 2 会查找另一个缓存并可能重新下载数据，首次小样本应从原 20 题中切片。
3. run.py 的 agent_with_memory 同时启用 reflection 和 proper_scaffolding；用户内多会话依次执行，初始笔记为空。
4. conversation_generator.py：模拟用户与助教交互；模拟用户掌握原始偏好并更新自己的答案草稿。
5. agents/collaborator_agent.py 的 add_scaffolding_to_conversation：额外调用模型选择相关笔记，再用于回答。完整旧笔记也可能出现在系统提示词里，不能认为模型只看到筛选后的笔记。
6. 同文件 update_agent_notes：会话结束后依据旧笔记和对话生成新笔记，带入下一会话。
7. conversation_evaluator.py：裁判将模拟用户的最终 draft_answer 与标准答案比较；run.py 汇总成功率、对话消息数、偏好纠正次数，并按用户写 JSONL。

## 三个候选改动的落点（尚未实现或验证）

| 候选机制 | 主要改动位置 | 需要额外保留的证据 |
|---|---|---|
| 对比被纠正回答、用户纠正和修订回答来提炼偏好；无有效纠正对则不更新 | conversation_generator.py 收集事件；collaborator_agent.py 更新逻辑；prompts.py 更新提示词 | 拒绝/接受证据及对应会话。用户未再次纠正不必然等于明确接受 |
| 用历史正负示例约束偏好适用边界 | 笔记的数据结构、update_agent_notes、相关提示词 | 规则、使用范围、来源、正负例和修订过程 |
| 先求解，再按偏好改写表达 | generate_collaborator_response 及新提示词 | 原始解答、表达改写和最终答案一致性；初始求解仍可能错误 |

需要分别开关并与同配置 Reflection 基线比较，不将运行修复算作创新。正式试跑前需要输出失败数量、保存配置和版本，并明确是否与学长使用相同用户、题目和各角色模型。
