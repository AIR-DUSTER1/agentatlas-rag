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

鉴权：配置 RAG_API_KEY 后校验 Authorization: Bearer <key>（常数时间比较）；
未配置则放行 —— 仅限本机自用场景。

错误映射（消息全部中文，agentatlas 会把非 2xx 的 detail 原文带回给模型与面板）：
  400 参数问题 / 401 鉴权失败 / 409 维度不匹配 / 413 请求体超限 /
  502 embedding 上游失败 / 503 Milvus 不可用

测试注入点：app.state.embedder / app.state.store 可整体替换为假实现
（见 tests/fakes.py），契约测试不依赖真实 Milvus 与 embedding API。
"""

import asyncio
import hmac
import logging
import re
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .chunking import chunk_text
from .config import Settings
from .embedding import EmbeddingError, OpenAIEmbeddingClient
from .store import MilvusDimMismatch, MilvusStore, MilvusUnavailable

logger = logging.getLogger("agentatlas-rag")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

SERVICE_VERSION = "0.1.0"

# 服务侧限额（镜像 agentatlas 上限：每批 ≤10 文档且 ≤600k 字符、搜索摘要 4k 截断）
MAX_DOC_CHARS = 400_000
MAX_DOCS_PER_REQUEST = 50
MAX_TOP_K = 50
MAX_QUERY_CHARS = 4_000
MAX_BODY_BYTES = 12_000_000
DEFAULT_TOP_K = 5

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
        "embedding_model": settings.embedding_model,
        "milvus_uri": settings.milvus_uri,
        "chunk": {"size": settings.chunk_size, "overlap": settings.chunk_overlap},
        "auth": "enabled" if settings.rag_api_key else "disabled",
    }


async def ingest(request: Request, body: IngestBody) -> dict[str, Any]:
    collection = _validate_collection(body.collection)
    settings: Settings = request.app.state.settings
    documents = body.documents
    if len(documents) > MAX_DOCS_PER_REQUEST:
        raise HTTPException(
            status_code=400,
            detail=f"单次入库最多 {MAX_DOCS_PER_REQUEST} 个文档（agentatlas 每批 ≤10 个，正常不会触达）",
        )

    # 预校验 + 切块：任一文档超限整批拒绝，避免半批入库
    chunked: list[tuple[IngestDocument, list[str]]] = []
    for doc in documents:
        text = (doc.text or "").strip()
        if not text:
            chunked.append((doc, []))  # 空文本 = 清除该文档旧块
            continue
        if len(text) > MAX_DOC_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"文档「{doc.name or doc.id}」{len(text)} 字符，超过单文档 {MAX_DOC_CHARS} 字符上限",
            )
        chunked.append((doc, chunk_text(text, size=settings.chunk_size, overlap=settings.chunk_overlap)))

    # 全部块一次向量化（embedding 客户端内部再分批）
    all_texts = [piece for _, pieces in chunked for piece in pieces]
    embedder = get_embedder(request)
    vectors = await embedder.embed(all_texts)
    if vectors:
        dim = len(vectors[0])
        await run_in_threadpool(request.app.state.store.ensure_collection, collection, dim)

    total_chunks = 0
    index = 0
    async with _collection_lock(request, collection):
        for doc, pieces in chunked:
            rows = [
                {
                    "doc_id": doc.id,
                    "chunk_index": position,
                    "text": piece,
                    "name": doc.name or doc.id,
                    "source": str(doc.meta.get("source", "") or ""),
                    "meta": doc.meta,
                    "embedding": vectors[index + position],
                }
                for position, piece in enumerate(pieces)
            ]
            index += len(pieces)
            total_chunks += len(pieces)
            await run_in_threadpool(request.app.state.store.upsert_chunks, collection, doc.id, rows)

    return {"ok": True, "indexed": len(documents), "chunks": total_chunks}


async def search(request: Request, body: SearchBody) -> dict[str, Any]:
    collection = _validate_collection(body.collection)
    query = (body.query or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="检索词不能为空")
    top_k = body.topK if body.topK is not None else DEFAULT_TOP_K
    if not 1 <= top_k <= MAX_TOP_K:
        raise HTTPException(status_code=400, detail=f"topK 需在 1-{MAX_TOP_K} 之间，收到 {top_k}")

    embedder = get_embedder(request)
    vectors = await embedder.embed([query[:MAX_QUERY_CHARS]])
    hits = await run_in_threadpool(request.app.state.store.search, collection, vectors[0], top_k)
    hits.sort(key=lambda hit: hit["score"], reverse=True)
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
# 应用工厂
# ---------------------------------------------------------------------------
@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    if not settings.embedding_base_url:
        logger.warning("EMBEDDING_BASE_URL 未配置：/ingest 与 /search 会返回 502（探活 / 不受影响）")
    if not settings.rag_api_key:
        logger.warning("RAG_API_KEY 未配置：接口不鉴权，仅建议本机自用场景")
    yield
    embedder = getattr(app.state, "embedder", None)
    if isinstance(embedder, OpenAIEmbeddingClient):
        await embedder.aclose()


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


def _install_body_limit(app: FastAPI) -> None:
    @app.middleware("http")
    async def limit_body(request: Request, call_next: Any) -> Any:
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            return JSONResponse(
                status_code=413,
                content={"detail": f"请求体超过 {MAX_BODY_BYTES} 字节上限（agentatlas 单批入库 ≤600k 字符，正常不会触达）"},
            )
        return await call_next(request)


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings()
    app = FastAPI(title="agentatlas-rag", version=SERVICE_VERSION, lifespan=_lifespan)
    app.state.settings = resolved
    app.state.store = MilvusStore(resolved.milvus_uri)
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
    app.state.collection_locks = {}

    _install_error_handlers(app)
    _install_body_limit(app)
    app.get("/")(root)
    app.post("/ingest", dependencies=[Depends(require_auth)])(ingest)
    app.post("/search", dependencies=[Depends(require_auth)])(search)
    app.post("/reset", dependencies=[Depends(require_auth)])(reset)
    app.post("/delete", dependencies=[Depends(require_auth)])(delete_docs)
    return app


app = create_app()
