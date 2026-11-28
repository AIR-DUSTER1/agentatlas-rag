"""
============================================================
test_contract.py — HTTP 契约形状测试（假 embedding + 内存 store）
============================================================
锁定 agentatlas（src/server/rag.ts）依赖的对外行为：
响应字段形状、同 id 幂等覆盖、空文本清除旧块、限额与中文错误、
探活自述、删除与清空。不依赖真实 Milvus / embedding API。
"""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.fakes import FakeEmbedder, FakeStore

LONG_TEXT = "# 项目手册\n\n" + "agentatlas 是本地优先的 Agent 工作台，支持知识库检索。\n\n" * 20


def make_client(rag_api_key: str = "") -> tuple[TestClient, FakeStore, FakeEmbedder]:
    settings = Settings(
        rag_api_key=rag_api_key,
        milvus_uri="http://127.0.0.1:19530",
        embedding_base_url="http://embedding.fake/v1",
        embedding_model="fake-model",
        chunk_size=64,
        chunk_overlap=8,
    )
    application = create_app(settings)
    store = FakeStore()
    embedder = FakeEmbedder(dim=8)
    application.state.store = store
    application.state.embedder = embedder
    return TestClient(application), store, embedder


def test_探活返回自述信息且不鉴权():
    client, _, _ = make_client(rag_api_key="secret")
    response = client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "agentatlas-rag"
    assert body["auth"] == "enabled"
    assert "/ingest" in body["contract"]


def test_入库响应形状与切块计数():
    client, _, _ = make_client()
    response = client.post(
        "/ingest",
        json={"collection": "default", "documents": [{"id": "d1", "name": "a.md", "text": LONG_TEXT}]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {"ok": True, "indexed": 1, "chunks": body["chunks"]}
    assert body["chunks"] >= 2, "长文本必须切成多块"


def test_检索响应形状与降序分数():
    client, _, _ = make_client()
    client.post("/ingest", json={"collection": "default", "documents": [{"id": "d1", "name": "a.md", "text": LONG_TEXT}]})
    response = client.post("/search", json={"collection": "default", "query": "agentatlas 工作台", "topK": 3})
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "agentatlas 工作台"
    hits = body["hits"]
    assert 0 < len(hits) <= 3
    for hit in hits:
        assert set(hit.keys()) == {"text", "score", "name", "source"}
    scores = [hit["score"] for hit in hits]
    assert scores == sorted(scores, reverse=True), "hits 必须按 score 降序（retrieve_docs 依赖此语义）"
    assert hits[0]["name"] == "a.md"


def test_同id再次入库是覆盖而不是追加():
    client, store, _ = make_client()
    for version, marker in (("v1", "版本甲独有的内容"), ("v2", "版本乙独有的内容")):
        client.post(
            "/ingest",
            json={"collection": "default", "documents": [{"id": "same-id", "name": "b.md", "text": marker + "\n\n" + version}]},
        )
    rows = store.data["default"]["same-id"]
    assert rows, "覆盖后仍有块"
    assert all("版本甲" not in row["text"] for row in rows), "旧版本的块必须被删除"


def test_空文本入库清除旧块():
    client, store, _ = make_client()
    client.post("/ingest", json={"collection": "default", "documents": [{"id": "d1", "name": "a.md", "text": "旧内容" * 10}]})
    response = client.post("/ingest", json={"collection": "default", "documents": [{"id": "d1", "name": "a.md", "text": ""}]})
    assert response.status_code == 200
    assert store.data["default"]["d1"] == [], "空文本 = 删除该文档全部旧块"


def test_参数校验错误都是中文():
    client, _, _ = make_client()
    cases = [
        ({"collection": "default", "query": "   "}, "检索词"),
        ({"collection": "default", "query": "q", "topK": 0}, "topK"),
        ({"collection": "default", "query": "q", "topK": 99}, "topK"),
        ({"collection": "不合法 名字", "query": "q"}, "集合名"),
    ]
    for payload, keyword in cases:
        response = client.post("/search", json=payload)
        assert response.status_code == 400, payload
        assert keyword in response.json()["detail"]


def test_单文档超限整批拒绝():
    client, _, _ = make_client()
    response = client.post(
        "/ingest",
        json={"collection": "default", "documents": [{"id": "d1", "name": "big.md", "text": "超" * 401_000}]},
    )
    assert response.status_code == 400
    assert "字符上限" in response.json()["detail"]


def test_删除与清空():
    client, store, _ = make_client()
    client.post("/ingest", json={"collection": "default", "documents": [{"id": "d1", "name": "a.md", "text": "内容" * 20}]})

    response = client.post("/delete", json={"collection": "default", "ids": ["d1"]})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "d1" not in store.data["default"]

    client.post("/ingest", json={"collection": "default", "documents": [{"id": "d2", "name": "a.md", "text": "内容" * 20}]})
    response = client.post("/reset", json={"collection": "default"})
    assert response.status_code == 200
    assert store.data["default"] == {}
    assert "default" in store.dropped


def test_空ids与超量文档拒绝():
    client, _, _ = make_client()
    response = client.post("/delete", json={"collection": "default", "ids": []})
    assert response.status_code == 400
    assert "ids" in response.json()["detail"]

    documents = [{"id": f"d{i}", "name": "x.md", "text": "内容"} for i in range(51)]
    response = client.post("/ingest", json={"collection": "default", "documents": documents})
    assert response.status_code == 400
    assert "单次入库" in response.json()["detail"]
