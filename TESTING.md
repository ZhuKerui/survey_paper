# Paper Atlas v3 · 验收记录

本文件记录当前实际执行的验收结果。文档拆分前的完整记录见[验收与迁移历史](docs/testing-history.md)，仅适用于记录当时的版本；历史临时产物不保证仍可访问。

使用说明见[文档目录](docs/README.md)，现行验证命令与数据隔离方式见[开发与测试](docs/development.md)。

## 2026-12-12 · 系统文献回顾与导出合并页面

使用项目 Python 3.12.13、临时目录中的 Node.js 22.24.0 和 Playwright Chromium。Python 复用 `tests_v2/support.py` 的模拟服务，浏览器使用 `tests_v2/preview_server.py` 启动独立实例。所有任务使用临时数据库、临时导出目录和模拟上游、PDF 及 Codex 响应，未访问用户实例或调用付费服务。

```bash
export PATH=/tmp/paper-atlas-prefilter-scope.fAkWSt/node-runtime/node_modules/node/bin:$PATH
out=/tmp/paper-atlas-review.hnVGal
pw=/tmp/paper-atlas-import-progress.t23xPU/browser-tools/package
TMPDIR=/dev/shm .venv/bin/python -m unittest tests_v2.test_selection tests_v2.test_inspection tests_v2.test_extraction -q
TMPDIR=/dev/shm .venv/bin/python -m unittest tests_v2.test_review_export -v
TMPDIR=/dev/shm uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v
node --check static_v2/app.js
node --check static_v2/graph.js
node --check tests_v2/test_browser.cjs
node tests_v2/test_frontend.cjs
node tests_v2/test_theme.cjs
node tests_v2/test_graph.cjs
TMPDIR=/dev/shm node tests_v2/test_browser.cjs --spawn "$out/browser" "$pw"
git diff --check
```

- 查验及回顾专项 30 项、回顾打包专项 4 项、完整回归 309 项全部通过。覆盖直接回顾与查验回顾、多个完成任务、部分失败、设置或论文变化、跨工作区隔离、导出中断与最终快照复用。日志为 `$out/selected.log`、`$out/review.log` 和 `$out/python.log`。
- 语法、前端、主题、引用图和浏览器验收通过。验证三页键盘导航、三个折叠模块、全局设置、回顾匹配提示、查验历史、刷新、深浅主题和 390px 布局。日志为 `$out/node.log`、`$out/browser.log`，截图、16 份 ZIP 和独立回顾 JSON 位于 `$out/browser/`。
- 使用 `.venv/bin/python - "$out/browser"` 内联脚本校验全部 ZIP 的清单和引用边。匹配的 `seeds-only.zip` 与 `graph-inspected.zip` 各包含一份回顾汇总，后者与单独下载的 17 篇论文 JSON 逐字节相同，其他 14 份 ZIP 没有附加回顾。72 个本地文档链接与锚点及补丁空白检查通过。文件校验结果为 `$out/files.log`。

## 2026-12-12 · v3 待筛选范围、具名评分和导出与回顾名单

本次使用 Python 3.12.13、Node.js 22.24.0 和 Playwright Chromium。Python 使用 `tests_v2/support.py` 中的模拟客户端与临时工作区，浏览器由 `tests_v2/preview_server.py` 启动隔离实例。任务使用临时 SQLite、导出目录、模拟论文查询与 AI、PDF、Codex 响应。没有连接日常使用的实例或真实上游服务，没有删除或迁移用户数据。

```bash
export PATH=/tmp/paper-atlas-prefilter-scope.fAkWSt/node-runtime/node_modules/node/bin:$PATH
out=/tmp/paper-atlas-v3.1RIY9n
pw=/tmp/paper-atlas-import-progress.t23xPU/browser-tools/package
TMPDIR=/dev/shm .venv/bin/python -m unittest tests_v2.test_selection -v
TMPDIR=/dev/shm uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v
node --check static_v2/app.js
node --check static_v2/graph.js
node --check tests_v2/test_browser.cjs
node tests_v2/test_frontend.cjs
node tests_v2/test_theme.cjs
node tests_v2/test_graph.cjs
TMPDIR=/dev/shm node tests_v2/test_browser.cjs --spawn "$out/browser" "$pw"
git diff --check
```

- 范围专项 6 项、完整回归 305 项全部通过。覆盖两种待筛选范围和去重、无筛选、规则及 AI 名单、强制包含、严格阈值、同名任务、继续早期任务、跨工作区拒绝、冻结后删除评分历史、补图及回顾。完整日志为 `$out/python.log`。
- 前端、主题、图逻辑和三项语法检查全部通过，日志为 `$out/node.log`。
- 浏览器验收通过，覆盖两组折叠模块和键盘切换、必填题目、切换同名任务、工作区恢复、规则查验、直接回顾及复用快照、深浅主题和 390px 窄屏。日志为 `$out/browser.log`，截图、16 份 ZIP 和抽取 JSON 位于 `$out/browser/`。
- 另用 `.venv/bin/python - "$out/browser"` 内联脚本检查全部 ZIP、抽取 JSON 和 73 个本地文档链接及锚点。三份清单的顺序一致，引用边两端都在名单中。强制纳入的导入论文保留 100%、0% 和未评分空值，关联回顾与 ZIP 的 17 篇论文顺序、评分、筛选题目和任务 ID 一致。结果为 `$out/files.log`。补丁空白检查通过。

## 2026-12-12 · 预筛选的发现范围

- `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 299 项通过。新增用例覆盖来源与引用方向的交集、组外验证和保存、AI 名单、续跑冻结范围、查验和直接导出。使用 `Harness`、模拟 API、临时数据库与导出目录。日志位于 `/tmp/paper-atlas-prefilter-scope.fAkWSt/python.log`。
- 使用临时目录中的 Node.js 22.24.0 运行 `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js` 和 `node --check tests_v2/test_browser.cjs`，均通过。日志位于 `/tmp/paper-atlas-prefilter-scope.fAkWSt/frontend.log`。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-prefilter-scope.fAkWSt/browser /tmp/paper-atlas-import-progress.t23xPU/browser-tools/package` 通过。覆盖预筛选直接应用来源及方向、即时排除原因、刷新恢复和实际 AI 候选。使用 `preview_server.py` 模拟 API、临时数据库与导出目录。截图、16 份 ZIP 和抽取 JSON 位于指定输出目录，日志位于 `/tmp/paper-atlas-prefilter-scope.fAkWSt/browser.log`。
- 通过 `node -`、Playwright 和 `tests_v2/preview_server.py` 检查 390px 深浅主题，确认键盘选择更新草稿、页面无横向溢出与脚本错误。使用模拟服务和临时工作区，日志位于 `/tmp/paper-atlas-prefilter-scope.fAkWSt/scope-themes.log`，截图位于同目录下的 `browser/`。
- `git diff --check` 通过。

## 2026-12-08 · Linux 系统文献回顾的 Codex 沙箱

- `PYTHONPATH="$PWD" .venv/bin/python -u /tmp/paper-atlas-codex-linux.ZtTMzx/extract-probe.py` 通过。使用真实 Codex CLI 0.174.0、Poppler 和临时 PDF，模型请求由本地模拟服务处理。原权限配置在 `/tmp` 中因目录权限无法创建会话。修复后读到了论文和说明 PDF 的正文与页面，目录外同级文件、写入与联网均受限，并成功读取抽取 JSON。日志位于 `/tmp/paper-atlas-codex-linux.ZtTMzx/extract-probe.log`，复现记录位于同目录的 `call.log` 和 `cli2.log`。
- `uv run --cache-dir .uv-cache python -m unittest tests_v2.test_extraction tests_v2.test_http -v` 的 42 项通过，`uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 298 项通过，`git diff --check` 通过。测试使用 `Harness`、模拟 API、临时数据库与导出目录。日志位于 `/tmp/paper-atlas-codex-linux.ZtTMzx/targeted.log` 和 `/tmp/paper-atlas-codex-linux.ZtTMzx/python.log`。
- `PYTHONPATH="$PWD" .venv/bin/python -u /tmp/paper-atlas-codex-linux.ZtTMzx/check-task.py` 通过。以 SQLite URI `mode=ro` 核对已取消的报告任务，34 篇记录为抽取失败，448 份任务 PDF 的大小与 SHA-256 均匹配。日志位于 `/tmp/paper-atlas-codex-linux.ZtTMzx/readonly.log`。真实任务仅作只读核对。

## 2026-12-08 · 批量导入进度

- `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 297 项通过。新增覆盖批次保存后的计数、批次失败后从已保存进度继续、重复导入行、未匹配行和作者查询阶段。日志位于 `/tmp/paper-atlas-import-progress.t23xPU/python.log`。
- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 均通过。日志位于 `/tmp/paper-atlas-import-progress.t23xPU/frontend.log`。
- 用 `.venv/bin/python -` 和 `Harness` 只读加载 `papers_meta_new.csv`，模拟 448 条元数据和首末作者查询，确认每批 50 条推进，进入作者阶段时已保存 448/448 条。阶段和计数日志位于 `/tmp/paper-atlas-import-progress.t23xPU/csv.log`。
- `node /tmp/paper-atlas-import-progress.t23xPU/browser-progress.cjs` 通过。使用模拟延时观察到补齐论文信息时保存 50/53 篇，查询作者被引量时保存 53/53 篇，随后正常完成。390px 深浅主题均无页面横向溢出或脚本错误。截图及 `browser-progress.log` 位于同一临时目录。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-import-progress.t23xPU/browser-final /tmp/paper-atlas-import-progress.t23xPU/browser-tools/package` 通过。首次运行发现任务卡片尚未渲染时的进度刷新错误，修复后重跑无脚本错误。截图、16 份模拟 ZIP、抽取 JSON 和 `browser-final.log` 位于该临时目录。最终 `git diff --check` 通过。
- 验收使用 `Harness`、`FakeHTTP` 和 `preview_server.py` 的模拟 API、临时数据库及导出目录。CSV 仅用于读取，验收未访问真实 API 或运行中的工作台。

## 2026-12-08 · uv 解释器配置

- 在 Linux x86_64 上执行 `uv sync`，成功使用已有的 CPython 3.12.13 创建 `.venv`。`uv sync --locked`、`uv run --cache-dir .uv-cache python app_v2.py --help` 和 `git diff --check` 均通过。首次同步日志位于 `/tmp/paper-atlas-uv-sync.keruiz2.log`。
- `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 296 项通过。测试使用 `Harness`、模拟 API、临时数据库及导出目录。日志位于 `/tmp/paper-atlas-uv-python.keruiz2.log`。

## 2026-12-08 · 独立的扩充论文范围页面

- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 和 `git diff --check` 通过，日志位于 `/tmp/paper-atlas-expansion-page-js.log`。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-expansion-page-verified /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过。覆盖四个页面的顺序、子模块独立折叠及表单保留、键盘访问、历史地址和查验页快捷入口。另在 390px 浅色主题检查了折叠状态和阈值控件。截图和模拟下载位于命令指定的输出目录，日志位于 `/tmp/paper-atlas-expansion-page-verified.log` 与 `/tmp/paper-atlas-expansion-page-light.log`。
- `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 296 项通过，日志位于 `/tmp/paper-atlas-expansion-page-python.log`。验收使用 `Harness` 和 `preview_server.py` 的模拟 API、临时数据库及导出目录。

## 2026-12-08 · 仅导入论文的查验与系统文献回顾

- `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 296 项通过，日志位于 `/tmp/paper-atlas-review-scope-python-final.log`。覆盖仅导入范围忽略已有发现和筛选条件、严格分页保留引用数据缺失的导入论文、续跑使用原名单，以及筛选范围使用服务端已保存条件。
- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 和 `git diff --check` 通过。日志位于 `/tmp/paper-atlas-review-scope-js.log`。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-review-scope-browser-verified /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过。验证导入后直接补图和抽取、同工作区已有 AI 评分及未应用草稿时仍可按导入范围查验、两种范围切换、键盘操作、深浅主题和 390px 布局。截图、16 份 ZIP 和抽取 JSON 位于命令指定的输出目录，日志位于 `/tmp/paper-atlas-review-scope-browser-verified.log`。
- `python3 /tmp/paper-atlas-review-scope-check-archives.py /tmp/paper-atlas-review-scope-browser-verified` 通过，核对 ZIP 完整性、三份论文清单的顺序和引用边范围，以及查验导出与抽取汇总的论文顺序。日志位于 `/tmp/paper-atlas-review-scope-archives.log`。
- 验收使用 `Harness`、`FakeHTTP` 和 `preview_server.py` 的临时数据库与导出目录，模拟 Semantic Scholar、PDF 下载、AI 筛选及 Codex 抽取。

## 2026-12-07 · BibTeX 检索与 ZIP 导出

- `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 293 项通过。覆盖按标题导入、候选确认、双向引用及分页恢复、保留已有条目、查验快照冻结、重复引用键与空 `.bib`。日志位于 `/tmp/paper-atlas-bibtex.WdX4vJ/python-final.log`。
- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 和 `git diff --check` 通过。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-bibtex.WdX4vJ/browser-final /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过。使用 `zipfile` 检查全部 16 份下载的 ZIP，确认 `papers.bib` 的条目与最终名单及顺序一致。浏览器日志和 ZIP 对照记录分别位于 `/tmp/paper-atlas-bibtex.WdX4vJ/browser-final.log`、`/tmp/paper-atlas-bibtex.WdX4vJ/archive-check.log`。
- 另用 `Harness` 验证按标题导入和引用发现的论文可进入同一个 `papers.bib`，被排除的论文不进入汇总，关联 ZIP 打包时未重新查询上游。日志位于 `/tmp/paper-atlas-bibtex.WdX4vJ/discovery-export.log`。各项验收使用模拟 API、临时数据库和导出目录。

## 2026-12-07 · 文献抽取权限与失败重试

- `.venv/bin/python -m unittest tests_v2.test_extraction tests_v2.test_http -v` 的 41 项通过，覆盖有效 JSON 错误回复、历史状态纠正及只重试失败论文。完整回归 `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 292 项通过。日志为 `/tmp/paper-atlas-extraction-recovery-targeted.log` 和 `/tmp/paper-atlas-extraction-recovery-python.log`。
- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、前端语法检查及 `git diff --check` 通过。`node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-extraction-recovery-browser /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过，日志位于 `/tmp/paper-atlas-extraction-recovery-browser.log`。
- 在系统临时目录和 `/tmp` 下用真实 Codex CLI 的 `sandbox` 和 `debug prompt-input` 验证目录权限。两类准备文件均可读，目录外同级文件和写入仍受限制。日志位于 `/tmp/paper-atlas-extraction-recovery-sandbox.log`。
- 通过 SQLite URI `mode=ro` 核对报告的任务。重新生成的汇总将 87 条错误回复归为抽取失败，另有 6 篇下载失败和 511 篇有抽取回复。未改写原记录，也未重新调用模型。只读核对日志位于 `/tmp/paper-atlas-extraction-recovery-readonly.log`。其它回归使用临时数据库、模拟上游和模拟 Codex。

## 2026-12-07 · 上传系统文献回顾任务说明

- `.venv/bin/python -m unittest tests_v2.test_extraction tests_v2.test_workspaces -v` 的 14 项相关测试通过，覆盖文件格式和大小校验、带图表的 PDF 页面准备、重启后保留原说明及删除工作区时清理文件。日志位于 `/tmp/paper-atlas-instruction-upload-targeted.log`。
- `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 290 项回归通过，日志位于 `/tmp/paper-atlas-instruction-upload-python.log`。`node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 和 `git diff --check` 通过。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-instruction-upload-browser /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过。上传了 57,615 字节的 Markdown 说明，验证文件名、抽取结果和重新加载。深色桌面、390px 浅色截图、16 份 ZIP 与 1 份 JSON 位于输出目录，日志位于 `/tmp/paper-atlas-instruction-upload-browser.log`。
- 另用含图表的 PDF 通过 HTTP 上传，验证原始字节、中文文件名和 SHA-256。真实 Poppler 生成说明及论文各自的正文和页面 PNG，模拟 Codex CLI 从临时目录读取并返回 JSON。日志位于 `/tmp/paper-atlas-instruction-upload-pdf.log`。验收使用临时数据库与任务目录，未调用真实模型。

## 2026-12-07 · 系统文献回顾

- `.venv/bin/python -m unittest tests_v2.test_extraction -v` 的 5 项相关测试通过。覆盖查验名单冻结、PDF 下载失败、无效 JSON、并行篇数、取消与手动继续、工作区隔离及任务文件清理。完整回归 `uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 287 项通过，日志位于 `/tmp/paper-atlas-extraction-python.log`。
- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 和 `git diff --check` 通过。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-extraction-browser /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过。覆盖键盘导航、默认值、手动参数、直接使用查验结果、下载和重新加载。深色桌面、390px 浅色截图、16 份模拟 ZIP 与 1 份 JSON 位于输出目录，日志位于 `/tmp/paper-atlas-extraction-browser.log`。JSON 包含 17 篇论文，其中 2 篇抽取成功、15 篇无 PDF 候选。
- 使用临时数据库、任务目录、模拟上游及模拟 Codex。另用真实 Poppler 和模拟 CLI 验证 PDF 文本、页面 PNG 与 JSON 回传，日志位于 `/tmp/paper-atlas-extraction-cli-smoke.log`。本机 Codex CLI 的 ChatGPT 登录检查通过，未发起真实模型请求。

## 2026-12-07 · 严格分页查验跳过无有效引用数据的论文

- `.venv/bin/python -m unittest tests_v2.test_inspection tests_v2.test_api tests_v2.test_collection_state tests_v2.test_refresh_imported -v` 的 59 项相关测试通过，日志为 `/tmp/paper-atlas-strict-skip-targeted.log`。`uv run --cache-dir .uv-cache python -m unittest discover -s . -p 'test_*.py' -v` 的 282 项回归通过，日志为 `/tmp/paper-atlas-strict-skip-python.log`。新增覆盖批量返回 null、paperId 不匹配、继续分页、保留恢复时的排除记录和关联 ZIP 的名单及 PDF。
- `node tests_v2/test_frontend.cjs`、`node tests_v2/test_theme.cjs`、`node tests_v2/test_graph.cjs`、`node --check static_v2/app.js`、`node --check static_v2/graph.js`、`node --check tests_v2/test_browser.cjs` 和 `git diff --check` 通过。
- `node tests_v2/test_browser.cjs --spawn /tmp/paper-atlas-strict-skip-browser /opt/homebrew/lib/node_modules/@playwright/cli/node_modules/playwright` 通过，日志为 `/tmp/paper-atlas-strict-skip-browser.log`。键盘展开的跳过说明在深色桌面和 390px 浅色布局中均可读，无脚本错误和页面横向溢出。截图及 16 份模拟 ZIP 位于输出目录。使用 Python `zipfile` 校验其中 `strict-skip.zip` 的 CRC、三份论文清单及引用边，内容与查验图一致。
- 测试使用 `Harness`、`FakeHTTP` 和 `preview_server.py` 的临时数据库与导出目录，全程使用模拟上游响应。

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
