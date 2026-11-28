# agentatlas-rag — agentatlas 外部 RAG 服务的参考实现

FastAPI + Milvus + OpenAI 兼容 embedding API 实现的独立 RAG 服务，
严格实现 agentatlas 的外部 RAG HTTP 契约（见 agentatlas 仓库
`src/server/rag.ts` 头注释）。agentatlas 本身不内置向量库——切块、
embedding、向量检索全部由本服务完成。

## 架构

```text
agentatlas（知识库面板 / retrieve_docs 工具）
        │  HTTP 契约（Bearer）
        ▼
agentatlas-rag（FastAPI）
   ├─ chunking.py    中文感知切块（标题 → 段落 → 硬切带重叠）
   ├─ embedding.py   OpenAI 兼容 /embeddings 客户端（批量 + 重试 + 维度探测）
   └─ store.py       Milvus（HNSW + COSINE，按 doc_id 幂等 upsert）
        ▼
      Milvus Standalone（Docker 单容器，内嵌 etcd，本地持久化）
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
`502 embedding 上游失败` / `503 Milvus 不可用`。

## 快速开始

### 方式 A：Docker Compose 一键（推荐，Milvus + 服务一起起）

```bash
cp .env.example .env       # 填 EMBEDDING_BASE_URL / EMBEDDING_API_KEY（必填）与 RAG_API_KEY
docker compose up -d --build
curl http://127.0.0.1:8000/   # 探活
```

### 方式 B：本机直跑（Windows 开发调试，Milvus 单独用 Docker 起）

```bash
# 1. 只起 Milvus
docker compose up -d milvus

# 2. 本机起服务（Python 3.11+）
python -m venv .venv
.venv\Scripts\activate            # Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env              # 填配置
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 配置项（.env）

| 变量 | 默认 | 说明 |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 监听地址；Docker 内由 compose 强制 `0.0.0.0:8000` |
| `RAG_API_KEY` | 空（不鉴权） | 对外/内网暴露**必须**设置；agentatlas 面板填同一个 Key |
| `MILVUS_URI` | `http://127.0.0.1:19530` | Milvus gRPC 地址 |
| `EMBEDDING_BASE_URL` | 空（必填） | OpenAI 兼容地址，如 `https://api.siliconflow.cn/v1` |
| `EMBEDDING_API_KEY` | 空 | 对应厂商的 Key |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | 硅基流动免费档；智谱填 `embedding-3` |
| `EMBEDDING_TIMEOUT_S` / `EMBEDDING_BATCH_SIZE` | `30` / `64` | 单批超时与批量 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `500` / `80` | 切块目标字符数与硬切重叠 |

## 接入 agentatlas

1. 启动 agentatlas（本机或 NAS），打开侧栏「📚 知识库」面板；
2. 服务地址填 `http://127.0.0.1:8000`（本机）或 `http://<NAS-IP>:8000`（内网），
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
| 检索始终为空 | 集合没入库，或 agentatlas 面板的集合名与入库时不一致 |
| 入库超时 | agentatlas 单批 ≤10 文档且 ≤600k 字符（90s 预算）；确认 embedding 服务延迟正常 |

## 开发

```bash
pip install -r requirements-dev.txt
pytest                                  # 契约测试（无需 Milvus / API Key）
RAG_TEST_MILVUS_URI=http://127.0.0.1:19530 pytest tests/test_milvus_integration.py
```

目录：`app/`（服务实现）、`tests/`（契约 + 可选集成测试）、
`docker-compose.yml`（Milvus Standalone + 本服务）、`Dockerfile`。
