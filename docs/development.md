# 开发与测试

[文档目录](README.md) · [开发入口](../AGENTS.md) · [当前验收](../TESTING.md)

## 运行环境

后端需要 Python 3.10+，仅使用标准库，依赖声明在 `pyproject.toml`。优先使用已有 `uv` 或 `.venv`。`.python-version` 使用与 `pyproject.toml` 一致的 `>=3.10` 版本约束，便于 `uv` 在不同平台选择解释器。前端是原生 HTML/CSS/JavaScript，无构建步骤；Node.js 用于前端测试，浏览器验收另需 Playwright 和 Chromium/Chrome。

启动命令、端口和环境变量统一见[启动与配置](getting-started.md#启动与配置)。密钥只展示配置状态，不输出到界面或日志。`.uv-cache` 是 Python 工具缓存，与 Semantic Scholar 数据缓存无关。

## 修改代码时

- 沿用现有模块边界和代码风格，复用模型方法、条件规范化函数和共享行渲染。增加依赖或框架应有明确的任务需要。
- 工作目录可能包含未提交的修改或目录迁移，保留与当前任务无关的用户变更。
- 用户可见行为或启动方式改变时更新对应使用文档；实现契约改变时更新 [contracts.md](contracts.md)；目录职责改变时更新 [architecture.md](architecture.md)；实际验收及迁移结果记录在 [TESTING.md](../TESTING.md)，避免多处复制同一说明。
- 新增筛选条件时同步默认值、类型校验、控件、预览和排除原因、条件摘要、保存/恢复、草稿状态、任务锁定、AI 候选、导出及任务继续。
- UI 保持深浅主题、窄屏布局、键盘访问、表格滚动和 HTML 转义。动态链接只允许有效 HTTP(S) 地址。保留工作区请求版本检查，避免过期响应恢复已切换或已删除的数据。

## 数据与测试隔离

- 数据路径见 [启动与数据说明](getting-started.md#数据保存)。其中可能有真实论文、历史和配置，开发验收使用临时数据库及导出目录，保留忽略规则。
- 只读分析用户数据库时使用 SQLite URI 的 `mode=ro`。`Store` 初始化会建表并执行兼容清理，`Service` 初始化会处理未完成任务，不将它们当作只读检查入口；具体迁移历史见[验收历史](testing-history.md)。
- 自动化测试复用 `tests_v2/support.py` 的 `Harness`、`FakeHTTP`、`Clock` 和临时目录，验证不依赖真实 Semantic Scholar 或付费 AI。真实数据修改或真实 API 验证应属于当前用户任务范围。
- 浏览器验收使用 `tests_v2/preview_server.py` 模拟服务，不对用户正在使用的实例运行验收。

## 验证命令

按影响范围先运行相关测试；涉及共享模型、工作流或存储时运行完整 Python 回归。文档等低影响修改检查内容、引用与差异即可，不必重跑应用测试。以下命令均在项目根目录执行。

```bash
# 完整 Python 单元及 HTTP 集成测试
uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v

# 示例：针对 PDF 的测试
.venv/bin/python -m unittest tests_v2.test_pdf_candidates tests_v2.test_pdf_filter -v

# 前端逻辑、主题与语法检查
node tests_v2/test_frontend.cjs
node tests_v2/test_theme.cjs
node tests_v2/test_graph.cjs
node --check static_v2/app.js
node --check static_v2/graph.js

# 补丁空白检查
git diff --check
```

需要浏览器验收时运行：

```bash
node tests_v2/test_browser.cjs --spawn
```

该命令自动启动和关闭临时模拟服务；可依次追加输出目录和 Playwright 模块路径。验收覆盖实际导入/下载、筛选与导出、历史及工作区操作，并检查桌面和 390px 布局。新增 UI 行为需验证相关交互、脚本错误、溢出及主题效果；实际覆盖和下载数量以当前用例为准。

工具不可用时说明未完成的验证，不把未运行的检查报告为通过。在 [TESTING.md](../TESTING.md) 记录实际命令、结果、测试隔离方式和相关输出位置；历史测试数量与结论不作为当前通过结果。
