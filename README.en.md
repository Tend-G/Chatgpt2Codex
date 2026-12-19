<div align="center">

<img src="browser_extension/icon.png" width="76" height="76" alt="ChatGPT2Codex">

# ChatGPT2Codex

[简体中文](README.md) · **English**

**Pick up a ChatGPT conversation in Codex and keep working in your local project.**

<img alt="Windows x64" src="https://img.shields.io/badge/Windows-x64-0078D4?style=flat-square">
<img alt="Python 3.13" src="https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square">
<img alt="PySide6" src="https://img.shields.io/badge/UI-PySide6-097767?style=flat-square">
<img alt="Desktop 0.8.0" src="https://img.shields.io/badge/desktop-0.8.0-334155?style=flat-square">
<a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-097767?style=flat-square"></a>

**[Download for Windows x64](https://github.com/Tend-G/Chatgpt2Codex/releases/download/v0.8.0/ChatGPT2Codex-0.8.0-windows-x64.zip)** · [Extension only](https://github.com/Tend-G/Chatgpt2Codex/releases/download/v0.8.0/ChatGPT2Codex-0.8.0-extension.zip) · [Release notes and checksums](https://github.com/Tend-G/Chatgpt2Codex/releases/tag/v0.8.0) · [Accounts and providers](#accounts-and-providers)

[Quick start](#quick-start) · [Import options](#import-options) · [What carries over](#what-carries-over) · [Privacy](#privacy-and-storage) · [Contributing](#contributing)

</div>

Already worked out the requirements and test cases in ChatGPT? Preview the conversation, choose a working directory, and import it as a local Codex session. You can then ask Codex to write the tests you just discussed.

![The Windows app showing four messages from a fictional bookmark manager project and an optional working directory](docs/images/preview.png)

> The desktop app and extension currently use Simplified Chinese. The steps below include the labels you will see on screen.

## Quick start

Extract the Windows x64 bundle and run `ChatGPT2Codex-0.8.0.exe`. The bundle includes **extension 0.8.0** and a sample conversation. No separate Python installation is required. If upgrading, reload the new extension. You can preview local files without an extension or Codex. Imports require local Codex with external session migration support. Configure authentication in the destination before continuing.

<details>
<summary><strong>Run from source with Git and Python 3.13</strong></summary>

Open PowerShell and run the following commands.

```powershell
git clone https://github.com/Tend-G/Chatgpt2Codex.git
cd Chatgpt2Codex
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

</details>

1. **Preview.** Drag [`examples/demo.md`](examples/demo.md) into the window. Look for four messages under **离线书签管理器** (Offline bookmark manager). Stop here to try the app without writing a Codex session.
2. **Import.** Select the conversation, click **导入到 Codex** (Import to Codex), and confirm. Choose an existing project folder or leave the field blank to give each conversation its own local directory.
3. **Resume.** Find the title in **Recent** in Codex, or copy the `codex resume` command from the results window into PowerShell. Try asking “Write tests for the three cases we agreed on.”

## Import options

| Source | Desktop control | Extension required | Attachment downloads |
| --- | --- | :---: | :---: |
| Signed-in ChatGPT account | **账号历史** (Account history) | Yes | Optional |
| Private conversation URL | **粘贴链接** (Paste link), then open in browser | Yes | No |
| Existing public share link | **粘贴链接** (Paste link), then read conversation | No | No |
| Official ChatGPT export | **打开 ZIP** (Open ZIP), no extraction needed | No | No |
| Markdown or JSON files | **MD / JSON**, or drag in multiple files | No | No |

<details>
<summary><strong>Set up account history in Edge or Chrome</strong></summary>

1. Sign in to ChatGPT in your default browser and check the active account and workspace.
2. Open `edge://extensions` or `chrome://extensions`. Enable **Developer mode**, click **Load unpacked**, and select the extracted `browser_extension` folder containing `manifest.json`. You can also open the bundled extension folder from **账号历史**. Load just one copy and keep the folder in place.
3. In **账号历史**, click **刷新列表** (Refresh). Search by title or source project, or filter by regular, archived, and project conversations.
4. Select conversations and choose **读取并下载附件** (Read and download attachments) or **仅读取文字** (Text only). Keep the new tab open. Review the message count, attachments, and any warnings before importing.

Desktop 0.8.0 uses extension 0.8.0. The list reflects what ChatGPT returns for the active workspace. Web endpoints can change or rate-limit requests. If conversations appear to be missing, compare the results with an [official ChatGPT export](https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data).

</details>

## Accounts and providers

1. Choose conversations in **账号历史** (Account history). When available, the extension sends a digest of the signed-in user and workspace. The first eight characters help you identify the source.
2. Click **选择环境** (Choose environment) to select a trusted, preconfigured Codex home or provider. The ChatGPT and Codex accounts may differ. For CC Switch, change the provider there first, then click **刷新** (Refresh) here. Check the host before importing.
3. Resume in the chosen environment. The PowerShell command temporarily sets `CODEX_HOME` and selects a provider ID. It cannot pin a key or an upstream behind a proxy. Recheck the route before sharing context with a third party. For opaque gateways use separate homes or a distinct isolation label per upstream. Labels do not enforce file permissions.

## What carries over

- **Messages.** The app imports visible user and assistant messages on the active branch, including code blocks. It reads the session back to check content, order, and working directory. Alternate branches, original timestamps, tool state, and cloud environments are omitted.
- **Files.** Account history can download images, uploads, and assistant-generated files up to 64 MB each. The app verifies the files and inserts local links. You can supply missing files manually. Inline previews depend on the Codex client.
- **Projects.** Source project names help you search and filter. The working directory controls where Codex works. Selecting a folder does not create a sidebar project.
- **Repeat imports.** By default, reuse requires matching source, destination, messages, working directory and provider. Earlier versions lack destination data and get a separate copy. You can also skip duplicates or always create a copy. New copies contain the selected source transcript only. Any subsequent Codex turns stay in the original session.

## Privacy and storage

The app parses ZIP, Markdown, and JSON files locally. Account history uses your signed-in browser to request data from ChatGPT. Private conversations need no public share link. If you choose to download files, they stay on disk even if you cancel the import.

Import uses the local Codex App Server and sends no prompt automatically. Once you resume, past messages and referenced file contents may become part of the context sent to your chosen model. Review sensitive information and instructions from other people before continuing.

| Data | Default Windows location |
| --- | --- |
| Codex sessions | `%USERPROFILE%\.codex\sessions` or `%CODEX_HOME%\sessions` |
| Downloaded files | `%LOCALAPPDATA%\ChatGPT2Codex\attachments` |
| Automatically assigned folders | `%LOCALAPPDATA%\ChatGPT2Codex\workspaces` |

Moving or deleting an attachment breaks its absolute link. See the [user guide](docs/guide.md) and [security notes](SECURITY.md) in Chinese for details.

## Contributing

Read the [development and testing guide](CONTRIBUTING.md) in Chinese. When [reporting a bug](https://github.com/Tend-G/Chatgpt2Codex/issues), use synthetic examples and include your software versions. Keep personal exports, screenshots, credentials, and raw logs private. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

ChatGPT2Codex is available under the [MIT License](LICENSE). Bundled third-party components retain their own licenses. This independent community project is unaffiliated with OpenAI.
