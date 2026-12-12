# Paper Atlas v3 · 文献工作台

中文本地文献工作台，支持从论文导入、引用发现和筛选，到交互引用图查验、ZIP 导出及系统文献回顾。

## 启动与配置

需要 Python 3.10+，后端仅使用标准库。在项目根目录运行：

```bash
uv run --cache-dir .uv-cache python app_v2.py
```

打开 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)。已有虚拟环境、端口、独立数据库和 API 环境变量见[启动与配置](docs/getting-started.md#启动与配置)。

## 功能使用

1. 在[导入与扩充](docs/workflow.md#导入与扩充)按标题、标识符或 CSV 导入论文。需要扩充时，展开“搜索引用”。
2. 在[筛选（可选）](docs/filtering.md)选择待筛选范围，按规则预筛选。需要 AI 评分时，填写研究问题题目和核心问题，启动 AI 筛选。
3. 在[系统文献回顾与导出](docs/workflow.md#系统文献回顾与导出)统一选择范围和筛选程度。“引用图查看”用于补全和查验，“系统文献回顾”可按全局范围或当前图的名单逐篇抽取，“导出”将查验后的论文资料打包成 ZIP。

## 导出格式

ZIP 包含 `papers.csv`、`papers_meta.csv`、`papers_download.json`、`citations.csv`、`papers.bib`，以及成功下载的 `papers/简称.pdf`。已有与当前全局设置及论文名单一致的完整回顾时，ZIP 还包含最近完成的一份 `paper-atlas-extraction.json`。列名、编码、引用方向、BibTeX 和 PDF 下载结果见[导出格式](docs/export-format.md)。

## 数据保存

v3 默认使用独立的新数据库，保留原 v2 数据文件。工作区、任务和快照保存在本地 SQLite，ZIP 与 PDF 按任务保存。默认路径及 `--db` 的影响见[数据保存](docs/getting-started.md#数据保存)。

## 文档与开发

- [完整文档目录](docs/README.md)
- [模块结构](docs/architecture.md)与[实现契约](docs/contracts.md)
- [开发约定](AGENTS.md)与[开发、测试命令](docs/development.md)
- [当前验收记录](TESTING.md)与[历史验收及迁移](docs/testing-history.md)
