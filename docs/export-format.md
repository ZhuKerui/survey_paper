# 导出格式

[文档目录](README.md) · [查验与导出操作](workflow.md#5-筛选结果查验)

ZIP 包含以下四个清单文件，并在有成功下载的 PDF 时包含 `papers/` 文件夹。三份论文清单使用相同的最终名单与顺序，可通过 paperId 关联；引用文件仅保留两端均在最终名单中的边，去重并排除自引用。

| 文件 | 内容 |
| --- | --- |
| `papers.csv` | 论文标题、简称、ID 和摘要 |
| `papers_meta.csv` | 论文链接、引用量、日期和 relevance |
| `papers_download.json` | 论文信息及按来源分组的已记录链接 |
| `citations.csv` | 以 paperId 表示的有向引用边 |
| `papers/简称.pdf` | 最终入选论文成功下载的 PDF，每篇最多一份 |

PDF 优先使用 Semantic Scholar 原始链接，其次尝试已记录的 PDF 直链及从 arXiv、DOI、ACL 推导的候选。文件名保留论文简称和中文；不安全字符替换为 `_`，过长简称截短，同名（忽略大小写）加 ` (2)`、` (3)` 等序号，简称为空时使用 paperId。下载按块写入磁盘，单份文件最大 100 MiB，网络连接及读取超时为 30 秒；非 PDF 内容、空文件和已知长度不符的下载不会打包。

取消后继续会复用本任务已完整下载且校验通过的 PDF；新导出任务重新下载。导出快照的 `pdfDownloads` 保存下载结果、ZIP 内文件名及成功文件的字节数和 SHA-256，下载失败说明随快照冻结。最终快照生成后，继续任务仅用本任务保留的文件重新打包；这些文件缺失或损坏时需重新创建导出任务。已有 ZIP 保持原内容，要加入 PDF 请重新导出。

`papers.csv` 的四列固定为：

```csv
简称,论文标题,paperId,abstract
```

`papers_meta.csv` 的七列固定为：

```csv
简称,论文标题,论文链接,paperId,citation number,date,relevance
```

CSV 使用带 BOM 的 UTF-8、CRLF 行结束，并转义引号和多行摘要。`citation number` 为非负整数，未知时留空；`date` 为实际发表/修订日期，保留已知较晚的论文日期，缺失时留空；`relevance` 为百分比。

两份论文 CSV 均可重新导入，省略的元数据会补查。兼容旧的三列、六列、八列和九列 CSV；旧 CSV 的其他链接按单元格内换行分隔，列名支持 `其他链接` / `其它链接` / `otherLinks` / `other_links` / `other links`。

`papers_download.json` 使用无 BOM 的 UTF-8，顶层为论文对象数组，每项固定包含 `简称`、`论文标题`、`论文链接`、`paperId`、`其他链接`。`其他链接` 为“来源名称 → 链接数组”的字典，已知来源使用 `DOI`、`arXiv`、`PubMed`、`PMC`、`ACL`、`DBLP`；其余开放 PDF 或 `.pdf` 地址归为 `PDF`，其它地址以域名为键。同一来源可有多条链接，无链接时为 `{}`。

```json
[
  {
    "简称": "示例",
    "论文标题": "Example Paper",
    "论文链接": "https://www.semanticscholar.org/paper/example",
    "paperId": "example",
    "其他链接": {
      "DOI": ["https://doi.org/10.1000/example"],
      "arXiv": ["https://arxiv.org/abs/1706.03762"]
    }
  }
]
```

这些链接来自已记录的非 Semantic Scholar 地址、开放 PDF 和外部标识符对应的来源页，链接清单本身不表示可达性或下载成功。PDF 候选与下载结果不改写原始论文元数据或下载 JSON 结构，实际下载结果见导出任务及快照。

`citations.csv` 的列固定为 `source,target`，两列均为 paperId，表示 **source 引用 target**。
