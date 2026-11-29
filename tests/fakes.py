"""
============================================================
fakes.py — 测试替身（无网络 / 无 Milvus / 无 PG 的契约测试）
============================================================
FakeEmbedder 用 md5 派生固定维度向量（确定性，断言可复现）；
FakeStore 用内存 dict 实现 store.py 的同签名接口，按余弦相似度排序；
FakeLogStore 用内存 list 实现 logs.py 的同签名接口。
替身唯一来源：所有测试从这里拿替身，不要各写各的。
"""

import hashlib
import math
from typing import Any


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class FakeEmbedder:
    """确定性假 embedding：文本 md5 摘要派生 dim 维向量。"""

    def __init__(self, dim: int = 8) -> None:
        self.dim = dim
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.md5(text.encode("utf-8")).digest()
            vectors.append([byte / 255.0 for byte in digest[: self.dim]])
        return vectors


class FakeStore:
    """内存向量库：方法签名与 MilvusStore 完全一致。"""

    def __init__(self) -> None:
        # logical collection -> {doc_id -> [rows]}
        self.data: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self.dims: dict[str, int] = {}
        self.dropped: list[str] = []

    def ensure_collection(self, logical: str, dim: int) -> str:
        self.data.setdefault(logical, {})
        self.dims[logical] = dim
        return logical

    def upsert_chunks(self, logical: str, doc_id: str, rows: list[dict[str, Any]]) -> int:
        collection = self.data.setdefault(logical, {})
        collection[doc_id] = [dict(row) for row in rows]
        return len(rows)

    def search(self, logical: str, vector: list[float], top_k: int) -> list[dict[str, Any]]:
        collection = self.data.get(logical, {})
        scored: list[dict[str, Any]] = []
        for rows in collection.values():
            for row in rows:
                scored.append(
                    {
                        "text": row.get("text", ""),
                        "name": row.get("name", ""),
                        "source": row.get("source", ""),
                        "meta": row.get("meta", {}),
                        "score": cosine(vector, row["embedding"]),
                    }
                )
        scored.sort(key=lambda hit: hit["score"], reverse=True)
        return scored[:top_k]

    def delete_docs(self, logical: str, ids: list[str]) -> int:
        collection = self.data.get(logical, {})
        removed = 0
        for doc_id in ids:
            if doc_id in collection:
                del collection[doc_id]
                removed += 1
        return removed

    def reset(self, logical: str) -> None:
        self.dropped.append(logical)
        self.data[logical] = {}


class FakeLogStore:
    """内存分析日志：方法签名与 PgLogStore 完全一致（append / query / close）。"""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.closed = False

    def append(self, entry: dict[str, Any]) -> None:
        # 补上 PG 版由数据库生成的 id / ts，保持 query 返回形态一致
        row = {"id": len(self.entries) + 1, "ts": "2026-01-01T00:00:00+00:00"}
        row.update(entry)
        self.entries.append(row)

    def query(
        self, limit: int = 50, offset: int = 0, action: str | None = None
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [e for e in self.entries if action is None or e.get("action") == action]
        rows.reverse()  # 倒序：最新在前，与 PG 版语义一致
        return rows[offset : offset + limit], len(rows)

    def close(self) -> None:
        self.closed = True
