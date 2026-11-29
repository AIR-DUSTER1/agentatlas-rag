"""
============================================================
main.py — agentatlas-rag 服务入口（FastAPI）
============================================================
实现 agentatlas 外部 RAG 契约（见 agentatlas 仓库 src/server/rag.ts 头注释）：

  GET  /        探活（agentatlas testRagConnection 只要求任意 HTTP 响应）
  POST /ingest  {collection, documents:[{id,name,text,meta?}]} → {ok, indexed, chunks}
  POST /search  {collection, query, topK}                      → {query, hits:[{text,score,name,source}]}
  POST /reset   {collection}                                   → 清空集合
  POST /delete  {collection, ids:[...]}                        → 按 doc_id 删除

Web 管理界面（自用增强，不属于 agentatlas 契约，页面在 app/static/index.html）：

  GET  /ui        管理页面（上传向量化 / 检索测试 / 分析日志）
  POST /ui/ingest multipart 上传文件 → 服务端解析 → 按所选策略切块 → 向量化入库
  GET  /ui/logs   分析日志分页查询（每次调用的耗时/块数/策略/成败）

鉴权：配置 RAG_API_KEY 后校验 Authorization: Bearer <key>（常数时间比较）；
未配置则放行 —— 仅限本机自用场景。

错误映射（消息全部中文，agentatlas 会把非 2xx 的 detail 原文带回给模型与面板）：
  400 参数问题 / 401 鉴权失败 / 409 维度不匹配 / 413 请求体超限 /
  502 embedding 上游失败 / 503 Milvus 或 PG 日志库不可用

测试注入点：app.state.embedder / app.state.store / app.state.logs 可整体替换为
假实现（见 tests/fakes.py），契约测试不依赖真实 Milvus、embedding API 与 PG。
"""

import asyncio
import hmac
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .chunking import STRATEGIES, STRATEGY_FIXED, chunk_text, chunk_text_by_strategy
from .config import Settings
from .embedding import EmbeddingError, OpenAIEmbeddingClient
from .logs import LogsUnavailable, PgLogStore
from .parsers import ParseError, parse_document
from .store import MilvusDimMismatch, MilvusStore, MilvusUnavailable

logger = logging.getLogger("agentatlas-rag")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

SERVICE_VERSION = "0.1.0"

# 服务侧限额（镜像 agentatlas 上限：每批 ≤10 文档且 ≤600k 字符、搜索摘要 4k 截断）
MAX_DOC_CHARS = 400_000
MAX_DOCS_PER_REQUEST = 50
MAX_TOP_K = 50
MAX_QUERY_CHARS = 4_000
DEFAULT_TOP_K = 5

# Web 管理界面限额：请求体上限放宽到 25MB 以容纳 PDF/DOCX 原始字节
MAX_BODY_BYTES = 25_000_000
MAX_UPLOAD_BYTES = 20_000_000    # 单次上传的文件字节总量（解析前）
MAX_UI_FILES = 20                # 单次上传文件数
MAX_UI_TOTAL_CHARS = 600_000     # 解析后字符总量，对齐 agentatlas 单批入库预算
MAX_LOG_LIMIT = 500              # /ui/logs 单页最大条数

# 切块策略参数范围（UI 表单边界；chunking.py 只做基础合法性校验）
_MIN_CHUNK_SIZE = 50
_MAX_CHUNK_SIZE = 4_000
_MAX_CONTEXT_CHARS = 1_000

# 管理界面构建产物目录（web/ 的 Vite 构建输出；不入库，Docker 构建阶段产出）
_UI_DIST_DIR = Path(__file__).parent / "static" / "dist"

# 集合名白名单：字母 / 数字 / 下划线 / 点 / 连字符，1-64 位
_COLLECTION_RE = re.compile(r"^[\w.\-]{1,64}$")


# ---------------------------------------------------------------------------
# 请求模型（字段名与 agentatlas 契约逐字对齐，包括 camelCase 的 topK）
# ---------------------------------------------------------------------------
class IngestDocument(BaseModel):
    id: str
    name: str = ""
    text: str
    meta: dict[str, Any] = Field(default_factory=dict)


class IngestBody(BaseModel):
    collection: str
    documents: list[IngestDocument]


class SearchBody(BaseModel):
    collection: str
    query: str
    topK: int | None = None


class ResetBody(BaseModel):
    collection: str


class DeleteBody(BaseModel):
    collection: str
    ids: list[str]


# ---------------------------------------------------------------------------
# 鉴权与公共依赖
# ---------------------------------------------------------------------------
def require_auth(request: Request) -> None:
    """Bearer 鉴权：配置了 RAG_API_KEY 才启用；未配置放行（仅限本机自用）。"""
    expected: str = request.app.state.settings.rag_api_key
    if not expected:
        return
    header = request.headers.get("authorization", "")
    if not hmac.compare_digest(header, f"Bearer {expected}"):
        raise HTTPException(
            status_code=401,
            detail="鉴权失败：Authorization 必须是 Bearer <RAG_API_KEY>（检查 agentatlas 知识库面板配置的 Key）",
        )


def get_embedder(request: Request) -> Any:
    embedder = request.app.state.embedder
    if embedder is None:
        raise HTTPException(
            status_code=502,
            detail="未配置 EMBEDDING_BASE_URL：请在 .env 填写 OpenAI 兼容 embedding 服务地址后重启服务",
        )
    return embedder


def _validate_collection(name: str) -> str:
    key = (name or "").strip()
    if not _COLLECTION_RE.match(key):
        raise HTTPException(
            status_code=400,
            detail=f"集合名不合法「{name}」：只允许字母、数字、下划线、点和连字符，长度 1-64",
        )
    return key


def _collection_lock(request: Request, collection: str) -> asyncio.Lock:
    """同集合入库串行，避免并发 delete→insert 交错打乱 Milvus 可见性。"""
    locks: dict[str, asyncio.Lock] = request.app.state.collection_locks
    return locks.setdefault(collection, asyncio.Lock())


def _error_detail(exc: Exception) -> str:
    """从异常里取面向用户的中文消息（HTTPException 的 detail 就是中文文案）。"""
    return exc.detail if isinstance(exc, HTTPException) else str(exc)


async def _log_analysis(request: Request, started: float, **fields: Any) -> None:
    """best-effort 写分析日志。

    设计取舍：分析日志失败绝不能拖垮契约主链路（agentatlas 的入库/检索可用性
    优先），所以这里吞掉异常但打 warning——不是裸 except: pass，失败可观测。
    字段由调用方传入白名单元数据，正文与 Key 从不进入这里（AGENTS.md §5）。
    """
    logs = request.app.state.logs
    if logs is None:
        return
    entry = {"duration_ms": int((time.monotonic() - started) * 1000), **fields}
    try:
        await run_in_threadpool(logs.append, entry)
    except Exception as exc:
        logger.warning("分析日志写入失败（不影响主链路）：%s", exc)


def _doc_id_from_filename(filename: str, index: int, used: set[str]) -> str:
    """文件名 → doc_id。

    Milvus doc_id 是 VARCHAR 且删除表达式经 store._escape_expr 转义，
    中文原名可以直接保留（可读性优先）；这里只剔除会污染布尔表达式的
    引号与反斜杠（双保险），并按 UTF-8 字节截断到 64（store 的字段上限，
    按字节截在「字符数 / 字节数」两种口径下都安全）。
    同一批里消毒后撞 id 的文件追加序号，避免静默覆盖。
    """
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    doc_id = re.sub(r'["\\]', "_", stem).strip() or f"doc_{index + 1}"
    # 先截到 56 字节，给同批撞 id 时追加的 "_99" 序号留出空间
    while len(doc_id.encode("utf-8")) > 56:
        doc_id = doc_id[:-1]
    candidate = doc_id
    serial = 2
    while candidate in used:
        candidate = f"{doc_id}_{serial}"
        serial += 1
    used.add(candidate)
    return candidate


def _validate_strategy_params(
    strategy: str, size: int | None, overlap: int | None, context_chars: int | None, settings: Settings
) -> tuple[str, int, int, int]:
    """UI 表单的切块参数校验；缺省回落到 Settings 的全局值。返回合法化后的四元组。"""
    if strategy not in STRATEGIES:
        raise HTTPException(
            status_code=400,
            detail=f"未知切块策略「{strategy}」，可选值：{' / '.join(STRATEGIES)}",
        )
    size = settings.chunk_size if size is None else size
    overlap = settings.chunk_overlap if overlap is None else overlap
    context_chars = 100 if context_chars is None else context_chars
    if not _MIN_CHUNK_SIZE <= size <= _MAX_CHUNK_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"chunk_size 需在 {_MIN_CHUNK_SIZE}-{_MAX_CHUNK_SIZE} 之间，收到 {size}",
        )
    if not 0 <= overlap <= size // 2:
        raise HTTPException(
            status_code=400,
            detail=f"chunk_overlap 需在 0-{size // 2}（不超过 chunk_size 一半）之间，收到 {overlap}",
        )
    if not 0 <= context_chars <= _MAX_CONTEXT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"context_chars 需在 0-{_MAX_CONTEXT_CHARS} 之间，收到 {context_chars}",
        )
    return strategy, size, overlap, context_chars


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------
async def root(request: Request) -> dict[str, Any]:
    """探活：agentatlas 测试连接只要求任意 HTTP 响应；这里额外返回自述信息。"""
    settings: Settings = request.app.state.settings
    return {
        "service": "agentatlas-rag",
        "version": SERVICE_VERSION,
        "contract": "agentatlas 外部 RAG 契约：POST /ingest /search /reset /delete",
        "ui": "/ui 管理界面（上传向量化 / 检索测试 / 分析日志）",
        "embedding_model": settings.embedding_model,
        "milvus_uri": settings.milvus_uri,
        "chunk": {"size": settings.chunk_size, "overlap": settings.chunk_overlap},
        "auth": "enabled" if settings.rag_api_key else "disabled",
    }


async def _embed_and_store(
    request: Request, collection: str,
    chunked: list[tuple[str, str, dict[str, Any], list[str]]],
) -> int:
    """共用入库管线（契约 /ingest 与 /ui/ingest）：全部块一次向量化后逐文档覆盖写入。

    chunked 元素为 (doc_id, name, meta, 切块列表)；返回总块数。
    """
    all_texts = [piece for _, _, _, pieces in chunked for piece in pieces]
    embedder = get_embedder(request)
    vectors = await embedder.embed(all_texts)
    if vectors:
        dim = len(vectors[0])
        await run_in_threadpool(request.app.state.store.ensure_collection, collection, dim)

    total_chunks = 0
    index = 0
    async with _collection_lock(request, collection):
        for doc_id, name, meta, pieces in chunked:
            rows = [
                {
                    "doc_id": doc_id,
                    "chunk_index": position,
                    "text": piece,
                    "name": name or doc_id,
                    "source": str(meta.get("source", "") or ""),
                    "meta": meta,
                    "embedding": vectors[index + position],
                }
                for position, piece in enumerate(pieces)
            ]
            index += len(pieces)
            total_chunks += len(pieces)
            await run_in_threadpool(request.app.state.store.upsert_chunks, collection, doc_id, rows)
    return total_chunks


async def ingest(request: Request, body: IngestBody) -> dict[str, Any]:
    collection = _validate_collection(body.collection)
    settings: Settings = request.app.state.settings
    documents = body.documents
    started = time.monotonic()
    try:
        if len(documents) > MAX_DOCS_PER_REQUEST:
            raise HTTPException(
                status_code=400,
                detail=f"单次入库最多 {MAX_DOCS_PER_REQUEST} 个文档（agentatlas 每批 ≤10 个，正常不会触达）",
            )

        # 预校验 + 切块：任一文档超限整批拒绝，避免半批入库
        chunked: list[tuple[str, str, dict[str, Any], list[str]]] = []
        total_chars = 0
        for doc in documents:
            text = (doc.text or "").strip()
            if not text:
                chunked.append((doc.id, doc.name, doc.meta, []))  # 空文本 = 清除该文档旧块
                continue
            if len(text) > MAX_DOC_CHARS:
                raise HTTPException(
                    status_code=400,
                    detail=f"文档「{doc.name or doc.id}」{len(text)} 字符，超过单文档 {MAX_DOC_CHARS} 字符上限",
                )
            total_chars += len(text)
            pieces = chunk_text(text, size=settings.chunk_size, overlap=settings.chunk_overlap)
            chunked.append((doc.id, doc.name, doc.meta, pieces))

        total_chunks = await _embed_and_store(request, collection, chunked)
    except Exception as exc:
        await _log_analysis(
            request, started, origin="contract", action="ingest", status="error",
            collection=collection, error=_error_detail(exc),
        )
        raise

    await _log_analysis(
        request, started, origin="contract", action="ingest", status="ok",
        collection=collection, doc_count=len(documents), chunk_count=total_chunks,
        char_count=total_chars, strategy="default",
        size=settings.chunk_size, overlap=settings.chunk_overlap,
    )
    return {"ok": True, "indexed": len(documents), "chunks": total_chunks}


async def search(request: Request, body: SearchBody) -> dict[str, Any]:
    collection = _validate_collection(body.collection)
    query = (body.query or "").strip()
    started = time.monotonic()
    try:
        if not query:
            raise HTTPException(status_code=400, detail="检索词不能为空")
        top_k = body.topK if body.topK is not None else DEFAULT_TOP_K
        if not 1 <= top_k <= MAX_TOP_K:
            raise HTTPException(status_code=400, detail=f"topK 需在 1-{MAX_TOP_K} 之间，收到 {top_k}")

        embedder = get_embedder(request)
        vectors = await embedder.embed([query[:MAX_QUERY_CHARS]])
        hits = await run_in_threadpool(request.app.state.store.search, collection, vectors[0], top_k)
        hits.sort(key=lambda hit: hit["score"], reverse=True)
    except Exception as exc:
        await _log_analysis(
            request, started, origin="contract", action="search", status="error",
            collection=collection, query=query, error=_error_detail(exc),
        )
        raise

    await _log_analysis(
        request, started, origin="contract", action="search", status="ok",
        collection=collection, query=query, top_k=top_k, hit_count=len(hits),
    )
    return {
        "query": query,
        "hits": [
            {"text": hit["text"], "score": hit["score"], "name": hit["name"], "source": hit["source"]}
            for hit in hits
        ],
    }


async def reset(request: Request, body: ResetBody) -> dict[str, Any]:
    collection = _validate_collection(body.collection)
    await run_in_threadpool(request.app.state.store.reset, collection)
    return {"ok": True}


async def delete_docs(request: Request, body: DeleteBody) -> dict[str, Any]:
    collection = _validate_collection(body.collection)
    if not body.ids:
        raise HTTPException(status_code=400, detail="ids 不能为空：需要至少一个文档 id")
    await run_in_threadpool(request.app.state.store.delete_docs, collection, body.ids)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Web 管理界面路由（自用增强，不属于 agentatlas 契约；页面源码在 web/，
# 构建产物在 app/static/dist/，Docker 多阶段构建自动产出）
# ---------------------------------------------------------------------------
def _ui_dist(request: Request) -> Path:
    """dist 目录：测试可经 app.state.ui_dist_dir 注入替身（模式同 store/embedder/logs）。"""
    override = getattr(request.app.state, "ui_dist_dir", None)
    return override if override is not None else _UI_DIST_DIR


def _serve_dist_file(request: Request, relative: str) -> FileResponse:
    """从 dist 提供文件；路径穿越（../、绝对路径）一律 404，不回显盘符信息。"""
    root = _ui_dist(request).resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=404, detail="资源不存在")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="资源不存在")
    return FileResponse(target)


async def ui_page(request: Request) -> FileResponse:
    """管理页面入口：dist 缺失时给出中文构建指引（本地源码直跑场景）。"""
    if not _ui_dist(request).is_dir():
        raise HTTPException(
            status_code=503,
            detail="前端未构建：在 web/ 目录执行 npm install && npm run build 后重启服务，"
            "或使用 docker compose up -d --build（自动构建前端）",
        )
    return _serve_dist_file(request, "index.html")


async def ui_assets(request: Request, asset_path: str) -> FileResponse:
    """dist 静态资源兜底路由（/ui/assets/* 等）；必须注册在 /ui/logs 之后。"""
    return _serve_dist_file(request, asset_path)


async def ui_ingest(
    request: Request,
    collection: str = Form(...),
    strategy: str = Form(STRATEGY_FIXED),
    size: int | None = Form(None),
    overlap: int | None = Form(None),
    context_chars: int | None = Form(None),
    text: str = Form(""),
    files: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    """上传文件/粘贴文本 → 服务端解析 → 按所选策略切块 → 向量化入库。

    解析在服务端统一做（parsers.py），四种格式走同一套切块与检索管线；
    文件名消毒成 doc_id，同名重传靠幂等覆盖天然去重。
    """
    settings: Settings = request.app.state.settings
    collection = _validate_collection(collection)
    started = time.monotonic()
    try:
        strategy, size, overlap, context_chars = _validate_strategy_params(
            strategy, size, overlap, context_chars, settings
        )
        if not files and not (text or "").strip():
            raise HTTPException(status_code=400, detail="请选择要上传的文件，或在文本框粘贴内容")
        if len(files) > MAX_UI_FILES:
            raise HTTPException(status_code=400, detail=f"单次最多上传 {MAX_UI_FILES} 个文件")

        # 读取字节并限额（总量超限整批拒绝，避免半批入库）
        uploads: list[tuple[str, bytes]] = []
        total_bytes = 0
        for file in files:
            data = await file.read()
            total_bytes += len(data)
            if total_bytes > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"上传文件总量 {total_bytes} 字节，超过 {MAX_UPLOAD_BYTES} 字节上限，请分批上传",
                )
            uploads.append((file.filename or "", data))

        # 解析 + 按策略切块；解析是 CPU 密集（PDF/DOCX），丢线程池避免阻塞事件循环
        chunked: list[tuple[str, str, dict[str, Any], list[str]]] = []
        docs_report: list[dict[str, Any]] = []
        total_chars = 0
        used_ids: set[str] = set()
        for index, (filename, data) in enumerate(uploads):
            parsed = await run_in_threadpool(parse_document, filename, data)
            if len(parsed) > MAX_DOC_CHARS:
                raise HTTPException(
                    status_code=400,
                    detail=f"文件「{filename}」解析出 {len(parsed)} 字符，超过单文档 {MAX_DOC_CHARS} 字符上限",
                )
            total_chars += len(parsed)
            if total_chars > MAX_UI_TOTAL_CHARS:
                raise HTTPException(
                    status_code=400,
                    detail=f"本次上传解析后共 {total_chars} 字符，超过 {MAX_UI_TOTAL_CHARS} 字符上限，请分批上传",
                )
            doc_id = _doc_id_from_filename(filename, index, used_ids)
            pieces = chunk_text_by_strategy(parsed, strategy, size=size, overlap=overlap, context_chars=context_chars)
            chunked.append((doc_id, filename, {"source": filename}, pieces))
            docs_report.append({"id": doc_id, "name": filename, "chars": len(parsed), "chunks": len(pieces)})

        # 粘贴文本作为一个独立文档（id 带时间戳，避免与文件 doc_id 冲突）
        pasted = (text or "").strip()
        if pasted:
            if len(pasted) > MAX_DOC_CHARS:
                raise HTTPException(
                    status_code=400,
                    detail=f"粘贴文本 {len(pasted)} 字符，超过单文档 {MAX_DOC_CHARS} 字符上限",
                )
            total_chars += len(pasted)
            doc_id = f"pasted-{int(time.time())}"
            pieces = chunk_text_by_strategy(pasted, strategy, size=size, overlap=overlap, context_chars=context_chars)
            chunked.append((doc_id, "粘贴文本", {"source": "粘贴文本"}, pieces))
            docs_report.append({"id": doc_id, "name": "粘贴文本", "chars": len(pasted), "chunks": len(pieces)})

        total_chunks = await _embed_and_store(request, collection, chunked)
    except ParseError as exc:
        await _log_analysis(
            request, started, origin="ui", action="ui_ingest", status="error",
            collection=collection, strategy=strategy, size=size,
            overlap=overlap, context_chars=context_chars, error=str(exc),
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        await _log_analysis(
            request, started, origin="ui", action="ui_ingest", status="error",
            collection=collection, strategy=strategy, size=size,
            overlap=overlap, context_chars=context_chars, error=_error_detail(exc),
        )
        raise

    await _log_analysis(
        request, started, origin="ui", action="ui_ingest", status="ok",
        collection=collection, doc_count=len(chunked), chunk_count=total_chunks,
        char_count=total_chars, strategy=strategy, size=size,
        overlap=overlap, context_chars=context_chars,
    )
    return {"ok": True, "indexed": len(chunked), "chunks": total_chunks, "docs": docs_report}


async def ui_logs(request: Request, limit: int = 50, offset: int = 0, action: str = "") -> dict[str, Any]:
    """分析日志分页查询；未配置 LOGS_PG_DSN 时明确告知怎么启用。"""
    if not 1 <= limit <= MAX_LOG_LIMIT:
        raise HTTPException(status_code=400, detail=f"limit 需在 1-{MAX_LOG_LIMIT} 之间，收到 {limit}")
    if offset < 0:
        raise HTTPException(status_code=400, detail=f"offset 不能为负数，收到 {offset}")
    if action and action not in ("ingest", "search", "ui_ingest"):
        raise HTTPException(status_code=400, detail=f"action 只支持 ingest / search / ui_ingest，收到「{action}」")

    logs = request.app.state.logs
    if logs is None:
        raise HTTPException(
            status_code=503,
            detail="分析日志未启用：请在 .env 配置 LOGS_PG_DSN（PostgreSQL 连接串）后重启服务",
        )
    items, total = await run_in_threadpool(logs.query, limit, offset, action or None)
    return {"total": total, "items": items}


# ---------------------------------------------------------------------------
# 应用工厂
# ---------------------------------------------------------------------------
@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    if not settings.embedding_base_url:
        logger.warning("EMBEDDING_BASE_URL 未配置：/ingest 与 /search 会返回 502（探活 / 不受影响）")
    if not settings.rag_api_key:
        logger.warning("RAG_API_KEY 未配置：接口不鉴权，仅建议本机自用场景")
    if not settings.logs_pg_dsn:
        logger.warning("LOGS_PG_DSN 未配置：分析日志功能关闭（/ui/logs 会返回 503，调用不记录日志）")
    yield
    embedder = getattr(app.state, "embedder", None)
    if isinstance(embedder, OpenAIEmbeddingClient):
        await embedder.aclose()
    logs = getattr(app.state, "logs", None)
    if isinstance(logs, PgLogStore):
        await run_in_threadpool(logs.close)


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(EmbeddingError)
    async def on_embedding_error(request: Request, exc: EmbeddingError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(MilvusDimMismatch)
    async def on_dim_mismatch(request: Request, exc: MilvusDimMismatch) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(MilvusUnavailable)
    async def on_milvus_down(request: Request, exc: MilvusUnavailable) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(LogsUnavailable)
    async def on_logs_down(request: Request, exc: LogsUnavailable) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})


def _install_body_limit(app: FastAPI) -> None:
    @app.middleware("http")
    async def limit_body(request: Request, call_next: Any) -> Any:
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            return JSONResponse(
                status_code=413,
                content={"detail": f"请求体超过 {MAX_BODY_BYTES} 字节上限（契约单批 ≤600k 字符；UI 上传请分批）"},
            )
        return await call_next(request)


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings()
    app = FastAPI(title="agentatlas-rag", version=SERVICE_VERSION, lifespan=_lifespan)
    app.state.settings = resolved
    app.state.store = MilvusStore(
        resolved.milvus_uri,
        user=resolved.milvus_user,
        password=resolved.milvus_password,
    )
    app.state.embedder = (
        OpenAIEmbeddingClient(
            base_url=resolved.embedding_base_url,
            api_key=resolved.embedding_api_key,
            model=resolved.embedding_model,
            timeout_s=resolved.embedding_timeout_s,
            batch_size=resolved.embedding_batch_size,
        )
        if resolved.embedding_base_url
        else None
    )
    # 分析日志：配置 LOGS_PG_DSN 才启用；None 时 _log_analysis 直接跳过
    app.state.logs = PgLogStore(resolved.logs_pg_dsn) if resolved.logs_pg_dsn else None
    app.state.collection_locks = {}

    _install_error_handlers(app)
    _install_body_limit(app)
    app.get("/")(root)
    app.post("/ingest", dependencies=[Depends(require_auth)])(ingest)
    app.post("/search", dependencies=[Depends(require_auth)])(search)
    app.post("/reset", dependencies=[Depends(require_auth)])(reset)
    app.post("/delete", dependencies=[Depends(require_auth)])(delete_docs)
    app.get("/ui")(ui_page)
    app.post("/ui/ingest", dependencies=[Depends(require_auth)])(ui_ingest)
    app.get("/ui/logs", dependencies=[Depends(require_auth)])(ui_logs)
    # dist 静态资源兜底：必须注册在 /ui /ui/logs 之后，显式路由优先命中
    app.get("/ui/{asset_path:path}")(ui_assets)
    return app


app = create_app()
