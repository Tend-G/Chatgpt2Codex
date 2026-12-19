# 参与开发

先用[示例会话](examples/demo.md)复现问题。报告普通故障时，说明 Windows、Python、Codex 和浏览器版本，以及使用的导入入口、预期结果和实际结果。请阅读[隐私与安全](SECURITY.md)，只提供虚构的最小复现数据。

## 在 Windows 上运行

按[快速开始](README.md#快速开始)创建虚拟环境。Python 测试使用标准库 `unittest`，扩展测试使用 Node.js 22 内置的测试工具，无需安装 npm 包。

```powershell
.\.venv\Scripts\python.exe -m unittest -v
node --test test_history.cjs
```

默认测试使用模拟数据和本机回环连接，跳过真实 Codex 迁移。需要验证迁移时，先确保本机能找到 `codex.exe`，再运行下面的可选测试。测试将用户目录和 `CODEX_HOME` 指向临时目录，使用虚构会话，不发起模型提问。

```powershell
$env:TEST_CODEX = '1'
try {
    .\.venv\Scripts\python.exe -m unittest -v test_import.CodexTests
} finally {
    Remove-Item Env:TEST_CODEX -ErrorAction SilentlyContinue
}
```

仓库提供 [Windows 测试工作流](.github/workflows/tests.yml)，可在拉取请求中运行或手动触发。打包命令见[使用手册](docs/guide.md#打包-windows-版本)。

## 代码入口

| 文件 | 职责 |
| --- | --- |
| `app.py` | PySide6 窗口、选择、预览和导入确认 |
| `archive.py`、`sources.py` | 解析导出包、Markdown、JSON 和分享内容 |
| `browser_extension/`、`private_link.py` | 浏览器读取、回环通信与校验 |
| `attachments.py` | 校验并保存附件，生成本机文件引用 |
| `targets.py` | 只读识别目标数据目录、账号特征、服务商和 CC Switch 选择 |
| `codex_bridge.py` | 临时会话转换、Codex 迁移和回读 |

## 提交前

1. 保持改动聚焦，为变化的行为添加测试。使用 UTF-8 无 BOM。
2. 执行 `git diff --cached --check` 和 `git diff --cached --stat`，逐项检查暂存内容。请勿使用真实聊天记录作为测试夹具。
3. 在 PR 中说明解决的问题、验证方法和仍未覆盖的场景。涉及文件保存、浏览器权限或网络访问时，说明范围如何变化。
