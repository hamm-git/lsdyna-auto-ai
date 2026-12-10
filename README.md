# LS-DYNA AI 仿真工作台

一个在 Windows 本机运行的仿真工作台。导入已有 LS-DYNA K 文件，用自然语言描述工况修改，检查并生成独立任务，调用本机 LS-DYNA 计算，再查看可用结果。项目还包含双试块压缩教学示例。

## 主要功能

- 选择已有 K 文件或包含相对引用文件的文件夹，检查并创建模型快照。
- 使用本机 Codex 的 ChatGPT 登录或用户自己的 OpenAI API 配置，解析已支持的关键字修改指令。
- 通过 Windows CMD 和已安装的 LS-DYNA 求解器运行任务，保存日志与结果。
- 支持任务记录、结果曲线，以及支持的实体模型的网页三维预览、位移/等效应力云图和动画；必要时可在 LS-PrePost 查看。
- 提供 MCP 环境检查入口 `python -m sim_core`，它目前只提供环境自检，不是整个工作台的 MCP 控制接口。

**重要范围：**不是所有 K 关键字、单元类型或模型修改都支持；具体取决于解析器、K 文件和求解器。网页云图目前不支持壳、梁、厚壳和删除单元等情况。计算正常结束不代表工程结果经过验证。

## 环境和安装

- Windows；Python 3.11 或更新版本。
- 自行安装 Ansys LS-DYNA 并配置有效许可证。项目不包含求解器、许可证或商业手册，也不绕过许可证。
- 安装 LS-PrePost 可用于查看完整模型及结果。部分功能依赖用户机器的安装路径及软件版本。
- 自然语言功能需要用户自行登录 Codex/ChatGPT，或配置自己的 OpenAI API 密钥和可用模型。

在 PowerShell 中进入本项目文件夹：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m tools.compression_workbench
```

浏览器会打开本地工作台。也可参考 [环境配置与 AI 指南](AI_SETUP.md)，将其内容发给自己的 AI 助手，结合机器实际情况配置。不要将许可证、API Key 或私有模型粘贴到公开对话或仓库中。

当前启动代码默认查找 Ansys 环境变量 `AWP_ROOT*` 及部分 Ansys 2024 R2 路径。SMP 单精度和 MS-MPI 启动需要对应的 LS-Run 环境脚本；其他版本、安装目录或许可方式请按 [AI_SETUP.md](AI_SETUP.md) 配置和验证。项目不会自动适配所有电脑。

## 数据与许可证

工作台在本地 `runs/` 生成任务、输入快照、日志、设置和结果；该目录被 `.gitignore` 排除。请自行确认输入数据有权使用，不要上传私人模型或求解结果。本仓库不包含开发者的飞射物、环簧算例及使用数据。

软件许可与第三方说明见 [LICENSE](LICENSE) 和 [THIRD_PARTY.md](THIRD_PARTY.md)。使用者仍需遵守 LS-DYNA、Ansys、OpenAI 及其他依赖的各自条款。
