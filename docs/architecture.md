# 模块结构与职责

[文档目录](README.md) · [实现契约](contracts.md)

Paper Atlas v3 的 HTTP 入口为 `app_v2.py`。后端保持标准库实现，前端保持原生 HTML / CSS / JavaScript，模块按业务职责拆分。

## 目录职责

| 路径 | 职责 |
| --- | --- |
| `app_v2.py` | 本地 HTTP 路由、来源检查、响应序列化及入口 |
| `paper_atlas_v2/paper.py` | `Paper` 模型、字段合并、作者指标、评分和筛选资格 |
| `paper_atlas_v2/links.py` | 外部链接、PDF 候选推导、去重及下载链接分组 |
| `paper_atlas_v2/papers.py` | 导入字段与 CSV 解析、标识符提取、旧函数兼容入口 |
| `paper_atlas_v2/filters.py` | 待筛选范围、条件组、导出与回顾选项及阈值的校验和规范化，回顾与名单匹配 |
| `paper_atlas_v2/exports.py` | 内部引用边、PDF 文件名及 CSV / JSON / ZIP 格式；不访问网络或数据库 |
| `paper_atlas_v2/export_files.py` | 任务内 PDF 下载调度、完整文件校验与 ZIP 原子发布 |
| `paper_atlas_v2/codex_agent.py` | 说明文件校验和准备、PDF 文本和页面准备、ChatGPT 登录、Codex CLI 调用与 JSON 校验 |
| `paper_atlas_v2/workflow.py` | 工作区任务调度、取消与继续、查验和导出快照、文献抽取 |
| `paper_atlas_v2/api.py` | Semantic Scholar / OpenAI 请求、批处理、分页、重试及导出 PDF 下载 |
| `paper_atlas_v2/rate_limit.py` | Semantic Scholar 跨线程/进程限速及冷却 |
| `paper_atlas_v2/storage.py` | SQLite 论文库、任务、说明文件、历史、分页断点与导出快照 |
| `static_v2/` | 页面、共享表格、条件组、主题与交互逻辑 |
| `static_v2/graph.js` | 查验快照的 Canvas 引用图、布局、缩放/拖动、列表及详情联动 |
| `tests_v2/` | Python、HTTP、Node 前端及浏览器测试 |
| `docs/` | 使用说明、模块结构、实现契约、开发测试与历史记录 |
| `data/` | 本地运行数据，保留 `.gitignore` 的忽略规则 |

## 依赖方向

- `app_v2.py` 处理本地 HTTP 访问、请求和响应，将业务动作交给 `Service`。
- `workflow.Service` 负责工作区与任务生命周期，通过 `Store` 持久化，通过 `APIClient` 查询上游；条件规范化使用 `filters.py`。
- `Paper` 和 `links.py` 负责论文自身的合并、判定及本地链接推导，不依赖任务、存储或 HTTP 路由。
- `exports.py` 使用论文生成文件内容和内部引用边；`ExportFiles` 使用 `Store`、`APIClient` 和任务上下文下载 PDF、校验本任务文件并发布 ZIP，不决定论文入选资格。
- `storage.py` 直接依赖 `Paper` 与 `filters.py`，不经由 CSV 解析或 ZIP 导出模块获取默认条件。

`papers.py` 继续提供已有模型兼容函数，并重新导出移走的条件函数、表头、CSV / ZIP 工具；已有 `from paper_atlas_v2.papers import ...` 调用可继续使用。新实现直接导入所属模块，避免继续扩充兼容入口的职责。

## 查验与导出边界

1. `Service._selection()` 供查验和直接回顾共用。它按 paperId 去重，从工作区读取已应用的规则或指定 AI 任务的评分，并处理强制保留导入论文的选项。任务启动时冻结论文副本。
2. `inspect` 任务补充引用关系及可用元数据。按预筛选入选时，按需补查作者指标并复核规则。`Store` 保存不可变快照，此时不创建 ZIP 或下载 PDF。
3. `inspection_graph()` 只读取快照，`static_v2/graph.js` 展示后端提供的真实边。
4. 关联 `export` 使用选定查验快照的固定名单，同时冻结最近完成且符合条件的回顾汇总。由 `ExportFiles.download()` 下载 PDF；服务端冻结本次 PDF 结果后，`ExportFiles.package()` 校验并打包，包括匹配的回顾 JSON。
5. 最终快照已存在时继续任务直接进入打包；任务内 PDF 缺失或损坏会失败，不重新查询或修改快照。
6. `extract` 任务冻结直接选取或来自查验快照的名单和上传的说明文件，复用 `ExportFiles` 下载论文 PDF。每篇 PDF 由独立 Codex 进程按同一份说明抽取，结果按论文保存到任务结果表，由 HTTP 路由提供 JSON 汇总。

旧客户端的直接导出仍在同一任务内完成收集、复核、下载和打包。详细兼容边界、分页断点与一致性规则见[SQLite 与任务一致性](contracts.md#sqlite-与任务一致性)。
