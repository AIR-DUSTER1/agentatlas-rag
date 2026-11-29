<h1 align="center">agentatlas-rag</h1>

<p align="center">
  <strong>agentatlas 外部 RAG 契约的参考实现</strong><br>
  切块、向量化、检索全部由本服务自持，附带文档上传管理界面与分析日志。
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white">
  <img alt="Milvus" src="https://img.shields.io/badge/Milvus-2.5%2B-00A1EA">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white">
  <img alt="Vue 3" src="https://img.shields.io/badge/Vue-3.x-42B883?logo=vue.js&logoColor=white">
  <img alt="Vite" src="https://img.shields.io/badge/Vite-7.x-646CFF?logo=vite&logoColor=white">
  <img alt="antdv-next" src="https://img.shields.io/badge/antdv--next-1.x-1677FF">
  <img alt="Version" src="https://img.shields.io/badge/version-0.1.0-F59E0B">
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#契约对齐表">契约对齐表</a> ·
  <a href="#接入-agentatlas">接入 agentatlas</a> ·
  <a href="#外部程序对接">外部程序对接</a> ·
  <a href="#开发与测试">开发与测试</a>
</p>

## 项目简介

agentatlas-rag 是一个基于 **FastAPI + Milvus + OpenAI 兼容 embedding** 的独立 RAG 服务，
严格实现 agentatlas 的外部 RAG HTTP 契约
（契约权威在 agentatlas 仓库 `src/server/rag.ts` 头注释）。

agentatlas 本身不内置向量库——**切块、embedding、向量检索全部由本服务完成**，
这是双方共同的设计立场。本服务既可以被 agentatlas 的知识库面板与 `retrieve_docs`
工具直接调用，也自带一套 Web 管理界面，供人工上传文档、验证检索效果与回看调用日志。

- **契约优先**：请求/响应字段与 agentatlas 逐字对齐，错误信息统一中文并可回传面板。
- **切块可控**：契约默认走中文感知管线；界面可切固定长度 / 段落 / 段落带邻段上下文三种策略。
- **数据自持**：向量落 Milvus，分析日志落 PostgreSQL，两者都可指向本机或内网已有实例。
- **如实边界**：只做文本入库与向量检索，不在 scope 内做 OCR、多租户或 GUI 之外的产物。

## 核心能力

| 能力 | 说明 |
|---|---|
| 契约端点 | `POST /ingest` `/search` `/reset` `/delete` + `GET /` 探活；字段与 agentatlas `rag.ts` 逐字对齐，含 camelCase `topK` |
| 中文感知切块 | 契约默认管线：Markdown 标题切分 → 段落聚合 → 超长段按句子边界聚合，仍超长则固定窗口滑切并保留重叠 |
| 三策略切块 | 界面可选 `fixed`（固定长度窗口）/ `paragraph`（一段一块）/ `paragraph_context`（段落 + 前后邻段固定长度上下文） |
| 文档解析 | `.txt` `.md` `.log`（UTF-8 优先、GBK 兜底）、`.pdf`（仅文本层）、`.docx`；`.doc` 明确拒绝并提示另存为 `.docx` |
| 幂等入库 | 按 `doc_id` 先删旧块再插入；同名文件重传即覆盖，空文本等价于清除该文档全部旧块 |
| 检索语义 | 余弦相似度，`score` 越大越相关，强制降序返回（agentatlas `retrieve_docs` 依赖此语义） |
| 向量存储 | Milvus HNSW + COSINE 索引；集合按逻辑名映射为 `agentatlas_<safe>`；支持外部实例与账号鉴权 |
| 分析日志 | 每次契约或界面调用记录耗时 / 文档数 / 块数 / 字符数 / 策略参数 / 召回数 / 成败原因，落 PostgreSQL 可在界面分页回看 |
| Web 管理界面 | 上传向量化、检索测试、日志回看三个面板；支持深浅色主题与根 `RAG_API_KEY` 输入 |
| 中文错误映射 | `400` 参数 / `401` 鉴权 / `409` 维度不匹配 / `413` 超限 / `502` embedding 上游 / `503` Milvus 或 PG 不可用 |
| 部署形态 | Docker Compose 一键起 Milvus + PostgreSQL + 服务；Dockerfile 多阶段构建（Node 构建前端 → Python 运行） |
| 可选集成测试 | 无外部依赖时全量单元测试通过；设 `RAG_TEST_MILVUS_URI` / `RAG_TEST_PG_DSN` 即对真实实例跑集成测试 |

## 界面预览

**上传文档并向量化** —— 选择集合、切块策略与参数，多文件或粘贴文本入库：

<p align="center">
  <img src="docs/screenshots/upload.png" alt="上传向量化面板" width="100%">
</p>

**检索测试** —— 直接调契约 `/search`，展示分数、名称、来源与命中文本：

<p align="center">
  <img src="docs/screenshots/search.png" alt="检索测试面板" width="100%">
</p>

**分析日志（深色主题）** —— 每次调用（含 agentatlas 侧）的元数据留痕，支持类型过滤与分页：

<p align="center">
  <img src="docs/screenshots/logs-dark.png" alt="分析日志面板（深色主题）" width="100%">
</p>

## 快速开始

### 环境要求

- Python 3.11+（Docker 部署无需本机 Python）
- 可选：Node.js 20+（仅本机构建前端时需要）
- 可选：Docker 24+（Milvus / PostgreSQL 或整套服务）
- 一个 OpenAI 兼容的 embedding 服务（云端 API 或本机 LM Studio / Ollama 等）

### 方式 A：Docker Compose 一键（推荐）

```bash
cp .env.example .env       # 填 EMBEDDING_BASE_URL / EMBEDDING_API_KEY，建议同时设 RAG_API_KEY
docker compose up -d --build
curl http://127.0.0.1:8000/            # 探活
# 浏览器打开 http://127.0.0.1:8000/ui 使用管理界面
```

compose 会一并启动 Milvus Standalone（内嵌 etcd、本地持久化）与 PostgreSQL 16
（仅容器内互联、不暴露端口），并自动构建前端产物。

### 方式 B：本机直跑（开发调试）

```bash
# 1. 只起 Milvus + PostgreSQL（分析日志可选，不配 LOGS_PG_DSN 也能跑契约）
docker compose up -d milvus postgres

# 2. 本机起服务
python -m venv .venv
.venv\Scripts\activate                # Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env                  # 填配置
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

> 本机直跑需要先构建前端，否则 `/ui` 会返回中文指引：
> `cd web && npm install && npm run build`。只用契约端点不受影响。

### 连接到已有的向量库 / 日志库

服务不要求数据库与它同机：把 `MILVUS_URI`、`MILVUS_USER`、`MILVUS_PASSWORD`、
`LOGS_PG_DSN` 指向内网已有实例即可，本机只跑 FastAPI 进程。

## 使用方式

### 契约调用（agentatlas 使用）

agentatlas 的知识库面板与 `retrieve_docs` 工具会自行发起这些请求，无需手工调用：

```bash
# 入库（按 doc_id 幂等覆盖）
curl -X POST http://127.0.0.1:8000/ingest \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $RAG_API_KEY" \
  --data-binary @ingest.json

# 检索
curl -X POST http://127.0.0.1:8000/search \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $RAG_API_KEY" \
  -d '{"collection":"default","query":"知识库怎么接入","topK":5}'
```

### 管理界面（人工使用）

1. 打开 <http://127.0.0.1:8000/ui>，右上角填 `RAG_API_KEY`（服务未启用鉴权时留空）。
2. **上传向量化**：填集合名、选切块策略与参数，选择文件或粘贴文本 → 上传并向量化，
   结果表格展示每个文档的解析字符数与块数。
3. **检索测试**：输入检索词与 topK，查看召回分数与命中片段。
4. **分析日志**：按类型过滤、分页回看每次调用的元数据与失败原因。

文件格式边界：PDF 仅抽取文本层，扫描件会提示需要先做 OCR（本服务不提供 OCR）；
`.doc` 老式 Word 二进制格式无可靠纯 Python 解析，请另存为 `.docx`。

## 接入 agentatlas

1. 启动 agentatlas（本机或内网服务器），打开侧栏「📚 知识库」面板；
2. 服务地址填 `http://127.0.0.1:8000`（本机）或 `http://<host>:8000`（内网），填入与
   `RAG_API_KEY` 相同的 Key → **测试连接**；
3. 粘贴文本或扫描授权文件夹入库 → 用检索测试框验证命中；
4. 之后聊天中通用 Agent 会在需要项目文档时自动调用 `retrieve_docs`
   （设置 → 插件 → RAG），命中片段带来源展示在工具卡上。

说明：

- agentatlas 从 0.9.0-beta.25 起放行对本机 / 内网 RAG 地址的出站请求；
- 路由决策的向量层（子代理名片匹配）复用本服务，但强制使用独立的 `agent-routing`
  集合，与文档集合互不污染；
- 集合按逻辑名映射为 Milvus 集合 `agentatlas_<名>`（`agent-routing` →
  `agentatlas_agent_routing`）。

## 系统架构

```mermaid
flowchart LR
    APP["FastAPI 应用<br/>路由 · 鉴权 · 限额 · 错误映射"]
    ATLAS["agentatlas<br/>知识库面板 / retrieve_docs"] -->|"HTTP 契约 + Bearer"| APP
    UI["浏览器<br/>/ui 管理界面"] -->|"multipart 上传 / 检索 / 日志"| APP
    APP --> CHUNK["chunking.py<br/>中文感知切块 + 三策略"]
    APP --> PARSE["parsers.py<br/>txt/md/pdf/docx → 文本"]
    APP --> EMB["embedding.py<br/>OpenAI 兼容 /embeddings"]
    APP --> STORE["store.py<br/>Milvus 幂等 upsert / 检索"]
    APP --> LOGS["logs.py<br/>分析日志读写"]
    EMB --> PROVIDER[("OpenAI 兼容<br/>embedding 服务")]
    STORE --> MILVUS[("Milvus<br/>HNSW + COSINE")]
    LOGS --> PG[("PostgreSQL<br/>rag_analysis_logs")]
```

设计原则：

- **依赖方向单一**：`main` → `{chunking, embedding, parsers, store, logs, config}`；
  后五者互不 import，各自只懂一件事。
- **切块是纯函数**：`chunking.py` 无 IO、无网络，输入文本输出块列表，行为由测试锁定。
- **同步库不阻塞事件循环**：`store` 与 `logs` 是同步实现，只由 `main` 经
  `run_in_threadpool` 调用；embedding 走 `httpx.AsyncClient` 并带超时与重试。
- **失败不吞掉**：抛带中文原因的领域异常（`EmbeddingError` / `MilvusUnavailable` /
  `MilvusDimMismatch` / `LogsUnavailable` / `ParseError`），由 `main` 统一映射成 HTTP 状态。
- **日志可用性优先**：分析日志写入是 best-effort，失败只记 warning，绝不拖垮契约主链路；
  日志只收白名单字段，文档正文与密钥永不落库。

## 契约对齐表

与 agentatlas `src/server/rag.ts` 逐字段对应：

| agentatlas 调用 | 本服务实现 | 响应 |
|---|---|---|
| `POST /ingest` `{collection, documents:[{id,name,text,meta}]}`（90s 超时） | 按文档切块 → 批量 embedding → 按 `doc_id` 先删旧块再插入（幂等覆盖） | `{ok, indexed, chunks}` |
| `POST /search` `{collection, query, topK}`（30s 超时） | 查询向量化 → Milvus COSINE topK | `{query, hits:[{text, score, name, source}]}` |
| `POST /reset` `{collection}` | drop 对应 Milvus collection | `{ok: true}` |
| `POST /delete` `{collection, ids}` | 按 `doc_id in [ids]` 删除 | `{ok: true}` |
| `GET {baseURL}/`（连通性探测） | 返回服务自述 JSON（不含密钥） | 任意 HTTP 响应即视为可达 |
| `Authorization: Bearer <key>` | 配置 `RAG_API_KEY` 后强制校验（常数时间比较）；未配置放行 | 401 + 中文提示 |

错误响应统一 `{"detail": "<中文原因>"}`（agentatlas 会把非 2xx 原文带回模型与面板）：

| 状态码 | 触发条件 |
|---|---|
| `400` | 参数不合法、集合名不合法、文档/请求超出限额、文件解析失败 |
| `401` | `Authorization` 与 `RAG_API_KEY` 不匹配 |
| `409` | 集合已存在但向量维度与当前 embedding 模型不一致 |
| `413` | 请求体或上传文件字节数超限 |
| `502` | embedding 上游失败或未配置 `EMBEDDING_BASE_URL` |
| `503` | Milvus 不可达、前端未构建、或分析日志库不可用（仅查询路径） |

行为限额（`app/main.py` 顶部集中定义）：单文档 400k 字符、单批 50 文档、
topK 1–50、查询 4k 字符、请求体 25 MB；界面上传另有单次 20 文件 / 20 MB / 60 万字符，
切块参数限 50–4000 字符、重叠不超过块大小一半、邻段上下文 ≤1000 字符。

## 技术栈

| 层级 | 技术选型 |
|---|---|
| 服务 | FastAPI 0.115、uvicorn、pydantic-settings（唯一配置入口） |
| 向量检索 | pymilvus 2.x、Milvus Standalone（HNSW + COSINE），支持账号鉴权连外部实例 |
| Embedding | 自实现 OpenAI 兼容 `/embeddings` 客户端（httpx、批量、指数退避重试、超时） |
| 文档解析 | pypdf（PDF 文本层）、python-docx（DOCX）、标准库解码（txt/md，UTF-8 + GBK） |
| 分析日志 | psycopg 3、PostgreSQL（自动建表，单锁串行化，失败自动重连） |
| 前端 | Vue 3 SFC + TypeScript strict + Vite + antdv-next（ESM tree-shaking） |
| 测试 | pytest：契约 / 鉴权 / 切块 / 解析 / UI / 可选 Milvus·PG 集成 |
| 部署 | Dockerfile 多阶段（node:20 构建前端 → python:3.12 运行）、Docker Compose |

## 项目结构

```text
app/
  main.py       FastAPI 装配：契约与 /ui 路由、鉴权、限额、错误映射、分析日志挂钩
  chunking.py   纯函数切块：契约默认管线 + fixed/paragraph/paragraph_context 三策略
  embedding.py  OpenAI 兼容 /embeddings 客户端（批量、重试、超时）
  parsers.py    上传文件解析：按扩展名分发到文本解码 / pypdf / python-docx
  store.py      Milvus 读写：建集合、维度守卫、幂等 upsert、检索、删除
  logs.py       PostgreSQL 分析日志：白名单写入、倒序分页查询
  config.py     pydantic-settings 唯一配置入口
  static/dist/  前端构建产物（不入库，构建时生成）
web/            前端源码：Vue 3 + TS + Vite + antdv-next
.agents/skills/ 组件库官方 AI 规范（antdv-next/cli 的 SKILL.md，开发前端前必读）
tests/          pytest：契约、鉴权、切块、解析、UI、可选 Milvus / PG 集成
docs/           截图等文档资源
docker-compose.yml  Milvus + PostgreSQL + 本服务
Dockerfile          多阶段构建
```

维护边界：`main.py` 只做装配，不写切块 / embedding / 存储逻辑；新增模块必须先写明
单一职责并更新目录表；禁止出现 `utils.py` 这类垃圾抽屉。详见 [AGENTS.md](AGENTS.md)。

## 配置说明

| 变量 | 默认 | 说明 |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 监听地址；Docker 内由 compose 强制 `0.0.0.0:8000` |
| `RAG_API_KEY` | 空（不鉴权） | 对内网 / 公网暴露**必须**设置，agentatlas 面板填同一个 Key |
| `MILVUS_URI` | `http://127.0.0.1:19530` | Milvus gRPC 地址，可指向内网已有实例 |
| `MILVUS_USER` / `MILVUS_PASSWORD` | 空（匿名） | 服务端开启鉴权时必填；本机 compose 默认无鉴权可留空 |
| `EMBEDDING_BASE_URL` | 空（必填） | OpenAI 兼容地址，如 `https://api.siliconflow.cn/v1` |
| `EMBEDDING_API_KEY` | 空 | 对应厂商的 Key（本地服务可留空） |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | 如硅基流动免费档 `BAAI/bge-m3`、智谱 `embedding-3`、本机 LM Studio 模型标识 |
| `EMBEDDING_TIMEOUT_S` / `EMBEDDING_BATCH_SIZE` | `30` / `64` | 单批超时与批量大小 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `500` / `80` | 契约入库的默认切块参数（界面可按次覆盖） |
| `LOGS_PG_DSN` | 空（日志关闭） | PostgreSQL 连接串；配置后记录分析日志、`/ui` 日志面板可用 |

完整样例见 [.env.example](.env.example)。

## Docker 部署

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps          # 三个服务应全部 healthy / running
curl http://127.0.0.1:8000/
```

- `rag` 服务依赖 `milvus` 与 `postgres` 的健康检查，镜像内已包含前端产物；
- Milvus 与 PostgreSQL 数据分别落在命名卷 `milvus-data`、`pg-data`；
- PostgreSQL 不对外暴露端口，需要直查时用
  `docker compose exec postgres psql -U rag -d rag`；
- 改了 compose 请同步更新本节与 README 其它提及处（项目规范要求）。

## 外部程序对接

除 agentatlas 外，脚本或评测框架也可以直接驱动本服务：

```bash
# 1) 探活
curl http://127.0.0.1:8000/

# 2) 入库（body 见契约对齐表；Windows / Git Bash 请用 UTF-8 文件 + --data-binary）
curl -X POST http://127.0.0.1:8000/ingest \
  -H 'Content-Type: application/json' \
  --data-binary @ingest.json

# 3) 检索
curl -X POST http://127.0.0.1:8000/search \
  -H 'Content-Type: application/json' \
  -d '{"collection":"default","query":"部署方式","topK":3}'

# 4) 删除单文档 / 清空集合
curl -X POST http://127.0.0.1:8000/delete \
  -H 'Content-Type: application/json' -d '{"collection":"default","ids":["doc-1"]}'
curl -X POST http://127.0.0.1:8000/reset \
  -H 'Content-Type: application/json' -d '{"collection":"default"}'
```

界面侧两个端点（不属于 agentatlas 契约，可自由演进）：

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/ui/ingest` | multipart 上传文件或粘贴文本，服务端解析后按所选策略切块入库 |
| `GET` | `/ui/logs` | 分析日志分页查询，支持 `limit` / `offset` / `action` 过滤 |

> Windows / Git Bash 下 curl 内联中文会被 GBK 破坏，契约自测请始终用 UTF-8 文件 +
> `--data-binary @file`。

## 前端开发

```bash
cd web
npm install
npm run dev      # 5173 热更新，API 代理到本机 8000
npm run build    # vue-tsc 类型检查 + vite 构建 → app/static/dist/
```

- 构建产物 `app/static/dist/` 不入库，由 Docker 构建阶段或本地 build 产出；
- `vite.config.ts` 的 `base: "/ui/"` 必须与 FastAPI 托管路径一致；
- **改前端前必读组件库官方 AI 规范**（已 vendor 到
  [`.agents/skills/antdv/SKILL.md`](.agents/skills/antdv/SKILL.md)）：
  写组件前用 `npm run antdv -- info <组件> --format json` 查 API（不要凭记忆猜 Props），
  改完用 `npm run antdv -- lint web/src` 查废弃用法。
  不要用 `npx antdv` —— npm 上没有这个包名，会误装。

## 开发与测试

质量门就是 pytest 全绿：

```bash
pip install -r requirements-dev.txt

pytest                                  # 契约 + 单元 + UI，无需 Milvus / PG / 网络
RAG_TEST_MILVUS_URI=http://127.0.0.1:19530 pytest tests/test_milvus_integration.py
RAG_TEST_PG_DSN=postgresql://rag:rag@127.0.0.1:5432/rag pytest tests/test_pg_integration.py
```

集成测试在未设置对应环境变量时自动 skip，本机跑单测不依赖任何外部服务；
Milvus 开启鉴权时再补 `RAG_TEST_MILVUS_USER` / `RAG_TEST_MILVUS_PASSWORD`。
`tests/fakes.py` 是测试替身的唯一来源，不要在用例里各写各的 fake。

提交前清点 `git status` 与 `git diff`，不得混入 `.env`、`data/`、`volumes/`；
提交信息保持单行中文 `<type>: <主题>，<变更1>，<变更2>`。详见 [AGENTS.md](AGENTS.md)。

## 常见问题

| 现象 | 原因与处理 |
|---|---|
| 测试连接失败：拒绝访问内网地址 | agentatlas 版本低于 allowLocalhost 修复，升级到 beta.25+ |
| `409` 向量维度不匹配 | 换过 embedding 模型：知识库面板「清空」该集合后重新入库 |
| `502` embedding 返回 401/400 | `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` 配错，或本地服务未启动 |
| `503` 无法连接 Milvus | Milvus 未启动 / `MILVUS_URI` 不对；外部实例还需检查 `MILVUS_USER` / `MILVUS_PASSWORD` |
| `/ui` 提示「前端未构建」 | 本机直跑且没构建前端：`cd web && npm install && npm run build`，或改用 compose |
| `/ui` 日志面板提示「分析日志未启用」 | 未配置 `LOGS_PG_DSN`，或 PostgreSQL 未启动 |
| 上传 PDF 提示「没有可抽取的文本层」 | 扫描件 PDF；本服务不做 OCR，先用文字识别工具转出文本 |
| 上传 `.doc` 被拒绝 | 老式 Word 二进制格式，另存为 `.docx` 后上传 |
| 检索始终为空 | 集合没入库，或面板集合名与入库时不一致 |
| 入库超时 | agentatlas 单批 ≤10 文档且 ≤600k 字符（90s 预算），确认 embedding 延迟正常 |
| 本地 embedding 模型维度与预期不符 | 确认模型标识指向预期模型（不同 id 可能被同一后端接管），可用返回向量长度核对 |

## 贡献

1. 修改前阅读 [AGENTS.md](AGENTS.md)（契约红线、依赖方向、安全与测试门禁）。
2. 一个提交一个主题，提交信息单行中文。
3. 新增功能必须带测试；改行为先改测试。
4. 契约字段有变更时必须四处同步：agentatlas `rag.ts` 契约注释、agent-wiki §3.13、
   本 README 契约表、契约测试。
5. 不提交 `.env`、真实密钥、`data/`、`volumes/`。
