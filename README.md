<div align="center">

<img src="browser_extension/icon.png" width="76" height="76" alt="ChatGPT2Codex">

# ChatGPT2Codex

**简体中文** · [English](README.en.md)

**把在 ChatGPT 里讨论过的方案，带到本机 Codex 里接着做。**

<img alt="Windows" src="https://img.shields.io/badge/Windows-桌面版-0078D4?style=flat-square">
<img alt="Python 3.13" src="https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square">
<img alt="PySide6" src="https://img.shields.io/badge/UI-PySide6-097767?style=flat-square">
<img alt="桌面版 0.8.0" src="https://img.shields.io/badge/desktop-0.8.0-334155?style=flat-square">
<a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-097767?style=flat-square"></a>

**[下载 Windows x64 完整包](https://github.com/Tend-G/Chatgpt2Codex/releases/download/v0.8.0/ChatGPT2Codex-0.8.0-windows-x64.zip)** · [独立扩展](https://github.com/Tend-G/Chatgpt2Codex/releases/download/v0.8.0/ChatGPT2Codex-0.8.0-extension.zip) · [发行说明与校验值](https://github.com/Tend-G/Chatgpt2Codex/releases/tag/v0.8.0) · [跨账号与服务商](#跨账号与服务商)

[快速开始](#快速开始) · [选择导入方式](#选择导入方式) · [使用手册](docs/guide.md) · [隐私与安全](SECURITY.md) · [参与开发](CONTRIBUTING.md)

</div>

在 ChatGPT 里敲定了需求、数据结构和测试用例，准备开始写代码？选中那段对话，核对消息，再导入 Codex。打开新会话，就可以沿用之前的讨论继续工作。

![Windows 桌面端预览一段包含四条消息的虚构会话，底部可选续聊工作目录](docs/images/preview.png)

> 上图使用虚构的 API 配置和仓库里的[书签管理器示例](examples/demo.md)。你可以直接用示例试跑，全程无需打开自己的聊天记录。

## 快速开始

解压 Windows x64 完整包，运行 `ChatGPT2Codex-0.8.0.exe`。包内已包含 **0.8.0 扩展**和离线示例，无需安装 Python。升级时请重新加载新版扩展。本地文件预览无需扩展。实际导入需要本机 Codex 支持外部会话迁移，续聊需在目标环境中完成认证。

<details>
<summary><strong>从源码运行（Git 和 Python 3.13）</strong></summary>

在 PowerShell 运行以下命令。虚拟环境只在当前目录生效。

```powershell
git clone https://github.com/Tend-G/Chatgpt2Codex.git
cd Chatgpt2Codex
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

</details>

1. **试读**　将 [`examples/demo.md`](examples/demo.md) 拖入窗口。预览应显示「离线书签管理器」和 4 条消息。
2. **导入**　勾选会话，点击「导入到 Codex」并确认。工作目录可以留空，程序会给每条会话分配独立目录。想在已有代码库中续聊时，选中对应文件夹即可。
3. **续聊**　在 Codex 的「最近」里查找标题，或复制结果窗口里的 `codex resume` 命令。试试问「请按我们刚才约定的三个用例，先写测试」。

只想看看界面？停在第一步即可。自行构建请参考 [Windows 打包步骤](docs/guide.md#打包-windows-版本)。

## 选择导入方式

| 你手头有什么 | 在程序里点哪里 | 需要扩展 | 可下载附件 |
| --- | --- | :---: | :---: |
| 已登录的 ChatGPT 账号，想挑几条对话 | **账号历史** → 读取并下载附件 / 仅读取文字 | 是 | 是 |
| 一条私人会话地址 | **粘贴链接** → 打开浏览器并预览 | 是 | 否 |
| 已有的公开分享链接 | **粘贴链接** → 读取会话 | 否 | 否 |
| ChatGPT 官方数据导出 ZIP | **打开 ZIP**，无需解压 | 否 | 否 |
| Markdown 或 JSON 聊天记录 | **MD / JSON**，可多选或拖入 | 否 | 否 |

<details>
<summary><strong>如何从 Edge 或 Chrome 读取账号历史？</strong></summary>

1. 在默认浏览器登录 ChatGPT，确认当前账号和工作区。
2. 打开 `edge://extensions` 或 `chrome://extensions`，开启开发者模式。选择「加载已解压的扩展程序」，选中解压后的 [`browser_extension`](browser_extension) 文件夹。也可以从「账号历史」打开内置扩展文件夹。只需加载一份，保留所选目录。
3. 回到程序打开「账号历史」。按标题或来源项目搜索，也可以筛选普通、归档和项目会话。列表显示当前工作区实际返回的记录。
4. 勾选后选择读取方式，保持新标签页打开。检查预览顶部的消息数、附件数和缺失提示，再决定是否导入。

桌面版 0.8.0 搭配扩展 0.8.0。网页接口可能变化或限流。遇到缺页或访问受限时，可用 [ChatGPT 官方导出](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data)核对。更多细节见[浏览器设置](docs/guide.md#用浏览器选择会话)。

</details>

## 跨账号与服务商

1. 在浏览器中登录来源 ChatGPT 账号，用「账号历史」读取会话。窗口显示来源摘要的前 8 位。其他入口或身份信息缺失时显示未知。
2. 在「选择环境」里选用已配置的 Codex 数据目录或服务商。浏览器和 Codex 可以登录不同账号。使用 CC Switch 时先在其中切换，回到本程序点「刷新」，核对目标后导入。
3. 在目标环境续聊。命令仅临时指定 `CODEX_HOME` 和服务商 ID，无法锁定将来的密钥或代理上游。第三方服务可能收到历史消息和附件内容。详见[目标选择与限制](docs/guide.md#目标环境与重复导入)。

## 哪些内容会保留

- **对话**　保留当前分支可见的用户与助手消息、正文和代码块。导入完成后，程序回读 Codex 会话，核对消息内容、顺序和工作目录。旧分支、原始时间戳、历史工具状态和云端环境不会还原。
- **文件**　账号历史可下载图片、上传件和助手生成的文件，单个上限 64 MB。每个文件按内容校验，消息里使用本机路径。失效的附件可以从本机补齐。文件能否内联预览取决于客户端。
- **项目**　来源项目名用于展示和筛选。选择工作目录会影响 Codex 在哪里读写文件，不会自动创建同名侧栏项目。
- **重复导入**　默认只复用同来源、同目标、同内容和工作目录的已核对会话。跨目标或旧版记录默认新建副本，也可选择跳过或始终新建。不会将旧会话的后续聊天复制到新目标。

## 数据与隐私

**预览、下载和导入发生在不同时间。** 本地 ZIP、Markdown 和 JSON 在本机解析。使用账号历史时，扩展通过已登录的浏览器向 ChatGPT 请求数据，无需创建公开分享链接。选择下载后，文件会立即保存到本机，取消导入也会保留。

导入调用本机 Codex App Server，不自动发起模型对话。开始续聊后，历史消息可能作为上下文发送给所选模型。请在确认前检查敏感信息和来自外部的指令。

| 内容 | Windows 默认位置 |
| --- | --- |
| Codex 会话 | `%USERPROFILE%\.codex\sessions`，自定义 `CODEX_HOME` 时位置会改变 |
| 下载的附件 | `%LOCALAPPDATA%\ChatGPT2Codex\attachments` |
| 自动分配的工作目录 | `%LOCALAPPDATA%\ChatGPT2Codex\workspaces` |

附件通过绝对路径引用，移动或删除文件会影响旧链接。详见[数据边界](docs/guide.md#数据边界)和[安全说明](SECURITY.md)。

## 开发与反馈

[开发与测试](CONTRIBUTING.md) · [故障排查](docs/guide.md#故障排查) · [提交问题](https://github.com/Tend-G/Chatgpt2Codex/issues)

反馈问题请使用虚构示例，避免上传导出包、聊天截图、令牌或原始日志。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。发行包中的第三方组件保留各自的许可证。ChatGPT2Codex 是独立开发的社区工具，与 OpenAI 无隶属关系。
