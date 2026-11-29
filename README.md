# agentatlas-rag — agentatlas 外部 RAG 服务的参考实现

FastAPI + Milvus + OpenAI 兼容 embedding API 实现的独立 RAG 服务，
严格实现 agentatlas 的外部 RAG HTTP 契约（见 agentatlas 仓库
`src/server/rag.ts` 头注释）。agentatlas 本身不内置向量库——切块、
embedding、向量检索全部由本服务完成。

自带一个轻量 Web 管理界面（`http://127.0.0.1:8000/ui`）：上传文档
（txt / md / pdf / docx）→ 选切块策略 → 向量化入库，附检索测试面板
与分析日志回看（PostgreSQL）。前端为 Vue 3 + TypeScript + Vite +
**antdv-next**（Ant Design Vue 下一代）工程（`web/` 目录），构建产物由
FastAPI 托管，契约端点零依赖前端。

## 架构

```text
agentatlas（知识库面板 / retrieve_docs 工具）      浏览器（/ui 管理界面）
        │  HTTP 契约（Bearer）                      │  上传文件 / 检索 / 看日志
        ▼                                          ▼
agentatlas-rag（FastAPI）
   ├─ chunking.py    中文感知切块（契约默认管线 + fixed/paragraph/paragraph_context 三策略）
   ├─ parsers.py     上传文件解析（txt/md/pdf/docx → 文本层抽取，不做 OCR）
   ├─ embedding.py   OpenAI 兼容 /embeddings 客户端（批量 + 重试 + 维度探测）
   ├─ store.py       Milvus（HNSW + COSINE，按 doc_id 幂等 upsert）
   └─ logs.py        分析日志（PostgreSQL，白名单字段，正文与 Key 不落库）
        ▼                        ▼
  Milvus Standalone        PostgreSQL（分析日志）
  （Docker 单容器，内嵌 etcd）   （Docker 容器，仅内部互联）
```

## 契约对齐表（与 agentatlas `src/server/rag.ts` 逐字段对应）

| agentatlas 调用 | 本服务实现 | 响应 |
|---|---|---|
| `POST /ingest` `{collection, documents:[{id,name,text,meta}]}`（90s 超时） | 按文档切块 → 批量 embedding → 按 `doc_id` 先删旧块再插入（幂等覆盖） | `{ok, indexed, chunks}` |
| `POST /search` `{collection, query, topK}`（30s 超时） | 查询向量化 → Milvus COSINE topK | `{query, hits:[{text, score, name, source}]}`（score 降序，越大越相似） |
| `POST /reset` `{collection}` | drop 对应 Milvus collection | `{ok: true}` |
| `POST /delete` `{collection, ids}` | 按 `doc_id in [ids]` 删除 | `{ok: true}` |
| `GET {baseURL}/`（连通性探测） | 返回服务自述 JSON（不含密钥） | 任意 HTTP 响应即视为可达 |
| `Authorization: Bearer <key>` | 配置 `RAG_API_KEY` 后强制校验；未配置放行 | 401 + 中文提示 |

错误响应统一 `{"detail": "<中文原因>"}`（agentatlas 会把非 2xx 原文带回
给模型与知识库面板）：
`400 参数问题` / `401 鉴权失败` / `409 向量维度不匹配` / `413 请求体超限` /
`502 embedding 上游失败` / `503 Milvus 或 PG 日志库不可用`。

## Web 管理界面（/ui）

浏览器打开 [http://127.0.0.1:8000/ui](http://127.0.0.1:8000/ui)：

1. **上传文档并向量化**：选集合名 + 切块策略 + 参数，选择文件（可多选，
   `.txt` / `.md` / `.pdf` / `.docx`）或粘贴文本；同名文件重复上传按
   `doc_id` 幂等覆盖。切块策略：
   - **固定长度分割**（`fixed`）：纯机械窗口滑切，相邻窗口保留重叠字符；
   - **按段落分割**（`paragraph`）：空行分段、一段一块，超长段落按句子
     边界聚合兜底；
   - **按段落 + 前后邻段上下文**（`paragraph_context`）：每块前带上一段
     尾部、后带下一段头部各 N 字符，检索命中时能"看到"邻段内容。
2. **检索测试**：调契约 `/search`，展示召回分数 / 名称 / 来源 / 文本。
3. **分析日志**：每次契约或界面调用（含 agentatlas 侧的调用）都会记录
   耗时 / 块数 / 策略参数 / 成败原因，此处分页回看。
4. 右上角填 `RAG_API_KEY`（服务未启用鉴权时留空即可）。

文件解析说明（如实边界）：PDF 仅抽取文本层，扫描件不支持（提示需先 OCR，
本服务不做 OCR）；`.doc` 老 Word 格式不支持，请另存为 `.docx`。

## 快速开始

### 方式 A：Docker Compose 一键（推荐，Milvus + PostgreSQL + 服务一起起）

```bash
cp .env.example .env       # 填 EMBEDDING_BASE_URL / EMBEDDING_API_KEY（必填）与 RAG_API_KEY
docker compose up -d --build
curl http://127.0.0.1:8000/   # 探活
# 浏览器打开 http://127.0.0.1:8000/ui 使用管理界面
```

### 方式 B：本机直跑（Windows 开发调试，Milvus / PostgreSQL 单独用 Docker 起）

```bash
# 1. 只起 Milvus + PostgreSQL（分析日志）
docker compose up -d milvus postgres

# 2. 本机起服务（Python 3.11+）
python -m venv .venv
.venv\Scripts\activate            # Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env              # 填配置
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

> 方式 B 未构建前端时，打开 `/ui` 会返回中文提示指引执行 `npm run build`；
> 只用 agentatlas 契约调用（/ingest /search 等）不受影响。

## 前端开发（web/）

```bash
cd web
npm install
npm run dev      # 开发模式：5173 端口热更新，API 代理到本机 8000 的 uvicorn
npm run build    # 类型检查（vue-tsc）+ 构建 → app/static/dist/，FastAPI 托管
```

- 技术栈：Vue 3 + TypeScript + Vite + **antdv-next**（ESM 按需 tree-shaking，
  直接 `import { Button } from 'antdv-next'` 即可）；
- 构建产物 `app/static/dist/` 不入库（.gitignore），Docker 多阶段构建自动产出；
- 页面路径约定：`vite.config.ts` 的 `base: "/ui/"` 与 FastAPI 托管路径一致，
  改托管前缀需同步这两处。

### AI 规范（antdv-next 官方）

改前端代码时必须遵守组件库官方的 Agent 规范（已 vendor 到
`.agents/skills/antdv/SKILL.md`，来自 `antdv-next/cli` 仓库）：

1. **写组件前先查 API，禁止凭记忆猜 Props**：在 `web/` 内执行
   `npm run antdv -- info <组件> --format json`
   （也可 `npm run antdv -- doc <组件>` 全文文档、`npm run antdv -- demo <组件> <示例名>`
   取可运行示例；不要用 `npx antdv`——npm 上没有这个包名，会误装）；
2. **改完必须 lint**：`npm run antdv -- lint web/src` 查废弃 API 与最佳实践违规；
3. 结构化文档源：`https://www.antdv-next.com/llms.txt`（含中文全文
   `llms-full-cn.txt`、单组件 `components/<组件名>-cn.md`）；
4. CLI 随 `web/` devDependency 安装（`@antdv-next/cli`），无需全局装；
   也可 `npm run antdv -- mcp` 作为 MCP Server 接入 IDE。

## 配置项（.env）

| 变量 | 默认 | 说明 |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 监听地址；Docker 内由 compose 强制 `0.0.0.0:8000` |
| `RAG_API_KEY` | 空（不鉴权） | 对外/内网暴露**必须**设置；agentatlas 面板填同一个 Key |
| `MILVUS_URI` | `http://127.0.0.1:19530` | Milvus gRPC 地址（可指向内网已有实例） |
| `MILVUS_USER` / `MILVUS_PASSWORD` | 空（匿名） | 服务端开鉴权时必填；本机 compose 默认无鉴权留空即可 |
| `EMBEDDING_BASE_URL` | 空（必填） | OpenAI 兼容地址，如 `https://api.siliconflow.cn/v1` |
| `EMBEDDING_API_KEY` | 空 | 对应厂商的 Key |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | 硅基流动免费档；智谱填 `embedding-3` |
| `EMBEDDING_TIMEOUT_S` / `EMBEDDING_BATCH_SIZE` | `30` / `64` | 单批超时与批量 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `500` / `80` | 契约入库的切块参数（UI 上传时可在页面单独选策略与参数） |
| `LOGS_PG_DSN` | 空（日志关闭） | PostgreSQL 连接串；配置后每次调用记录分析日志，`/ui` 日志面板可用 |

## 接入 agentatlas

1. 启动 agentatlas（本机或内网服务器），打开侧栏「📚 知识库」面板；
2. 服务地址填 `http://127.0.0.1:8000`（本机）或 `http://<host>:8000`（内网），
   填 `RAG_API_KEY`（未设置则留空）→ **测试连接**；
3. 粘贴文本或扫描授权文件夹入库 → 用检索测试框验证命中；
4. 之后聊天里通用 Agent 会自动在需要项目文档时调用 `retrieve_docs`
   （设置 → 插件 → RAG 默认开启），命中片段带来源展示在工具卡上。

说明：

- agentatlas 对 RAG 地址的出站请求已显式放行本机 / 内网（管理员的
  管理员配置信任级），需要 0.9.0-beta.25 之后的版本；
- 路由决策的向量层（子代理名片匹配）复用本服务，但强制使用独立的
  `agent-routing` 集合，与文档集合互不污染；
- 集合按逻辑名映射为 Milvus 集合 `agentatlas_<名>`（`agent-routing` →
  `agentatlas_agent_routing`）。

## 常见问题

| 现象 | 原因与处理 |
|---|---|
| 测试连接失败：拒绝访问内网地址 | agentatlas 版本低于 allowLocalhost 修复，升级到 beta.25+ |
| 409 向量维度不匹配 | 换过 embedding 模型：知识库面板「清空」后重新入库 |
| 502 embedding 服务返回 HTTP 401/400 | `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` 配错 |
| 503 无法连接 Milvus | Milvus 未启动 / `MILVUS_URI` 不对：`docker compose up -d milvus` |
| `/ui` 提示「前端未构建」 | 本机直跑且没构建前端：`cd web && npm install && npm run build`，或改用 `docker compose up -d --build` |
| `/ui` 日志面板提示「分析日志未启用」 | 未配置 `LOGS_PG_DSN`，或 postgres 未启动：`docker compose up -d postgres` |
| 上传 PDF 提示「没有可抽取的文本层」 | 扫描件 PDF，本服务不做 OCR；先用文字识别工具转出文本再上传 |
| 上传 .doc 被拒绝 | 老式 Word 二进制格式无可靠纯 Python 解析，另存为 `.docx` 后上传 |
| 检索始终为空 | 集合没入库，或 agentatlas 面板的集合名与入库时不一致 |
| 入库超时 | agentatlas 单批 ≤10 文档且 ≤600k 字符（90s 预算）；确认 embedding 服务延迟正常 |

## 开发

```bash
pip install -r requirements-dev.txt
pytest                                  # 契约 + UI 测试（无需 Milvus / PG / API Key）
RAG_TEST_MILVUS_URI=http://127.0.0.1:19530 pytest tests/test_milvus_integration.py
RAG_TEST_PG_DSN=postgresql://rag:rag@127.0.0.1:5432/rag pytest tests/test_pg_integration.py
```

目录：`app/`（服务实现）、`tests/`（契约 + 可选集成测试）、
`docker-compose.yml`（Milvus Standalone + 本服务）、`Dockerfile`。
