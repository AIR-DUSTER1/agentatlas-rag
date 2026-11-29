"""
============================================================
test_milvus_integration.py — 真实 Milvus 集成测试（可选）
============================================================
默认跳过；设置环境变量 RAG_TEST_MILVUS_URI（如 http://127.0.0.1:19530）
后才会执行；服务端开鉴权时再配 RAG_TEST_MILVUS_USER / RAG_TEST_MILVUS_PASSWORD。
用确定性假向量（不依赖 embedding API），验证 MilvusStore 的
建集合 / 幂等覆盖 / 检索 / 维度守卫 / 清空全链路。
"""

import os

import pytest

from app.store import MilvusDimMismatch, MilvusStore

MILVUS_URI = os.environ.get("RAG_TEST_MILVUS_URI", "")
MILVUS_USER = os.environ.get("RAG_TEST_MILVUS_USER", "")
MILVUS_PASSWORD = os.environ.get("RAG_TEST_MILVUS_PASSWORD", "")

pytestmark = pytest.mark.skipif(not MILVUS_URI, reason="未设置 RAG_TEST_MILVUS_URI，跳过真实 Milvus 集成测试")

# 4 维确定性向量：e1 与 e1_query 同向，e2 与其正交
E1 = [1.0, 0.0, 0.0, 0.0]
E1_QUERY = [2.0, 0.0, 0.0, 0.0]
E2 = [0.0, 1.0, 0.0, 0.0]


@pytest.fixture()
def store() -> MilvusStore:
    return MilvusStore(MILVUS_URI, user=MILVUS_USER, password=MILVUS_PASSWORD)


def test_入库检索幂等覆盖清空全链路(store: MilvusStore):
    logical = "pytest-roundtrip"
    try:
        store.ensure_collection(logical, 4)
        store.upsert_chunks(
            logical,
            "doc-1",
            [
                {"text": "旧文本甲", "name": "a.md", "source": "docs/a.md", "meta": {}, "embedding": E1, "chunk_index": 0},
                {"text": "另一块乙", "name": "a.md", "source": "docs/a.md", "meta": {}, "embedding": E2, "chunk_index": 1},
            ],
        )
        hits = store.search(logical, E1_QUERY, 5)
        assert hits, "同向向量必须命中"
        assert hits[0]["text"] == "旧文本甲"
        assert hits[0]["score"] == pytest.approx(1.0, abs=1e-6), "COSINE 同向得分应为 1"

        # 同 doc_id 再入库 = 覆盖：旧块全部消失
        store.upsert_chunks(
            logical,
            "doc-1",
            [{"text": "新文本丙", "name": "a.md", "source": "docs/a.md", "meta": {}, "embedding": E1, "chunk_index": 0}],
        )
        texts = {hit["text"] for hit in store.search(logical, E1_QUERY, 5)}
        assert "旧文本甲" not in texts
        assert "新文本丙" in texts

        # 按 doc_id 删除
        assert store.delete_docs(logical, ["doc-1"]) == 1
        assert store.search(logical, E1_QUERY, 5) == []
    finally:
        store.reset(logical)


def test_维度不一致在入库与检索两端都被拦下(store: MilvusStore):
    logical = "pytest-dim-guard"
    try:
        store.ensure_collection(logical, 4)
        with pytest.raises(MilvusDimMismatch):
            store.ensure_collection(logical, 8)
        with pytest.raises(MilvusDimMismatch):
            store.search(logical, [0.1, 0.2, 0.3], 5)
    finally:
        store.reset(logical)


def test_不存在的集合检索返回空(store: MilvusStore):
    assert store.search("pytest-never-created", E1, 5) == []
