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
6. 每篇论文独立调用 LLM，仅提交 title、abstract、筛选要求。结果包含相关性与中文理由。筛选过程中显示进度，可取消（当前请求结束后生效）。失败不计为“不相关”；取消勾选“仅显示匹配项”可检查失败与不相关项。
7. 筛选历史在本地保留最近 30 次供 UI 查看（数据库保留全部）；重启后未完成任务标为 interrupted，不自动继续付费调用。可重新运行。导出 JSON 包含当前论文、已加载引用列表和筛选结果。

## 数据与限制

- `data/dashboard.sqlite3` 保存 24 小时有效的 Semantic Scholar 响应缓存和筛选历史，位于本文件夹中，已被 Git 忽略。搜索列表可利用缓存；页面刷新后通过筛选历史恢复判断结果。
- Semantic Scholar 并非所有论文都有 abstract；缺失会明确标注，只能基于标题谨慎判断，无法保证补齐摘要。
- API 关系条目中缺少 paperId 的记录被跳过，因此界面有效记录数可能小于服务端计数。非常大的关系集合也可能受上游分页/查询限制；已取得数据保留，API 错误明确展示。
- 请求带重试与退避；Semantic Scholar 请求按至少 1.1 秒间隔发送。公共接口仍可能返回 429。OpenAI 每篇一请求，有正常 API 费用。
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

`test_frontend.cjs` 使用 Node.js 内置模块，验证空搜索、过期轮询、空标题、失败后的重试按钮和切换目标论文的状态隔离；不增加网站的运行依赖。真实 API 和浏览器验收记录见 `TESTING.md`。
