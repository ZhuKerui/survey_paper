# 模型、接口与任务契约

[文档目录](README.md) · [模块结构](architecture.md) · [开发与测试](development.md)

本文件维护当前实现契约；用户操作含义见[筛选说明](filtering.md)和[导出格式](export-format.md)。`papers.py` 保留已有模型兼容函数，并重新导出 `filters.py`、`exports.py` 的原有入口；新代码按职责直接导入对应模块。

## Paper 模型与兼容

`Paper` 继承 `dict`，Python 属性使用 snake_case，持久化 JSON 沿用原键名，例如 `paper.paper_id` 对应 `paper['paperId']`；字典访问和标准 JSON 序列化继续可用。

基础字段为 `label,title,url,paperId,abstract,citationCount,date`；另有 `referenceCount`、`venue`、`authors`、`firstAuthor`、`lastAuthor`、`externalIds`、`openAccessPdf`、`otherLinks`、`bibtex`、引用关系、来源、缺失字段及评分等信息。

```python
from paper_atlas_v2 import Paper
from paper_atlas_v2.filters import selection_filters

paper = Paper.from_sources(api_record, supplied=user_fields, existing=old_paper)
paper = paper.with_metadata(record=updated_record)
paper.set_assessment({'taskId': task_id, 'researchQuestion': question, 'relevance': 2 / 3})
criteria = selection_filters({'filterLevel': 'ai', 'filterTaskId': task_id,
                              'includeDiscovered': True, 'relevanceThreshold': 0.5})
selected = paper.matches_export(criteria)
snapshot = paper.to_dict()
```

- `from_sources()` 规范化 API/用户元数据；`with_metadata()` 返回合并后的独立记录。保留现有字段优先级、外部链接和扩展字段，不以通用 `dict.update()` 替代业务合并。
- `from_dict()` 读取数据库或历史快照，不重新规范化元数据、重算历史评分或把未知值变成零；已废弃的查询状态字段除外。`to_dict()` 返回独立副本。
- 缺少的字段仅在属性访问时补默认值，各篇论文的可变默认容器独立。增加持久化字段时在 `Paper` 中声明 `_Field`，明确 JSON 键、类型及默认值，兼容缺少该键的旧记录。
- `set_assessment()` 同步评分与持久化 relevance；`ai_relevance` 和 `relevance` 表示实际 AI 评分，未评分的导入论文为 `null`，已知零分保留为 `0`。
- `set_authors()` 按首末作者的 `authorId` 保留或清空指标；指标更新必须核对身份，独著时同步两个角色，不沿用其它作者的引用量。
- `set_graph()`、`add_sources()` 管理引用完整性与来源。低层 `paper[...]` / `update()` 不会自动更新关联字段。
- `Store.get_paper()`、工作区论文、待确认候选及历史结果中的论文返回 `Paper`；原始 API 响应和输入表单仍为普通字典。`papers.py` 的 `canonical_paper()`、`merge_metadata()`、`relevance()`、`accepted()`、`metadata_missing()`、`matches_export()` 保留兼容入口并转交模型。
- 未知计数保持 null，已知零保持 `0`；日期来自论文发表/修订信息并保留已知较晚值，不以采集时间补齐。空响应不清除既有 venue 或已记录链接。

## Semantic Scholar 与引用图

- **无 API 数据缓存。** 不保存或复用跨调用、跨任务、跨工作区的请求、元数据、作者指标或引用图响应缓存，不引入 TTL、缓存代次或共享字段查询状态。批内 ID 去重和限速继续保留。
- 论文元数据和引用图使用 `BATCH_SIZE = 50`；图请求还按预估关系数量控制批次。作者指标使用独立的 `AUTHOR_BATCH_SIZE = 1000`，每次调用按 authorId 去重，请求 `authorId,name,citationCount`。
- 标识符导入优先请求 `/paper/batch`，转换 DOI/arXiv 等别名为规范 paperId；无有效结果时按标题搜索。标题只自动接受唯一的规范化精确匹配，连字符使用空格检索后核对题名。完整基础元数据的 CSV 也请求当前元数据，但保留既有用户字段覆盖与完整输入回退行为。
- 导入行取得元数据后进入作者指标查询，成功取得指标或确认上游缺失后才完成；错误、取消和重启保留已提交的元数据与行状态，候选手动确认同样查询首末作者指标。
- 导入任务在每批元数据写入后发布 `progress.saved`，按已保存的导入行计数。待确认、未匹配和已忽略的行不计为已保存，`progress.done` 仍按已处理的行计数。继续任务时以原任务行数为分母，并从导入行状态恢复计数。阶段 `progress.phase` 为 `metadata` 或 `authors`，独立于请求重试消息。
- `refresh` 任务按当前工作区的 `importedIds` 冻结去重名单，允许尚有待匹配的导入行。复用一跳双向引用和严格分页，更新导入论文的元数据、引用关系和首末作者指标，并保存发现论文及其来源。保留已有简称、用户提供的链接/摘要/venue 和 AI 判断；上游已知的最新被引量覆盖旧值。批内未返回的论文保留原数据并报告，引用列表不完整时保留此前已知的关系。
- 引用发现只扩展一跳。为导入的种子论文收集 `references` / `citations` 的 ID 和邻居元数据；嵌套字段使用 `references.abstract`、`citations.abstract` 等形式，分页使用对应元数据字段。
- 标题检索、批量元数据查询和引用发现随元数据请求 `citationStyles`，并以 `bibtex` 保存上游返回的非空字符串。合并部分响应时保留最近取得的非空值。查验快照冻结该字段，关联导出直接使用快照中的值。
- 新发现论文的 `references/citations` 保持未查询，不执行第二轮全面元数据补查。跨来源合并部分响应，空作者响应不清除其它来源取得的作者名单；`sources` 记录种子 ID 和方向。
- 首末作者取 API 作者列表的第一位和最后一位，不推断共同一作，不查询中间作者指标。累计被引量指作者名下全部论文，与论文的 `citationCount` 区分。
- 搜索引用按种子计数，发现数量和缺失元数据数量另存统计；上游缺失不会单独阻止完成。未知引用总数、null 列表及无 paperId 条目不能当作零引用。
- 每页 ID、关联元数据、累计条数和下一页 offset 原子保存，末页同时保存终止状态。断点只属于原任务，恢复从下一页继续；未提交页重新请求，异常游标不推进断点。
- Semantic Scholar 请求结束后等待，默认 1.1 秒、最少 1 秒，设置及跨实例节奏保存在 `data/s2_rate_limit.sqlite3`。HTTP 429 至少等待 10 秒，最多重试 6 次，遵守更长 Retry-After；其它 Semantic Scholar HTTP 错误立即返回。

## 筛选与 AI 契约

### 条件与范围

- `filters.prefilter_filters()` 负责默认值和类型规范化，`Paper.prefilter_exclusions()` 负责判定。保留旧版平铺单组条件兼容；组内 AND、组间 OR，任意一个不限条件的组可通过全部当前范围论文。
- `screeningScope`、`sourceId` 和 `direction` 是组外条件。待筛选范围默认为 `imported`，仅含导入论文。选择 `expanded` 时加入有发现来源的论文，按 paperId 去重。来源默认空字符串，非空时必须是本工作区的导入论文 ID。方向支持 `all`（默认）、`references` 和 `citations`。来源与方向仅约束新发现论文，且须匹配同一条 `sources` 记录。仅保存范围时保留原条件组。venue 按去掉首尾空白后的名称精确匹配。
- 服务端按工作区已应用的条件计算 AI 候选，冻结范围、条件组和论文 ID。客户端提供的 `paperIds` 和 `prefilter` 不参与判定。新建、恢复或继续任务时同步 `activeFilter` 与该任务的逐篇评分，继续沿用原候选和条件。

条件结构示例，组中未提供的字段由规范化函数补默认值：

```json
{
  "screeningScope": "expanded",
  "sourceId": "",
  "direction": "references",
  "groups": [
    {"minCitations": 10, "venues": ["ICLR", "NeurIPS"]},
    {"requireAbstract": true, "requirePdf": true, "venues": ["ACL"]}
  ]
}
```

组内支持 `minCitations`、`minLastAuthorCitations`、`dateFrom`、`dateTo`、`allowEmptyDate`、`requireAbstract`、`requirePdf` 和独立的 `venues` 数组。`requirePdf` 默认 false、`venues: []` 不限，具体用户判定含义以 [筛选说明的预筛选条件表](filtering.md#预筛选)为准。

### AI 请求与评分

- 任务要求 `researchQuestion: {title, summary, inclusionCriteria, nonCoreCriteria, boundaryPrinciples}`。字段均为文本并去掉首尾空白。`title` 和 `summary` 必填，题目最多 200 字，另外四项合计最多 20000 字。服务端仅由这四项生成 `params.query`。题目只作本地标签，单独提交 `query` 无法替代结构化问题。逐篇 `assessment` 同时保存问题和 `taskId`。
- `GET /api/filter-scores/{taskId}?workspaceId=…` 提供本地预览用的 `workspaceId/taskId/title/scores`，分数按 paperId 索引。服务端校验任务工作区、类型、已有标题和非运行状态，仅采纳任务 ID 与题目都匹配的评分。前端核对工作区版本、任务和请求，防止较早的回复覆盖当前选择。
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
- 保留原始 `openAccessPdf`、`otherLinks`、`externalIds`。候选数组不写回论文元数据、数据库论文、任务论文或冻结论文副本；推导、预览及筛选不新增网络请求。仅导出最终入选论文时按候选顺序下载，保留首个成功的 PDF，不探测其它候选。
- PDF 下载由 `ExportFiles.download()` 调度 `APIClient.download_pdf()` 分块写入本任务的 `.papers/` 目录，不携带 Semantic Scholar / OpenAI 密钥，不使用 API 请求重试和限速。核对 PDF 文件头、已知响应长度和 100 MiB 上限；取消及失败清理不完整文件。全部候选下载失败仅增加 `pdf` 警告，不改变论文入选资格。
- PDF 文件名由 `exports.pdf_filenames()` 统一按简称生成，处理路径字符、平台保留名、长度及忽略大小写的重名；ZIP 中统一放在 `papers/` 下。下载结果与字节数、SHA-256 保存到本任务结果及最终快照 `pdfDownloads`，不修改 `Paper` 或 `papers_download.json`。继续任务只复用本任务校验通过的完整文件，新任务不复用；删除工作区同时清理 PDF 目录。
- `app_v2.api_payload()` 只在响应序列化时为 `Paper` 添加临时 `pdfCandidates` 数组，元素包含 `url/source/inferred`；不能信任数据库或客户端伪造的候选数组来替代源字段判定。
- 结果表、预览、AI 和导出使用同一套后端候选规则。前端标明来源及“已记录”/“推导候选”，不复制一套推导算法，不把推导候选显示为已验证可下载。

## SQLite 与任务一致性

| 表 | 内容 |
| --- | --- |
| `workspaces`、`papers` | 工作区头信息与逐篇论文 JSON |
| `tasks`、`task_results` | 任务及逐篇结果、图比较等任务记录 |
| `graph_checkpoints` | 按任务、论文、方向保存的引用图分页断点 |
| `export_snapshots` | 查验及导出任务的冻结输入与最终快照 |
| `export_papers` | 查验及导出收集阶段的独立论文副本及刷新状态 |

- 论文与逐篇结果分表保存，避免每次判断重写整个文献库。删除工作区时在同一事务中清理所属数据，包括软删除历史的关联记录，并清理 ZIP/临时文件；运行中或正在取消的任务不可删除。
- 更新论文数据时，种子论文和本次发现的相关论文一并写入工作区；逐篇记录图已保存及作者指标已查验的状态。继续沿用原任务范围和未完成阶段，新任务重新查询上游。工作区更新不会改写任何已经冻结的查验或导出快照。
- 导出创建时在同一事务中冻结论文顺序、人工覆盖值、AI 判断和条件。元数据、图和作者补齐在该任务独立副本中进行，完成的刷新批次在恢复时跳过。
- 预筛选模式默认按现有元数据初筛，暂缓末位作者条件。启用 `refreshMetadata` 时先按范围、来源和方向选出候选，刷新后再核对元数据条件。强制保留的导入论文跳过所有入选条件。
- 仅为仍需要作者条件的分支查询指标；已经通过其它不限制作者的组的论文无需额外作者查询。先筛作者再为入选者补图，图元数据更正作者身份后重新解析指标并按全部条件复核。
- 默认导出保留批量结果，对 null、未知总数或数量不一致标记完整性不确定，不自动分页。严格模式基于本任务断点完成未确认方向；搜索引用仍默认完整分页。
- v3 两种补全模式遇到批量查询整篇返回 null 或 paperId 不匹配时，记录 `graphUnavailable`，保留该论文和已知引用，继续按所选模式判断资格。整批响应错误和分页错误由任务报告。
- 全部批量图完成后固定分页收益基准，排除其它批次已返回的边。新边仅计最终名单内部的去重、非自引用关系；同一新边可使多篇论文取得收益，但边总数只计一次。基准与比较结果持久保存，继续不重复计数。
- 补查请求数计实际 HTTP 尝试并包含重试，耗时包括分页期间的限速和重试等待，不含批量收集及打包。
- 最终复核并尝试 PDF 下载后冻结名单、元数据、引用图、入选/排除理由、PDF 下载结果、警告、统计及 SHA-256 校验值；快照不可重写。最终快照已存在时继续任务只校验本任务 PDF 并打包，不再发起网络请求；已冻结的 PDF 缺失或损坏时明确失败，需新建导出任务。
- 仅成功导出可下载 ZIP 和最终快照；任务轮询只返回快照摘要。输出结构、编码、字段含义与兼容格式统一见 [导出格式](export-format.md)，保持三份论文文件的名单、顺序与引用边一致。

### 查验与导出分阶段

- “系统文献回顾与导出”沿用 `export` 页面 ID，页首的全局范围供 `inspect`、`extract` 和 `package` 三个可折叠模块共用。UI 通过 `inspect` 冻结名单并补全引用图，复用任务表及分页断点。此阶段不下载 PDF、不生成 ZIP。
- `inspect` 和直接 `extract` 使用 `filters.selection_filters()`。新界面显式提交 `filterLevel`、`includeDiscovered`、`forceIncludeImported`。两个布尔开关默认关闭。按导入顺序读取 `importedIds`，按需加入有来源的非导入论文并去重。强制包含时所有导入论文直接入选。
- `none` 为默认筛选程度，不使用规则或评分。`prefilter` 只读工作区已应用的范围与条件，不采纳客户端名单或临时条件。`ai` 要求 `filterTaskId`，`relevanceThreshold` 必须是 0–1 的有限数，默认 0。服务端按所选任务读取标题和逐篇结果，只让实际分数严格大于阈值的论文通过。其他任务评分和当前预筛选规则不参与。强制入选仍保留该轮真实分数或空值。
- 服务端在任务独立副本中绑定所选评分，无筛选和预筛选副本清空评分。任务参数保存相应规则或 `filterTaskId/filterTitle/relevanceThreshold`，任务继续、关联导出和关联回顾无需重查评分历史。
- `GET /api/inspections/{taskId}` 仅返回已完成 `inspect` 任务的查验图：`taskId/workspaceId/sha256/finalizedAt/params/papers/edges/stats/warnings`。论文仅包含展示所需元数据和按后端规则现算的 `pdfCandidates`；边复用 `exports.internal_edges()`，仅含名单内部、去重、非自引用的 `source/target`。读取不查询外部 API，不改写查验快照；轮询不附带整图或完整输入。
- 新 UI 的 `export` 请求仅传 `inspectionId`。服务端核对所属工作区、任务类型、完成状态和快照，再冻结所查验的论文顺序。忽略客户端额外传入的名单、阈值、条件和刷新选项；关联导出仅下载 PDF 并打包，元数据、作者、引用图和名单沿用该不可变查验结果，不再查询或重新筛选。导出快照保留原输入、最终论文、判定及引用统计，并记录 `inspectionId/inspectionSha256`，PDF 结果属于本次独立导出任务。
- `filters.selection_key()` 将筛选程度、两个范围开关、该模式生效的规则或 AI 任务 ID 与阈值，以及按 paperId 排序的最终名单和 AI 实际分数计算为 SHA-256。查验图和回顾任务暴露 `selectionKey` 供前端预览。补图选项、抽取说明、模型和论文顺序不影响匹配。
- 关联导出创建时服务端仅选取同工作区、`selectionKey` 一致、状态为 `completed` 的回顾，按完成时间选最新一次。客户端传入的回顾 ID 不参与选择。匹配时在任务摘要记录 `extractionId`，输入和最终快照均冻结 `extraction`，打包时从最终快照写入 `paper-atlas-extraction.json`。未匹配时省略。直接 API 导出在补图并复核最终名单后匹配，只考虑导出启动前已完成的回顾。
- 查验快照是用户操作产生的业务结果；每次新的 `inspect` 仍重新请求上游，不跨任务复用请求缓存。旧客户端未传 `inspectionId` 的直接导出及旧任务继续保留原实现语义。关联导出创建后，源任务软删除不会破坏其继续；工作区删除仍在同一事务中清理全部关联任务数据。
- 前端仅绘制后端提供的真实引用，不由距离、标题或作者推断连线；布局、列表查找、节点拖动和相邻视图不修改论文或固定名单。复用 HTTP(S) 链接校验、PDF 候选展示与 HTML 转义。图请求同时核对工作区请求版本及目标任务 ID，忽略过期响应。导出前比对查验范围及补全选项，预筛选模式另外核对规则，AI 模式核对任务 ID 和阈值。切换历史查验图保留当前表单设置。
- 引用图兼容深浅主题、窄屏、键盘操作和空结果；尺寸变化时重新适应画布。布局使用空间分组排斥，避免为每轮直接枚举全部节点对；列表分批显示，图中保留全部入选节点及真实边。

### 系统文献回顾

- `POST /api/workspaces/{workspaceId}/extract` 提供 `inspectionId` 时校验已完成的同工作区查验快照，使用其固定名单和顺序。未提供时须提交 `filterLevel`，按当前已知信息直接确定非空名单，不额外补查引用图或作者。服务端冻结名单、`params.selection`、任务说明、模型、思考强度和并行篇数。每次新任务重新下载 PDF，手动继续可复用校验通过的本任务文件。
- 上传请求使用 `multipart/form-data`，由 JSON 设置字段 `params` 与文件字段 `instructions` 组成。说明文件原始字节和任务在同一事务保存，继续使用该副本。任务配置只保存文件名、格式、大小和 SHA-256。保留旧任务和 JSON 请求中的内联说明兼容。
- `GET /api/extractions/status` 返回本地工具和 ChatGPT 登录是否就绪。运行端使用 Poppler 提取 PDF 文本并渲染页面，说明文件在每次任务运行时准备一次。每篇论文的准备文件保存在各自目录中，按该目录的绝对路径授予只读权限。在 Linux 上，权限配置允许沙箱读取解析符号链接后的 Codex 可执行文件及本篇输入目录，其他临时文件继续隔离。Codex 工具联网关闭，审批策略为 `never`，登录沿用本地 ChatGPT 凭据。
- Codex 最终回复使用 UTF-8 JSON 对象显式报告成功或失败。成功回复的 `extraction` 保存任务说明要求的 JSON 值。错误对象、无效 JSON 和缺少成功状态的回复计为抽取失败。历史误记为成功的错误对象在任务摘要及下载时重新归类，原记录保留到手动重试。继续任务跳过已有抽取结果，仅重试失败和未完成部分。
- 任务取消会停止正在运行的 Codex 子进程，服务重启后按现有任务规则标为中断并等待手动继续。日志及错误响应仅记录归纳后的失败原因。
- `GET /api/extractions/{taskId}` 仅为已完成或部分失败的抽取任务提供 JSON 下载，并按任务冻结的顺序保留全部论文状态。见[抽取汇总 JSON](export-format.md#抽取汇总-json)。
