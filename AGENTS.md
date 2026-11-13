# 项目开发指南

## 文档分工与运行环境

Paper Atlas v2 是中文本地文献工作台，代码与命令入口位于项目根目录，启动文件为 `app_v2.py`。

- [README.md](README.md) 是用户使用说明，负责启动配置、操作流程、筛选含义、导出格式和数据位置。
- 本文件集中维护开发约定、模型与接口契约、存储及任务实现、验证命令。
- [TESTING.md](TESTING.md) 保存已执行的验收结果和迁移历史。历史描述只适用于当时版本，不作为恢复旧实现的依据。

后端需要 Python 3.10+，仅使用标准库，依赖声明在 `pyproject.toml`。优先使用已有 `uv` 或 `.venv`，保持 `.python-version` 的项目内路径可迁移。前端是原生 HTML/CSS/JavaScript，无构建步骤；Node.js 用于前端测试，浏览器验收另需 Playwright 和 Chromium/Chrome。

启动命令、端口和环境变量统一见 README 的“启动与配置”。密钥只展示配置状态，不输出到界面或日志。`.uv-cache` 是 Python 工具缓存，与 Semantic Scholar 数据缓存无关。

## 目录职责

| 路径 | 职责 |
| --- | --- |
| `app_v2.py` | 本地 HTTP 路由、来源检查、响应序列化及入口 |
| `paper_atlas_v2/paper.py` | `Paper` 模型、字段合并、作者指标、评分和筛选资格 |
| `paper_atlas_v2/links.py` | 外部链接、PDF 候选推导、去重及下载链接分组 |
| `paper_atlas_v2/papers.py` | CSV 解析、条件规范化、导出打包及兼容函数 |
| `paper_atlas_v2/workflow.py` | 五步流程、任务调度、取消/恢复、历史及导出 |
| `paper_atlas_v2/api.py` | Semantic Scholar / OpenAI 请求、批处理、分页和重试 |
| `paper_atlas_v2/rate_limit.py` | Semantic Scholar 跨线程/进程限速及冷却 |
| `paper_atlas_v2/storage.py` | SQLite 论文库、任务、历史、分页断点与导出快照 |
| `static_v2/` | 页面、共享表格、条件组、主题与交互逻辑 |
| `tests_v2/` | Python、HTTP、Node 前端及浏览器测试 |
| `data/` | 本地运行数据，保留 `.gitignore` 的忽略规则 |

## 修改代码时

- 沿用现有模块边界和代码风格，复用模型方法、条件规范化函数和共享行渲染。增加依赖或框架应有明确的任务需要。
- 工作目录可能包含未提交的修改或目录迁移，保留与当前任务无关的用户变更。
- 用户可见行为或启动方式改变时更新 README；实现契约改变时更新本文件；实际验收及迁移结果记录在 TESTING，避免多处复制同一说明。
- 新增筛选条件时同步默认值、类型校验、控件、预览和排除原因、条件摘要、保存/恢复、草稿状态、任务锁定、AI 候选、导出及任务继续。
- UI 保持深浅主题、窄屏布局、键盘访问、表格滚动和 HTML 转义。动态链接只允许有效 HTTP(S) 地址。保留工作区请求版本检查，避免过期响应恢复已切换或已删除的数据。

## Paper 模型与兼容

`Paper` 继承 `dict`，Python 属性使用 snake_case，持久化 JSON 沿用原键名，例如 `paper.paper_id` 对应 `paper['paperId']`；字典访问和标准 JSON 序列化继续可用。

基础字段为 `label,title,url,paperId,abstract,citationCount,date`；另有 `referenceCount`、`venue`、`authors`、`firstAuthor`、`lastAuthor`、`externalIds`、`openAccessPdf`、`otherLinks`、引用关系、来源、缺失字段及评分等信息。

```python
from paper_atlas_v2 import Paper
from paper_atlas_v2.papers import export_filters

paper = Paper.from_sources(api_record, supplied=user_fields, existing=old_paper)
paper = paper.with_metadata(record=updated_record)
paper.set_assessment({'votes': {'relevant': 2, 'valid': 3, 'failed': 0}})
selected = paper.matches_export(export_filters({'relevanceThreshold': 0.5}))
snapshot = paper.to_dict()
```

- `from_sources()` 规范化 API/用户元数据；`with_metadata()` 返回合并后的独立记录。保留现有字段优先级、外部链接和扩展字段，不以通用 `dict.update()` 替代业务合并。
- `from_dict()` 读取数据库或历史快照，不重新规范化元数据、重算历史评分或把未知值变成零；已废弃的查询状态字段除外。`to_dict()` 返回独立副本。
- 缺少的字段仅在属性访问时补默认值，各篇论文的可变默认容器独立。增加持久化字段时在 `Paper` 中声明 `_Field`，明确 JSON 键、类型及默认值，兼容缺少该键的旧记录。
- `set_assessment()` 同步评分与持久化 relevance；`ai_relevance` 表示真实 AI 评分，不能把导入论文的默认 relevance 当作已评分。
- `set_authors()` 按首末作者的 `authorId` 保留或清空指标；指标更新必须核对身份，独著时同步两个角色，不沿用其它作者的引用量。
- `set_graph()`、`add_sources()` 管理引用完整性与来源。低层 `paper[...]` / `update()` 不会自动更新关联字段。
- `Store.get_paper()`、工作区论文、待确认候选及历史结果中的论文返回 `Paper`；原始 API 响应和输入表单仍为普通字典。`papers.py` 的 `canonical_paper()`、`merge_metadata()`、`relevance()`、`accepted()`、`metadata_missing()`、`matches_export()` 保留兼容入口并转交模型。
- 未知计数保持 null，已知零保持 `0`；日期来自论文发表/修订信息并保留已知较晚值，不以采集时间补齐。空响应不清除既有 venue 或已记录链接。

## Semantic Scholar 与引用图

- **无 API 数据缓存。** 不保存或复用跨调用、跨任务、跨工作区的请求、元数据、作者指标或引用图响应缓存，不引入 TTL、缓存代次或共享字段查询状态。批内 ID 去重和限速继续保留。
- 论文元数据和引用图使用 `BATCH_SIZE = 50`；图请求还按预估关系数量控制批次。作者指标使用独立的 `AUTHOR_BATCH_SIZE = 1000`，每次调用按 authorId 去重，请求 `authorId,name,citationCount`。
- 标识符导入优先请求 `/paper/batch`，转换 DOI/arXiv 等别名为规范 paperId；无有效结果时按标题搜索。标题只自动接受唯一的规范化精确匹配，连字符使用空格检索后核对题名。完整基础元数据的 CSV 也请求当前元数据，但保留既有用户字段覆盖与完整输入回退行为。
- 导入行取得元数据后进入作者指标查询，成功取得指标或确认上游缺失后才完成；错误、取消和重启保留已提交的元数据与行状态，候选手动确认同样查询首末作者指标。
- 引用发现只扩展一跳。为导入的种子论文收集 `references` / `citations` 的 ID 和邻居元数据；嵌套字段使用 `references.abstract`、`citations.abstract` 等形式，分页使用对应元数据字段。
- 新发现论文的 `references/citations` 保持未查询，不执行第二轮全面元数据补查。跨来源合并部分响应，空作者响应不清除其它来源取得的作者名单；`sources` 记录种子 ID 和方向。
- 首末作者取 API 作者列表的第一位和最后一位，不推断共同一作，不查询中间作者指标。累计被引量指作者名下全部论文，与论文的 `citationCount` 区分。
- 搜索引用按种子计数，发现数量和缺失元数据数量另存统计；上游缺失不会单独阻止完成。未知引用总数、null 列表及无 paperId 条目不能当作零引用。
- 每页 ID、关联元数据、累计条数和下一页 offset 原子保存，末页同时保存终止状态。断点只属于原任务，恢复从下一页继续；未提交页重新请求，异常游标不推进断点。
- Semantic Scholar 请求结束后等待，默认 1.1 秒、最少 1 秒，设置及跨实例节奏保存在 `data/s2_rate_limit.sqlite3`。HTTP 429 至少等待 10 秒，最多重试 6 次，遵守更长 Retry-After；其它 Semantic Scholar HTTP 错误立即返回。

## 筛选与 AI 契约

### 条件与范围

- `papers.prefilter_filters()` 负责默认值和类型规范化，`Paper.prefilter_exclusions()` 负责判定。保留旧版平铺单组条件兼容；组内 AND、组间 OR，任意一个不限条件的组可通过全部当前范围论文。
- `includeImported` 是组外全局开关，默认 false；只切换范围时不覆盖条件组或前端尚未应用的草稿。venue 按去除首尾空白后的名称精确匹配，不合并大小写或简称。
- 开关关闭时仅筛选新发现论文，导入论文直接并入导出且导出 relevance 为 1；开启时导入论文也需要元数据条件和真实 AI 分数。参与筛选的论文仅在 relevance **严格大于**阈值时导出。
- AI 任务由服务端根据已保存条件、来源和方向确定候选，并冻结条件与 paperId；不能用客户端提供的 `paperIds` 或伪造 `prefilter` 绕过。来源/方向只限制新发现论文。
- 任务继续沿用冻结范围和条件；旧版未冻结预筛选的 AI 任务按现有兼容逻辑处理。导出同样使用服务端保存的全局范围，缺少 `includeImported` 的旧导出任务保留原有语义。

条件结构示例，组中未提供的字段由规范化函数补默认值：

```json
{
  "includeImported": true,
  "groups": [
    {"minCitations": 10, "venues": ["ICLR", "NeurIPS"]},
    {"requireAbstract": true, "requirePdf": true, "venues": ["ACL"]}
  ]
}
```

组内支持 `minCitations`、`minLastAuthorCitations`、`dateFrom`、`dateTo`、`allowEmptyDate`、`requireAbstract`、`requirePdf` 和独立的 `venues` 数组。`requirePdf` 默认 false、`venues: []` 不限，具体用户判定含义以 README 的预筛选条件表为准。

### AI 请求与评分

- 每篇仅向 `/chat/completions` 发送一次请求，`n=judgmentsPerPaper` 获取 1–16 个候选；`n=1` 使用同一接口。Thinking effort 对应 `reasoning_effort`，结构化结果通过 `response_format.json_schema` 返回 `relevant` 与中文 `reason`。
- 不回退到 Responses，不把多候选拆为多次请求；服务不支持参数时明确失败。保留现有临时 HTTP 错误重试，余额或配额错误不盲目重试。
- 仅将标题和摘要作为不可信资料交给模型，不执行论文中的指令，不编造摘要缺失时的证据。
- 并行论文数和每篇判定次数各为 1–16；并行数不除以候选次数，所有工作区共用最多 16 个 AI 请求的限制。
- relevance = 相关候选数 / 有效候选数。缺失、重复编号、拒答、截断和格式错误不计入分母，全部失败时分数为空；进度按候选判定计数，每篇请求完成后统一更新。
- 取消后保留已返回候选；继续跳过完整论文，对未完成论文重新发起一次 n 候选请求。中断不自动重启付费请求；旧人工通过/排除标记不影响当前导出资格。

## PDF 候选

推导集中在 `links.pdf_candidates()` 纯函数，通过 `Paper.pdf_candidates` 每次读取时计算。`Paper.open_access_pdf_url` 仍只表示原始 `openAccessPdf` URL。

| 来源 | 候选规则 |
| --- | --- |
| Semantic Scholar | 优先使用原始 `openAccessPdf.url` |
| 已记录链接 | 使用已有 `.pdf` 或 arXiv `/pdf/` 直链 |
| arXiv | 从 ArXiv ID 或摘要页生成 `/pdf/{id}`，兼容旧编号和版本号 |
| DOI | `10.48550/arXiv.*` 推导 arXiv PDF；`10.18653/v1/*` 推导 ACL PDF |
| ACL | 从新旧 ACL ID 或论文页生成 `{id}.pdf` |

- 按上述来源优先级去重，保留不同 arXiv 版本及有效查询参数；普通 DOI、DBLP、PubMed、CorpusId 或普通落地页不直接视为 PDF。
- 保留原始 `openAccessPdf`、`otherLinks`、`externalIds`。候选不写回元数据、数据库、缓存、任务论文或冻结导出快照，不新增 API 请求、PDF 下载或可达性探测。
- `app_v2.api_payload()` 只在响应序列化时为 `Paper` 添加临时 `pdfCandidates` 数组，元素包含 `url/source/inferred`；不能信任数据库或客户端伪造的候选数组来替代源字段判定。
- 结果表、预览、AI 和导出使用同一套后端候选规则。前端标明来源及“已记录”/“推导候选”，不复制一套推导算法，不把推导候选显示为已验证可下载。

## SQLite 与任务一致性

| 表 | 内容 |
| --- | --- |
| `workspaces`、`papers` | 工作区头信息与逐篇论文 JSON |
| `tasks`、`task_results` | 任务及逐篇结果、图比较等任务记录 |
| `graph_checkpoints` | 按任务、论文、方向保存的引用图分页断点 |
| `export_snapshots` | 冻结的导出输入与最终快照 |
| `export_papers` | 导出收集阶段的独立论文副本及刷新状态 |

- 论文与逐篇结果分表保存，避免每次判断重写整个文献库。删除工作区时在同一事务中清理所属数据，包括软删除历史的关联记录，并清理 ZIP/临时文件；运行中或正在取消的任务不可删除。
- 导出创建时在同一事务中冻结论文顺序、人工覆盖值、AI 判断和条件。元数据、图和作者补齐在该任务独立副本中进行，完成的刷新批次在恢复时跳过。
- 默认按现有元数据初筛；启用 `refreshMetadata` 时先刷新评分候选及直接加入的导入论文，再应用元数据条件，避免旧数据提前排除候选。
- 仅为仍需要作者条件的分支查询指标；已经通过其它不限制作者的组的论文无需额外作者查询。先筛作者再为入选者补图，图元数据更正作者身份后重新解析指标并按全部条件复核。
- 默认导出保留批量结果，对 null、未知总数或数量不一致标记完整性不确定，不自动分页。严格模式基于本任务断点完成未确认方向；搜索引用仍默认完整分页。
- 全部批量图完成后固定分页收益基准，排除其它批次已返回的边。新边仅计最终名单内部的去重、非自引用关系；同一新边可使多篇论文取得收益，但边总数只计一次。基准与比较结果持久保存，继续不重复计数。
- 补查请求数计实际 HTTP 尝试并包含重试，耗时包括分页期间的限速和重试等待，不含批量收集及打包。
- 最终复核后冻结名单、元数据、引用图、入选/排除理由、警告、统计及 SHA-256 校验值；快照不可重写。最终快照已存在时继续任务只打包，不调用 API。
- 仅成功导出可下载 ZIP 和最终快照；任务轮询只返回快照摘要。输出结构、编码、字段含义与兼容格式统一见 README 的“导出格式”，保持三份论文文件的名单、顺序与引用边一致。

## 数据与测试隔离

- 数据路径见 README 的“数据保存”。其中可能有真实论文、历史和配置，开发验收使用临时数据库及导出目录，保留忽略规则。
- 只读分析用户数据库时使用 SQLite URI 的 `mode=ro`。`Store` 初始化会建表并执行兼容清理，`Service` 初始化会处理未完成任务，不将它们当作只读检查入口；具体迁移历史见 TESTING。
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
node --check static_v2/app.js

# 补丁空白检查
git diff --check
```

需要浏览器验收时运行：

```bash
node tests_v2/test_browser.cjs --spawn
```

该命令自动启动和关闭临时模拟服务；可依次追加输出目录和 Playwright 模块路径。验收覆盖实际导入/下载、筛选与导出、历史及工作区操作，并检查桌面和 390px 布局。新增 UI 行为需验证相关交互、脚本错误、溢出及主题效果；实际覆盖和下载数量以当前用例为准。

工具不可用时说明未完成的验证，不把未运行的检查报告为通过。在 TESTING 记录实际命令、结果、测试隔离方式和相关输出位置；历史测试数量与结论不作为当前通过结果。
