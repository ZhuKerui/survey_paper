# Paper Atlas v2 · 文献工作台

中文本地文献工作台，支持从论文导入、引用发现和筛选，到交互引用图查验、ZIP 导出及系统文献回顾。

## 启动与配置

需要 Python 3.10+，后端仅使用标准库。在项目根目录运行：

```bash
uv run --cache-dir .uv-cache python app_v2.py
```

打开 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)。已有虚拟环境、端口、独立数据库和 API 环境变量见[启动与配置](docs/getting-started.md#启动与配置)。

## 功能使用

1. [导入论文](docs/workflow.md#导入论文)，支持标题、标识符和 CSV。
2. 在[引用图与导出](docs/workflow.md#引用图与导出)选择“仅导入论文”并补全引用图。查验后可导出含论文清单、引用边、BibTeX 及可下载 PDF 的 ZIP。
3. 在[系统文献回顾](docs/workflow.md#系统文献回顾)选择已完成的查验结果，用 ChatGPT 账号登录的 Codex 从 PDF 逐篇抽取并下载 JSON 汇总。

需要扩充论文范围时，打开[扩充论文范围（可选）](docs/workflow.md#扩充论文范围可选)，依次展开搜索引用、预筛选和 AI 筛选。阈值在 AI 筛选中设置，之后可选择“使用筛选结果”补全引用图。

## 导出格式

ZIP 包含 `papers.csv`、`papers_meta.csv`、`papers_download.json`、`citations.csv`、`papers.bib`，以及成功下载的 `papers/简称.pdf`。列名、编码、引用方向、BibTeX 和 PDF 下载结果见[导出格式](docs/export-format.md)。

## 数据保存

工作区、任务和快照保存在本地 SQLite，ZIP 与 PDF 按任务保存。默认路径及 `--db` 的影响见[数据保存](docs/getting-started.md#数据保存)。

## 文档与开发

- [完整文档目录](docs/README.md)
- [模块结构](docs/architecture.md)与[实现契约](docs/contracts.md)
- [开发约定](AGENTS.md)与[开发、测试命令](docs/development.md)
- [当前验收记录](TESTING.md)与[历史验收及迁移](docs/testing-history.md)
