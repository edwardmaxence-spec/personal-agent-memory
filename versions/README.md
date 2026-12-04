# MultiSessionCollab：Reflection偏好记忆实验代码

本目录汇集已保留的独立代码版本，供在VS Code查看及上传GitHub。每个子目录为独立源码快照，原目录未修改。

| 文件夹 | 版本 |
|---|---|
| `reflection_baseline_snapshot_v1` | Reflection 2048基线 |
| `mathhard_no_memory_v1` | No Memory 2048实际运行源码 |
| `reflection_plus1_v1` | Reflection＋① 2048 |
| `reflection_plus2_v1` | Reflection＋② 2048 |
| `reflection_plus3_v1` | Reflection＋③ solve2048 |
| `mathhard_parallel_v2_2048` | 完整方法及Reflection原运行工作区 2048 |
| `mathhard_no_memory_8192_v1` | No Memory 8192 |
| `reflection_baseline_8192_v1` | Reflection 8192 |
| `reflection_plus1_8192_v1` | Reflection＋① 8192 |
| `reflection_plus2_8192_v1` | Reflection＋② 8192 |
| `reflection_plus3_8192_v1` | Reflection＋③ solve8192 |

代码位置：每个版本的`collaborativeagents/`是智能体与机制实现；`run_*.py`是运行入口；版本说明和DS执行说明记录改动。

注意：
- 导出未包含API密钥、虚拟环境、Git元数据、旧运行日志、锁文件或实验outputs目录。
- 保留源项目LICENSE及依赖文件；各版本单独安装/运行，不能将不同版本的模块混用。
- 源码逐文件SHA256见EXPORT_MANIFEST.json，与对应来源字节一致。导出包不是原仓库Git历史的替代。
- 部分历史说明与部署脚本保留原本绝对路径；上传后按实际环境配置路径，不应自动执行旧指令。
- 8192版本：No Memory/Reflection/＋①/＋②是助教与记忆调用8192；＋③只内部solve8192，其他助教调用2048。
- 模拟用户和评分器保持原1024；模型deepseek-flash，thinking显式disabled。
- 这些源码中保留的数据集缓存/用户档案来自原项目；没有导出本地生成的对话和API响应日志。

尚未创建Git仓库或上传GitHub。可从VS Code源代码管理初始化，再选择自己的目标仓库及可见性。
