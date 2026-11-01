# Paper Atlas — 本地 Semantic Scholar Dashboard

独立实现，仅使用 Python 3.10+ 标准库；不导入、不执行、不修改上层现有代码，无需 pip/npm 安装。

## uv 虚拟环境

当前环境使用 uv 下载的独立 CPython 3.14.9（macOS Apple Silicon），解释器及标准库位于本目录 `.python/`，虚拟环境位于 `.venv/`，不依赖 Homebrew Python。`.python-version` 固定为该本地解释器路径，防止后续 `uv run` 切回系统解释器。这两个目录均不提交到 Git。

从仓库根目录运行：

```bash
cd semantic_dashboard
uv run python app.py
uv run python test_semantic_scholar.py
uv run python check_apis.py  # 包含一次正常计费的 LLM 调用
uv run python -m unittest discover -s . -p 'test_*.py' -v
```

若 key 保存在 `~/.zshrc`，可从仓库根目录运行：

```bash
zsh -ic 'cd semantic_dashboard && uv run python app.py'
```

在同平台重新搭建环境时：

```bash
cd semantic_dashboard
uv python install 3.14.9 --install-dir .python --no-bin
uv sync
```

也可以执行 `source .venv/bin/activate` 后直接使用 `python`。虚拟环境仍会使用 `.python/` 中的标准库，因此请保留两个目录；这是独立于 Homebrew 的项目本地环境，并非可随意移动的单文件 Python。

## 启动

在仓库根目录执行：

```bash
export OPENAI_API_KEY="你的 OpenAI API key"
# 可选：公共 Semantic Scholar 接口经常限流，建议配置自己的 key
export SEMANTIC_SCHOLAR_API_KEY="你的 Semantic Scholar API key"
python3 semantic_dashboard/app.py
```

浏览器打开 http://127.0.0.1:8765 。自定义端口：`python3 semantic_dashboard/app.py --port 8766`。
环境变量必须由启动进程继承；不自动读取 .env。如果 key 写在 `~/.zshrc`，可用 `zsh -ic 'python3 semantic_dashboard/app.py'` 启动以加载最新配置。可选 `OPENAI_BASE_URL`（默认 https://api.openai.com/v1）。Key 仅用于后端请求，不发送至浏览器，不存入数据库。按 Ctrl+C 停止。

## 使用

1. 输入论文标题搜索，点击“探索引用”选定论文。搜索结果可分页。
2. 切换“参考文献”（该论文引用谁）和“引用本文”（谁引用该论文）。初始各加载最多 100 条，可加载更多或该方向全部。停止加载会保留已取得的页面。
3. 每篇论文提供 Semantic Scholar 链接、作者、年份、计数、可用的 PDF 链接和可展开的 abstract。
4. 输入自然语言筛选要求，选择范围和模型，点击开始筛选。**范围仅含已加载论文**，先加载全部才能筛选全部关系；按 paperId 去重。默认包含目标论文；也可选择“仅当前论文”先验证筛选条件。
5. 模型默认 `gpt-6-luna`。点击刷新模型从 `/v1/models` 获取当前 key 可见的 GPT/推理系列模型，也支持手动输入 ID。所选模型必须支持 Responses API 和 JSON Schema 结构化输出；不支持或无权限时会明确显示失败，不会偷偷切换模型。
6. 每篇论文独立调用 LLM，仅提交 title、abstract、筛选要求。结果包含相关性与中文理由。可选择 Thinking effort 和并行数量（1–16，默认 1）。筛选过程中显示进度；取消后停止领取新论文，已在处理的请求结束后保留结果。失败不计为“不相关”；取消勾选“仅显示匹配项”可检查失败与不相关项。
7. 筛选历史在本地显示最近 30 次，数据库保留尚未删除的记录。每条历史都可删除；运行中的历史删除后会请求取消，待正在处理的请求结束即可开始新筛选，后续结果不会重建已删除记录。重启后未完成任务标为 interrupted，不自动继续付费调用。恢复历史会还原筛选范围、Thinking effort 和并行数量；旧历史使用模型默认 effort 和并行 1。

## CSV 导出与 AI 设置

- 在“导出内容”中选择**全部引用、参考文献、引用本文或筛选结果**，点击“导出 CSV 与引用图”。下载一个 `paper-atlas-范围.zip`，包含 `papers.csv`（论文清单）和 `citations.csv`（清单内部的有向引用图）。导出范围跟随当前的单篇、按原始论文或合并视图，按 `paperId` 去重；“全部引用”是两个引用方向的并集，不额外加入原始论文，“筛选结果”仅包含判断为相关的论文。
- CSV 与 `paper.csv` 使用相同的三列：`简称,论文标题,论文链接`。保留已导入原始论文的简称与链接；其他论文未提供简称时使用完整标题。文件为带 BOM 的 UTF-8，使用 CRLF 行结束，并正确转义逗号、引号和多行标题，可直接重新导入本工具或用 Excel 打开。导出不受标题查找、页面显示数量或“仅显示匹配项”复选框影响，仅包含已经加载的论文。
- `citations.csv` 的列为 `source,target`，表示 **source 引用 target**。两个端点均使用同一次导出的 `papers.csv` 中“简称”列的值；不同 paperId 的简称或标题相同时，自动附加 paperId 区分，并在两个文件中保持一致。重复边、自引用和清单外节点会被移除；反向引用是不同的边。没有引用关系时仍导出只有表头的 `citations.csv`，孤立论文保留在清单中。
- 默认勾选“补全清单内引用关系”：优先复用已加载引用；对清单中参考文献尚未完整取得的论文，查询 Semantic Scholar 的所有参考文献分页，再保留两端都在清单内的边。查询只返回论文 ID，每页最多 1000 条，沿用后端缓存和请求间隔，不调用 AI。补查不会扩大论文清单；数据覆盖范围以 Semantic Scholar 收录和 API 可返回的关系为准。
- 导出过程中显示补查进度，可随时取消；取消或补查失败时不生成文件，避免把未完成的查询当成完整图。可重试利用缓存，或取消勾选补全，仅导出当前已加载的关系；这种模式不会额外查询 API，界面会明确标注“仅含已加载关系”。
- 部分论文的参考文献因出版方限制而未被 Semantic Scholar 提供，API 会返回 `data:null`。这种情况会标为“参考文献不可用”，不能视为没有参考文献；导出继续处理其余论文并保留已知边。存在这类缺失时，ZIP 额外包含 `citation_graph_warnings.csv`（paperId、简称、论文标题、原因），界面明确提示图可能缺边。网络/API 请求失败、异常响应格式和取消仍按上条规则停止导出，不会被当成空列表。
- Thinking effort 可选 `模型默认`、`none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`max`。“模型默认”省略请求中的 reasoning 参数；其他值通过 Responses API 的 `reasoning.effort` 传入。可用值取决于模型，模型不支持所选参数时会明确报错，不会自动降低 effort 或切换模型。参数说明见 [OpenAI 官方文档](https://developers.openai.com/api/docs/guides/reasoning)。
- 并行数量表示同一筛选任务同时处理的论文数。默认 1，可设置 1–16；更高并行仍受账户 API 限流约束。每篇论文仍独立请求与计费，结果按完成顺序更新。HTTP 400/401/403/404 等配置或权限错误，以及重试后仍存在的 HTTP 429，会停止领取后续论文，等待已在处理的请求结束。
- API 余额或配额耗尽（例如 `credit_balance_exhausted`、`insufficient_quota`）会立即停止重试，不继续遍历清单；界面区分余额、组织/项目限额与一般限流，并显示可执行的错误提示。暂时性限流采用有限退避；上游要求等待超过 30 秒时直接提示等待时间，不提前再次请求。错误判断依据参照 [OpenAI 官方错误说明](https://developers.openai.com/api/docs/guides/error-codes)。
- 进度和历史分别统计**有效判断、相关、不相关、请求失败**。全部失败的任务显示“筛选失败”，部分失败显示“部分失败”；失败不算“不相关”。没有有效判断时，即使勾选“仅显示匹配项”也会展示失败明细。旧版本误标为 completed 的历史在读取时会按实际结果纠正显示，原始数据库记录保持不变。

## CSV 批量探索

1. 在搜索框下方选择 CSV 文件，点击“上传并批量探索”。可直接上传本目录的 `paper.csv`，支持以下格式：

   ```csv
   简称,论文标题,论文链接
   Transformer,Attention Is All You Need,https://arxiv.org/abs/1706.03762
   ```

   只有标题列必填，也支持英文 `title` / `paper title` / `paper_title`、`label` / `name`、`url` / `link` 表头。支持带 BOM 的 UTF-8、UTF-16、GB18030，以及逗号、分号、Tab 分隔；空白行会被忽略。一次最多 1000 篇、5 MB。相同论文在不同 CSV 行中仍保留各自行号和简称。

2. 默认逐篇加载**两个方向的全部分页**，也可选择每篇每个方向先加载最多 100 条。任务在后端运行，界面显示进度；“停止加载”在当前上游请求完成后生效，保留已经加载的页面。“继续加载全部 / 重试失败”从保存的分页游标继续，已完成的方向不会重新请求。
3. 对 arXiv、DOI、Semantic Scholar 链接优先按标识符定位论文。其余使用标题搜索，只有唯一的规范化精确标题匹配才会自动选中；无精确匹配或存在多个匹配时保留候选，切到该原始论文后点击“使用此匹配”。未找到或匹配失败会单独显示，可以重新匹配，不阻塞其余论文。
4. 两种浏览模式：**按原始论文查看**显示 CSV 中所选论文的结果；**合并去重查看**合并所有已匹配论文的结果。两种模式均可查看“全部引用”（两个方向合并去重）、“参考文献”、“引用本文”和“筛选结果”。去重依据为 Semantic Scholar `paperId`，每条结果保留原始论文及引用方向。
5. AI 筛选自动跟随当前浏览模式：逐篇模式仅提交所选原始论文及其引用，合并模式提交全清单去重后的论文。范围可选包含原始论文、仅原始论文、全部引用或单个引用方向；提交前显示去重后的篇数。筛选使用点击开始时已加载的数据；后续新加载的论文需再次运行筛选。切换模式或原始论文后，会显示本次判断与当前视图交集中的结果；筛选条件与原任务范围始终显示。
6. 批量数据、匹配状态、分页位置和筛选任务上下文会保存在本地。刷新或重启后，通过“已导入清单”重新打开；服务重启前未完成的批量任务标为 interrupted，点击继续即可恢复。筛选历史可恢复对应清单、原始论文和浏览模式；未完成的 AI 任务仍须手动重新运行。
7. 页面每次先显示 100 篇，点击“显示更多已加载结果”继续浏览；标题搜索、AI 筛选和 CSV 导出仍使用全部已加载数据。导出包包含所选论文清单及其内部引用图；完整清单、分页位置、筛选上下文及判断理由继续保存在本地数据库。

## 数据与限制

- `data/dashboard.sqlite3` 保存 24 小时有效的 Semantic Scholar 响应缓存、批量清单及筛选历史，位于本文件夹中，已被 Git 忽略。搜索列表可利用缓存；批量清单与筛选历史独立持久保存，不随缓存过期。
- Semantic Scholar 并非所有论文都有 abstract；缺失会明确标注，只能基于标题谨慎判断，无法保证补齐摘要。
- API 关系条目中缺少 paperId 的记录被跳过，因此界面有效记录数可能小于服务端计数。非常大的关系集合也可能受上游分页/查询限制；已取得数据保留，API 错误明确展示。
- 工具内全部 Semantic Scholar 请求使用统一限速器：真实请求发送间隔至少 **1.1 秒**（低于每秒 1 次），覆盖标题搜索、链接定位、双向引用分页、批量加载、导出补查、重试及两个 API 检查脚本。多线程和同一项目的多个服务/脚本进程共用 `data/s2_rate_limit.sqlite3` 协调，缓存命中不占请求名额；该文件仅记录可再次请求的时间，不保存 key。
- Semantic Scholar 的 429/503 等暂时性错误会触发共享冷却；`Retry-After` 支持秒数和 HTTP 日期，期间其他请求也必须等待，重试仍受同一限速约束。退避或较长冷却不会阻塞筛选历史所在数据库。公共接口或账户仍可能有额外限额；错误会按现有规则明确展示。AI 筛选的并行设置不影响 Semantic Scholar 限速；OpenAI 每篇一请求，有正常 API 费用。
- ChatGPT 订阅/网页端的模型列表与 API key 权限不是同一回事，无法直接调用所有 ChatGPT UI 专属模型。以当前 key 实际 API 权限为准。
- 服务仅监听 127.0.0.1，供个人本地使用。不要通过反向代理公开本工具。后台任务在服务退出时停止。

## 检查

```bash
python3 -m unittest discover -s semantic_dashboard -p 'test_*.py' -v
```

API 参考：[Semantic Scholar](https://api.semanticscholar.org/api-docs/)、[OpenAI 结构化输出](https://developers.openai.com/api/docs/guides/structured-outputs)、[模型列表](https://developers.openai.com/api/reference/resources/models/methods/list)。

实时 API 检查（包含一次正常计费的 LLM 调用，不输出 key）：`zsh -ic 'python3 semantic_dashboard/check_apis.py'`。

## 测试覆盖

自动化测试包含判断结果解析、缺失摘要、部分失败、缓存、取消、HTTP 搜索/引用分页、去重、历史持久化和重启中断状态；外部 API 在自动化测试中被模拟，不产生费用。HTTP 集成测试需要允许本地 socket。

```bash
cd semantic_dashboard
uv run python -m unittest discover -s . -p 'test_*.py' -v
node test_frontend.cjs
```

`test_frontend.cjs` 使用 Node.js 内置模块，覆盖原有 5 项状态回归检查、7 组批量场景、5 组 CSV/筛选设置/删除场景、3 组失败结果可见性场景，以及 4 组引用图场景（方向与导出范围、分页补查、同名区分、失败/取消）；不增加网站的运行依赖。Python 测试同时验证并行上限、历史持久化、错误处理、引用 ID 分页和 ZIP 文件内容。验收记录见 `TESTING.md`。
