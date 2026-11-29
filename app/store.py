"""
============================================================
store.py — Milvus 向量存储封装（pymilvus ORM）
============================================================
- 逻辑集合 → Milvus 集合名：agentatlas_<消毒后的集合名>。"agent-routing"
  等带连字符的名字会把非 [A-Za-z0-9_] 字符替换为下划线；Milvus 集合名
  只允许字母 / 数字 / 下划线且首字符不能是数字；
- schema：pk(自增) / doc_id / chunk_index / text / name / source / meta(JSON) /
  embedding(FLOAT_VECTOR, HNSW + COSINE)。COSINE 的 score 越大越相似，
  与 agentatlas retrieve_docs 的降序排序语义一致；
- 幂等 upsert：同一 doc_id 先删旧块再插入 —— agentatlas 路由层
  （agent-routing 集合）「同 id 覆盖重建」依赖此语义；
- 维度守卫：已存在集合的向量维度与本次 embedding 维度不一致时抛
  MilvusDimMismatch，提示清空重建（agentatlas 知识库面板「清空」后重新入库）。

全部为同步阻塞调用：FastAPI 侧必须用 run_in_threadpool 调用，避免卡事件循环。
"""

import re
import threading
from typing import Any

from pymilvus import Collection, CollectionSchema, DataType, FieldSchema, connections, utility

COLLECTION_PREFIX = "agentatlas_"
_TEXT_MAX = 8_192    # 单块文本上限（切块目标 ~500 字符 + 标题前缀，留足余量）
_NAME_MAX = 512
_DOC_ID_MAX = 64     # agentatlas 用 randomUUID（36 字符），留余量

_MILVUS_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class MilvusUnavailable(RuntimeError):
    """Milvus 连接 / 操作失败（中文消息，main.py 转 503）。"""


class MilvusDimMismatch(RuntimeError):
    """向量维度与既有集合不一致（main.py 转 409，提示清空重建）。"""


def collection_name(logical: str) -> str:
    """逻辑集合名 → Milvus 集合名（字符消毒 + 固定前缀，避免与库内其他集合冲突）。"""
    safe = re.sub(r"[^A-Za-z0-9_]", "_", (logical or "").strip())
    if not safe or not _MILVUS_NAME_RE.match(safe):
        safe = f"c_{safe}"
    return f"{COLLECTION_PREFIX}{safe}"


def _escape_expr(value: str) -> str:
    """Milvus 布尔表达式字符串转义：doc_id / ids 来自请求，不能原样拼接。"""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _clamp_text(value: str) -> str:
    return value if len(value) <= _TEXT_MAX else value[:_TEXT_MAX]


class MilvusStore:
    """线程级互斥保护同集合的 delete→insert 顺序；连接懒建立。"""

    def __init__(self, uri: str, user: str = "", password: str = "") -> None:
        self._uri = uri
        # 服务端开启鉴权（AUTHORIZATIONENABLED=true）时必须带凭据；
        # 未配置则匿名连接，仅适用于本机无鉴权的 compose 形态
        self._user = user
        self._password = password
        self._connected = False
        self._lock = threading.Lock()

    # ---- 连接 ----
    def _ensure_connection(self) -> None:
        if self._connected:
            return
        try:
            connections.connect(uri=self._uri, user=self._user, password=self._password)
        except Exception as exc:  # pymilvus 各版本异常类型不同，统一收口
            raise MilvusUnavailable(
                f"无法连接 Milvus（{self._uri}）：{exc}；请检查服务是否启动、"
                "MILVUS_URI / MILVUS_USER / MILVUS_PASSWORD 是否正确"
            ) from exc
        self._connected = True

    def _get_collection(self, logical: str) -> Collection | None:
        self._ensure_connection()
        name = collection_name(logical)
        if not utility.has_collection(name):
            return None
        return Collection(name)

    @staticmethod
    def _vector_dim(collection: Collection) -> int:
        for field in collection.schema.fields:
            if field.name == "embedding":
                return int(field.params["dim"])
        raise MilvusUnavailable("Milvus 集合缺少 embedding 字段：schema 异常，请清空重建")

    # ---- 建集合 / 维度守卫 ----
    def ensure_collection(self, logical: str, dim: int) -> str:
        self._ensure_connection()
        name = collection_name(logical)
        if utility.has_collection(name):
            existing = self._vector_dim(Collection(name))
            if existing != dim:
                raise MilvusDimMismatch(
                    f"集合「{logical}」已存在但向量维度是 {existing}，当前 embedding 模型维度是 {dim}："
                    "请在 agentatlas 知识库面板清空该集合后重新入库"
                )
            return name
        fields = [
            FieldSchema("pk", DataType.INT64, is_primary=True, auto_id=True),
            FieldSchema("doc_id", DataType.VARCHAR, max_length=_DOC_ID_MAX),
            FieldSchema("chunk_index", DataType.INT16),
            FieldSchema("text", DataType.VARCHAR, max_length=_TEXT_MAX),
            FieldSchema("name", DataType.VARCHAR, max_length=_NAME_MAX),
            FieldSchema("source", DataType.VARCHAR, max_length=_NAME_MAX),
            FieldSchema("meta", DataType.JSON),
            FieldSchema("embedding", DataType.FLOAT_VECTOR, dim=dim),
        ]
        schema = CollectionSchema(fields, description=f"agentatlas RAG collection: {logical}")
        collection = Collection(name, schema)
        collection.create_index(
            "embedding",
            {"index_type": "HNSW", "metric_type": "COSINE", "params": {"M": 16, "efConstruction": 200}},
        )
        return name

    # ---- 写入 ----
    def upsert_chunks(self, logical: str, doc_id: str, rows: list[dict[str, Any]]) -> int:
        """按 doc_id 幂等覆盖：先删旧块再插入新块；rows 为空表示仅删除。"""
        self._ensure_connection()
        name = collection_name(logical)
        if not utility.has_collection(name):
            if not rows:
                return 0  # 文档清空成空文本且集合从未建立：无事可做
            raise MilvusUnavailable(f"集合「{logical}」不存在：入库前必须先 ensure_collection")
        collection = Collection(name)
        doc_id = doc_id[:_DOC_ID_MAX]
        with self._lock:
            # Milvus 3.x 的 delete 要求集合处于加载态（insert 不要求）；
            # load 幂等，已加载时是轻量 RPC，代价可忽略
            collection.load()
            collection.delete(f'doc_id == "{_escape_expr(doc_id)}"')
            if rows:
                data = [
                    {
                        "doc_id": doc_id,
                        "chunk_index": int(row.get("chunk_index", 0)),
                        "text": _clamp_text(str(row.get("text", ""))),
                        "name": str(row.get("name", ""))[:_NAME_MAX],
                        "source": str(row.get("source", ""))[:_NAME_MAX],
                        "meta": row.get("meta") or {},
                        "embedding": row["embedding"],
                    }
                    for row in rows
                ]
                collection.insert(data)
            collection.flush()  # 保证删除与插入立即对后续 search 可见
        return len(rows)

    # ---- 检索 ----
    def search(self, logical: str, vector: list[float], top_k: int) -> list[dict[str, Any]]:
        self._ensure_connection()
        name = collection_name(logical)
        if not utility.has_collection(name):
            return []  # 集合不存在 = 还没有知识，交给上层返回空 hits
        collection = Collection(name)
        existing = self._vector_dim(collection)
        if existing != len(vector):
            raise MilvusDimMismatch(
                f"集合「{logical}」向量维度是 {existing}，查询向量维度是 {len(vector)}："
                "embedding 模型可能已更换，请在知识库面板清空该集合后重新入库"
            )
        collection.load()
        results = collection.search(
            data=[vector],
            anns_field="embedding",
            param={"metric_type": "COSINE", "params": {"ef": 128}},
            limit=top_k,
            output_fields=["text", "name", "source", "meta"],
        )
        hits: list[dict[str, Any]] = []
        for row in results[0]:
            entity = row.entity
            hits.append(
                {
                    "text": entity.get("text") or "",
                    "name": entity.get("name") or "",
                    "source": entity.get("source") or "",
                    "meta": entity.get("meta") or {},
                    "score": float(row.score),
                }
            )
        return hits

    # ---- 删除 / 清空 ----
    def delete_docs(self, logical: str, ids: list[str]) -> int:
        self._ensure_connection()
        name = collection_name(logical)
        if not utility.has_collection(name):
            return 0
        collection = Collection(name)
        escaped = ", ".join(f'"{_escape_expr(item[:_DOC_ID_MAX])}"' for item in ids)
        with self._lock:
            collection.delete(f"doc_id in [{escaped}]")
            collection.flush()
        return len(ids)

    def reset(self, logical: str) -> None:
        self._ensure_connection()
        name = collection_name(logical)
        if utility.has_collection(name):
            utility.drop_collection(name)
