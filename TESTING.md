# Paper Atlas v2 · 验收记录

本文件记录当前实际执行的验收结果。文档拆分前的完整记录见[验收与迁移历史](docs/testing-history.md)，仅适用于记录当时的版本；历史临时产物不保证仍可访问。

使用说明见[文档目录](docs/README.md)，现行验证命令与数据隔离方式见[开发与测试](docs/development.md)。

## 2026-12-07 · 更新已导入论文数据

- `.venv/bin/python -m unittest tests_v2.test_refresh_imported -v` 的 4 项验收通过。覆盖最新论文元数据、后续引用、首末作者指标、缺失数据回退、工作区隔离、冻结快照和取消后继续。`uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 280 项回归通过，日志为 `/tmp/paper-atlas-refresh-python-final.log`。
- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 和 `git diff --check` 通过。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-refresh-browser-final /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过。验证了空工作区禁用按钮、键盘触发更新、被引量从 0 变为 1、在“搜索引用”看到新增引用及其来源、重新加载后保留结果。深色桌面及 390px 浅色截图与 15 份模拟 ZIP 存在输出目录。页面无脚本错误或横向溢出，运行日志为 `/tmp/paper-atlas-refresh-browser-final.log`。
- 测试使用 `Harness` / `FakeHTTP` 与 `preview_server.py` 的临时数据库和导出目录，未访问真实上游 API 或用户运行数据。

## 2026-11-13：模块职责与文档目录整理

- 从 `papers.py` 抽出 `filters.py`（条件规范化）和 `exports.py`（文件名、内部引用边与 CSV / JSON / ZIP 格式）；原函数及表头通过 `papers.py` 重新导出，保留既有导入入口。`storage.py` 直接使用条件模块，避免依赖导入解析及 ZIP 工具。
- 从 `workflow.Service` 抽出 `ExportFiles`，负责任务内 PDF 下载、文件校验、路径及 ZIP 原子发布；工作流继续负责名单、取消恢复与快照冻结。保留服务端导出路径入口和打包调度方法，调整两处故障注入测试的补丁目标。不增加依赖，不迁移数据库，不改写已有快照或用户文件。
- 新增 `docs/README.md` 文档目录及八份专题文档，分别维护启动与数据、操作流程、筛选、导出格式、模块结构、实现契约、开发测试和历史验收。根目录 README、AGENTS 保留快速导航与开发要求；原 TESTING 的历史验收和迁移条目逐字归档到 `docs/testing-history.md`。
- 执行 `uv run --cache-dir .uv-cache python -m unittest tests_v2.test_papers tests_v2.test_prefilter tests_v2.test_pdf_export tests_v2.test_inspection tests_v2.test_collection_state -v`，74 项通过，日志为 `/tmp/paper-atlas-structure-targeted.log`。随后执行 `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v`，276 项全部通过，日志为 `/tmp/paper-atlas-structure-python.log`。
- 当前 shell 无 `node` 命令，使用 `/Users/kerui2/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node` 执行 `tests_v2/test_frontend.cjs`、`tests_v2/test_theme.cjs`、`tests_v2/test_graph.cjs`、`--check static_v2/app.js` 和 `--check static_v2/graph.js`，全部通过。执行 `uv run --offline --cache-dir .uv-cache python app_v2.py --help`，入口正常；`git diff --check` 通过。
- 执行 `.venv/bin/python /tmp/paper-atlas-structure-verify.py`，对抽取的函数和方法进行 AST 对比（仅允许成员重命名），确认逻辑保留；检查 12 份 Markdown 的 73 个本地链接 / 锚点、代码围栏、两份 JSON 示例及历史条目完整性，全部通过。日志为 `/tmp/paper-atlas-structure-docs.log`；该一次性脚本及重构前源码副本位于系统临时目录，不作为项目依赖。
- Python 验证使用 `Harness` / `FakeHTTP`、临时数据库与导出目录，未访问真实 Semantic Scholar、PDF 来源或付费 AI，未操作用户运行数据。本次没有修改 UI，未重跑浏览器验收。
