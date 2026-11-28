"""
============================================================
test_auth.py — Bearer 鉴权契约
============================================================
RAG_API_KEY 配置后：缺头 / 错 Key → 401，正确 → 200；
未配置：不鉴权（本机自用）；探活 GET / 永远不鉴权。
"""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.fakes import FakeEmbedder, FakeStore


def make_client(rag_api_key: str) -> TestClient:
    settings = Settings(
        rag_api_key=rag_api_key,
        embedding_base_url="http://embedding.fake/v1",
        chunk_size=64,
        chunk_overlap=8,
    )
    application = create_app(settings)
    application.state.store = FakeStore()
    application.state.embedder = FakeEmbedder(dim=8)
    return TestClient(application)


def _search(client: TestClient, headers: dict[str, str] | None = None):
    return client.post(
        "/search",
        json={"collection": "default", "query": "任意"},
        headers=headers or {},
    )


def test_未配置Key时放行():
    client = make_client(rag_api_key="")
    assert _search(client).status_code == 200


def test_配置Key后缺头与错Key都是401且中文提示():
    client = make_client(rag_api_key="secret-key")
    missing = _search(client)
    assert missing.status_code == 401
    assert "Bearer" in missing.json()["detail"]

    wrong = _search(client, headers={"Authorization": "Bearer wrong-key"})
    assert wrong.status_code == 401


def test_正确Key放行():
    client = make_client(rag_api_key="secret-key")
    ok = _search(client, headers={"Authorization": "Bearer secret-key"})
    assert ok.status_code == 200


def test_探活不受鉴权影响():
    client = make_client(rag_api_key="secret-key")
    assert client.get("/").status_code == 200
