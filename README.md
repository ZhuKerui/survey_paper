# Paper Atlas v2 · 文献工作台

按“导入论文 → 搜索引用 → 预筛选 → AI 筛选 → 筛选结果查验”组织的中文本地文献工作台，支持交互引用图和包含 PDF 的 ZIP 导出。

## 启动与配置

需要 Python 3.10+，后端仅使用标准库。在项目根目录运行：

```bash
uv run --cache-dir .uv-cache python app_v2.py
```

打开 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)。已有虚拟环境、端口、独立数据库和 API 环境变量见[启动与配置](docs/getting-started.md#启动与配置)。

## 功能使用

1. [导入论文、搜索引用与工作区操作](docs/workflow.md)：支持标题、标识符和 CSV 导入，发现一跳引用关系。
2. [预筛选与 AI 筛选](docs/filtering.md)：按条件组筛选，保存研究问题与逐篇 relevance。
3. [筛选结果查验](docs/workflow.md#5-筛选结果查验)：补全引用图，检查固定名单，再下载 PDF 并导出 ZIP。

“包括导入 paper”默认关闭，导入论文直接加入导出；开启后导入论文也需满足元数据条件和 AI 阈值。具体判定见[全局筛选范围](docs/filtering.md#全局筛选范围)。

## 导出格式

ZIP 包含 `papers.csv`、`papers_meta.csv`、`papers_download.json`、`citations.csv`，以及成功下载的 `papers/简称.pdf`。列名、编码、引用方向、兼容导入和 PDF 下载结果见[导出格式](docs/export-format.md)。

## 数据保存

工作区、任务和快照保存在本地 SQLite，ZIP 与 PDF 按任务保存。默认路径及 `--db` 的影响见[数据保存](docs/getting-started.md#数据保存)。

## 文档与开发

- [完整文档目录](docs/README.md)
- [模块结构](docs/architecture.md)与[实现契约](docs/contracts.md)
- [开发约定](AGENTS.md)与[开发、测试命令](docs/development.md)
- [当前验收记录](TESTING.md)与[历史验收及迁移](docs/testing-history.md)
