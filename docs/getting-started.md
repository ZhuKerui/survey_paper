# 启动、配置与数据

[文档目录](README.md)

## 启动与配置

需要 Python 3.10+，后端仅使用标准库。以下命令均在项目根目录执行：

```bash
uv run --cache-dir .uv-cache python app_v2.py
```

也可以使用已有环境：

```bash
.venv/bin/python app_v2.py
```

默认地址为 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)。使用 `--port` 修改端口，`--db` 指定独立数据库，例如：

```bash
.venv/bin/python app_v2.py --port 8767 --db /tmp/paper-atlas-demo.sqlite3
```

| 环境变量 | 用途 |
| --- | --- |
| `SEMANTIC_SCHOLAR_API_KEY` | Semantic Scholar 查询密钥 |
| `OPENAI_API_KEY` | AI 筛选密钥 |
| `OPENAI_BASE_URL` | 可选，指定兼容的 OpenAI 服务地址 |

未配置 OpenAI key 时仍可导入、搜索引用、预筛选和导出；这些操作不调用 AI。页面只显示密钥是否已配置。

顶部“查询设置”可调整每次 Semantic Scholar 请求结束后的等待时间，默认 1.1 秒、最少 1 秒，刷新和重启后保留。遇到限流时任务显示等待倒计时。每个新查询任务直接请求 API；取消后可继续原任务已保存的进度。

## 数据保存

| 路径 | 内容 |
| --- | --- |
| `data/dashboard_v2.sqlite3` | 工作区、论文、导入记录、任务、筛选历史、分页断点和导出快照 |
| `data/exports_v2/` | 已生成的 ZIP、按任务保留的 `.papers/` PDF 目录及临时导出文件 |
| `data/s2_rate_limit.sqlite3` | 请求等待时间和跨实例限速状态 |

使用 `--db` 时，论文数据库及其导出目录随指定位置保存。关闭页面或重启服务后，已保存的论文和历史仍可继续使用。

使用操作见[工作流程](workflow.md)，开发环境与验证方式见[开发与测试](development.md)。
