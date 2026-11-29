# AGENTS.md — agentatlas-rag 项目规范

> 本文件是常驻红线 + 领域约定，所有任务（改代码、加依赖、调部署）必须遵守。
> 契约权威在 agentatlas 仓库 `src/server/rag.ts` 头注释 —— 本服务是实现方，
> 契约任何变更都必须双向同步（见 §4）。规范长大后再拆 docs/，现在单文件维护。

## 1. 项目定位与产品边界

- agentatlas-rag 是 agentatlas 外部 RAG 契约的参考实现：切块、embedding、
  向量检索全部在本服务完成；agentatlas 本侧不内置向量库，这是双方共同的设计立场。
- 本服务服务两类调用：agentatlas 契约调用（`/ingest` `/search` `/reset` `/delete`
  + 探活），以及自用 Web 管理界面（`GET /ui`：上传向量化 / 检索测试 / 分析日志回看）。
  不做 MCP、不做多租户；文件解析只做文本层抽取（pdf/docx/txt/md），不做 OCR，
  不做 .doc（老式二进制格式，提示另存为 .docx）。契约端点不得为 UI 需求改字段。
- 规模定位：个人 / 小团队知识库（万级 chunk），不为海量数据过度设计。
- 未验证的能力不得在 README 冒充已交付（本机无 Milvus 时必须如实标注）。

## 2. 技术栈红线

| 约束 | 说明 |
|---|---|
| Python | 3.11+；公开函数签名必须有类型注解 |
| 依赖 | Python 只允许 `fastapi` / `uvicorn` / `pymilvus` / `httpx` / `pydantic-settings` / `python-multipart`（UI 文件上传）/ `pypdf`（PDF 文本层）/ `python-docx`（docx 解析）/ `psycopg[binary]`（PG 分析日志）（dev 另有 `pytest`）；前端为独立 npm 依赖域（`web/`，Vue3 + TypeScript + Vite + antdv-next），新增 npm 依赖登记到 `web/package.json` 并说明用途；新增依赖前先证明标准库或现有依赖不可行，并登记回本表 |
| 版本 | requirements 用范围锁（`>=x,<y`）；升级依赖必须跑全量 pytest |
| 异步 | 路由层 async；pymilvus 是同步库，必须在 `main.py` 用 `run_in_threadpool` 调用；psycopg 同步驱动同规则；pypdf/python-docx 解析同理丢线程池；embedding 用 `httpx.AsyncClient` |
| 超时 | 所有出站 HTTP 必须带超时（`AsyncClient(timeout=...)`），禁止无超时请求；PG 连接必须带 `connect_timeout` |

## 3. 架构与目录边界

```text
app/
  main.py       FastAPI 装配：路由（契约 + /ui）、鉴权、限额、错误映射、分析日志挂钩；不含切块/embedding/存储逻辑
  chunking.py   纯函数，无 IO 无网络：输入文本 → 输出块列表（契约默认管线 + fixed/paragraph/paragraph_context 三策略）
  embedding.py  只管 OpenAI 兼容 /embeddings HTTP 客户端；不知道 Milvus 存在
  parsers.py    只管上传文件解析（字节 → 纯文本，按扩展名分发）；不知道切块与存储
  store.py      只管 Milvus；不知道 embedding 配置；失败抛 MilvusUnavailable / MilvusDimMismatch
  logs.py       只管 PG 分析日志读写（白名单字段，正文与 Key 进不来）；失败抛 LogsUnavailable
  config.py     唯一配置入口（pydantic-settings）；任何模块不得散读 os.environ
  static/dist/  前端构建产物（web/ 的 Vite 输出，不入库；Docker 构建阶段自动产出）
web/            管理界面前端源码（Vue3 + TS + Vite + Naive UI，组件化单页）；npm run build 产出 → app/static/dist/
tests/          pytest：契约形状 / 鉴权 / 切块 / 解析 / UI / 可选 Milvus·PG 集成（fakes.py 提供测试替身）
```

规则：

- 依赖方向：`main` → `{chunking, embedding, parsers, store, logs, config}`；
  chunking / embedding / parsers / store / logs 五者互不 import（parsers 只被 main 调用）。
- `store` 与 `logs` 的同步阻塞方法只由 `main` 经 `run_in_threadpool` 调用；
  两者内部不碰 asyncio。
- 新增模块必须先归入上表并写明单一职责；禁止出现 `utils.py` 垃圾抽屉。
- 前端（`web/`）必须遵守 antdv-next 官方 AI 规范（vendor 在
  `.agents/skills/antdv/SKILL.md`，来自 antdv-next/cli 仓库）：写组件前先
  `npm run antdv -- info <组件> --format json` 查 API（禁止凭记忆猜 Props）、
  需要示例用 `npm run antdv -- demo`、改完跑 `npm run antdv -- lint web/src`
  查废弃用法（注意：`npx antdv` 会误拉不存在的 npm 包，禁用；CLI 已登记为
  web/ devDependency）；结构化文档源：`https://www.antdv-next.com/llms.txt`
  （含中文全文 llms-full-cn.txt 与单组件 `<组件名>-cn.md`）。

## 4. 契约红线（对齐 agentatlas `src/server/rag.ts`）

1. 请求字段逐字对齐：camelCase `topK`、`{collection, documents:[{id,name,text,meta?}]}`；
   响应 `{ok, indexed, chunks}` / `{query, hits:[{text, score, name, source}]}`。
   agentatlas 做宽容解析（hits/results、text/content 都认），本服务取标准形态实现，
   但不得少字段。
2. `score` 是余弦相似度，越大越相关，必须降序返回——`retrieve_docs` 的排序依赖此语义。
3. `/ingest` 必须按 `doc_id` 幂等覆盖（先删旧块再插入）——agentatlas 路由层
   `agent-routing` 集合的「同 id 覆盖重建」依赖此语义；空 text 等价于清除该文档全部旧块。
4. 集合名消毒映射 `agentatlas_<safe>`；逻辑集合天然隔离，`agent-routing` 与文档集合
   不得混用。
5. 错误信息一律中文，说明缺什么、怎么改；HTTP 映射：400 参数（含 `ParseError`）/ 401 鉴权 /
   409 维度不匹配 / 413 超限 / 502 embedding 上游 / 503 Milvus 或 PG 日志库不可用。
6. 修改契约时必须四处同步：agentatlas `rag.ts` 契约注释、agent-wiki §3.13、
   本服务 README 契约表、契约测试。UI 端点（`/ui*`）不属于契约，可自由演进。

## 5. 安全红线

- `RAG_API_KEY` 比较必须常数时间（`hmac.compare_digest`）；探活 `GET /` 不得回传
  密钥或内部敏感路径。
- Milvus 布尔表达式拼接必须经 `store._escape_expr`；`doc_id` / `ids` 来自请求体，不得信任。
- 限额集中定义在 `main.py` 顶部常量（`MAX_DOC_CHARS` 等）；必须满足 agentatlas 的
  入库预算（单批 ≤10 文档且 ≤600k 字符在 90s 内完成，靠 embedding 批量并发）。
- `.env` 与真实 Key 永不入库；对内网 / 公网暴露必须配置 `RAG_API_KEY`。
- 日志不得记录文档正文与 Key。分析日志（`logs.py`）只收白名单元数据字段；
  `query` 是搜索词不是文档正文，落库前截断 200 字符，`error` 截断 500 字符。
- 分析日志写入必须 best-effort：失败只 warning 不影响契约主链路（可用性优先）；
  查询路径（`/ui/logs`）失败则如实返回 503。

## 6. 代码风格

1. 注释统一中文，模块头必须有职责 banner（`==== banner ====` 风格）；解释为什么、
   契约和踩过的坑，不写废话注释。
2. 常量 `UPPER_SNAKE` 定义在模块顶部并带注释；函数小写蛇形动词开头。
3. 不吞错：失败要么抛带中文原因的领域异常（`EmbeddingError` / `MilvusUnavailable` /
   `MilvusDimMismatch`），要么返回明确结果；禁止裸 `except: pass`。
4. 面向用户的文本（错误 detail、日志消息）全部中文。

## 7. 测试与质量门

质量门就是 pytest 全绿，没有其他静态门禁：

```bash
pytest                                        # 契约 + 单元 + UI，无需 Milvus / PG / 网络
RAG_TEST_MILVUS_URI=http://127.0.0.1:19530 pytest tests/test_milvus_integration.py
RAG_TEST_PG_DSN=postgresql://rag:rag@127.0.0.1:5432/rag pytest tests/test_pg_integration.py
```

- pytest 自动发现 `tests/`，没有登记清单；新增功能必须带测试，改行为先改测试。
- 契约行为（响应形状、幂等覆盖、鉴权、限额、中文错误）由 `test_contract` / `test_auth`
  锁定；`tests/fakes.py` 是替身的唯一来源，不要在测试里各写各的 fake。
- 集成测试没有 Milvus 时必须自动 skip，不得让本机跑测试依赖外部服务。
- 交付时如实报告验证边界：验证过什么、什么没验证（如「真实 Milvus 全链路未验」）。

## 8. 提交规范

与 agentatlas 一致：整个提交信息只能一行 `<type>: <中文主题>，<具体变更1>，<具体变更2>`；
一个提交一个主题；提交前清点 `git status` 与 `git diff`，不得混入 `.env`、`data/`、
`volumes/` 或无关改动。

## 9. 平台与部署约束

- Windows / Git Bash：curl 内联中文会被 GBK 搞坏（JSON 解析 400 掩盖真实错误），
  契约自测一律用 UTF-8 文件 `curl --data-binary @file`。
- 冒烟测试结束必须按端口清理进程（`netstat -ano` 找 pid + `taskkill /pid <pid> /T /F`）。
- Milvus 部署形态唯一：compose 单容器（内嵌 etcd，`COMMON_STORAGETYPE=local`）；
  PG 分析日志库同为 compose 容器（`postgres:16-alpine`，仅容器内互联，不对外暴露端口）；
  Dockerfile 为多阶段构建（node:20-alpine 构建前端 → python:3.12-slim 运行），
  改 compose / Dockerfile 必须同步 README 的快速开始与故障排查。
- 端口 8000 是 agentatlas 契约示例端口，保持默认；改端口只需 `.env`，不动代码。
