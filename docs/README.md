# Paper Atlas v2 文档目录

[项目首页](../README.md) · [开发入口](../AGENTS.md) · [当前验收](../TESTING.md)

## 使用文档

| 文档 | 内容 |
| --- | --- |
| [启动、配置与数据](getting-started.md) | Python 环境、启动命令、端口、环境变量、数据路径 |
| [工作区与操作流程](workflow.md) | 工作区、导入、搜索引用、查验、导出和系统文献回顾 |
| [预筛选与 AI 筛选](filtering.md) | 全局范围、条件组判定、研究问题、评分、取消与历史恢复 |
| [导出格式](export-format.md) | CSV / JSON 列与编码、内部引用边、PDF 文件与快照 |

首次使用按“启动 → 导入 → 搜索引用 → 预筛选 → AI 筛选 → 查验”阅读。查验后可选择导出 ZIP 或系统文献回顾。默认范围下，也可直接为导入论文补全引用图。

## 开发文档

| 文档 | 内容 |
| --- | --- |
| [模块结构与职责](architecture.md) | 目录职责、依赖方向、查验与导出边界 |
| [模型、接口与任务契约](contracts.md) | Paper、Semantic Scholar、条件与 AI、PDF、SQLite 及快照兼容 |
| [开发与测试](development.md) | 修改约定、数据隔离、验证命令及浏览器验收 |
| [验收与迁移历史](testing-history.md) | 文档拆分前的原始验收和迁移记录，按当时版本理解 |

使用行为在对应使用文档维护，实现契约在 `contracts.md` 维护，验证命令在 `development.md` 维护；实际执行结果记入根目录 `TESTING.md`。历史记录保持原时点内容，不用于恢复已废弃实现。
