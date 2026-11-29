"""
============================================================
test_ui.py — Web 管理界面端点测试（假 embedding + 内存 store + 内存日志）
============================================================
锁定 /ui dist 托管（页面/资源/穿越防护/缺失指引）、/ui/ingest 的鉴权 /
限额 / 中文错误 / 策略生效 / 幂等覆盖 / 分析日志写入，以及 /ui/logs 的
分页过滤与未启用 503。不依赖真实 Milvus / embedding API / PG / npm 构建
（dist 经 app.state.ui_dist_dir 注入替身目录）。
"""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.fakes import FakeEmbedder, FakeLogStore, FakeStore


def make_client(
    rag_api_key: str = "", with_logs: bool = True, dist_dir: Path | None = None
):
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
    logs = FakeLogStore()
    application.state.store = store
    application.state.embedder = embedder
    application.state.logs = logs if with_logs else None
    if dist_dir is not None:
        application.state.ui_dist_dir = dist_dir
    return TestClient(application), store, embedder, logs


def _build_dist(tmp_path: Path) -> Path:
    """造一个最小 dist 替身：index.html + assets/style.css。"""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>管理界面 dist 替身</body></html>", encoding="utf-8")
    (dist / "assets" / "style.css").write_text("body{}", encoding="utf-8")
    return dist


def _upload(client: TestClient, **overrides):
    data = {"collection": "docs", "strategy": "paragraph", "size": "100", "overlap": "0"}
    data.update(overrides.pop("data", {}))
    files = overrides.pop("files", None)
    kwargs: dict = {"data": data}
    if files is not None:
        kwargs["files"] = files
    return client.post("/ui/ingest", **kwargs)


def test_ui页面可达且是html(tmp_path):
    client, _, _, _ = make_client(dist_dir=_build_dist(tmp_path))
    response = client.get("/ui")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "管理界面" in response.text


def test_ui未构建时503并给中文构建指引(tmp_path):
    client, _, _, _ = make_client(dist_dir=tmp_path / "不存在的dist")
    response = client.get("/ui")
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "npm run build" in detail and "docker compose" in detail


def test_ui静态资源服务与穿越防护(tmp_path):
    client, _, _, _ = make_client(dist_dir=_build_dist(tmp_path))

    response = client.get("/ui/assets/style.css")
    assert response.status_code == 200
    assert "css" in response.headers["content-type"]

    # index.html 之外的顶层文件也能取到（vite 产物形态：index.html + assets/*）
    response = client.get("/ui/assets/不存在.css")
    assert response.status_code == 404

    # 目录穿越必须被拦：%2e%2e（..）逃出 dist 的路径一律 404，不回显文件内容
    # （httpx 会归一化裸 ../，所以用百分号编码模拟恶意请求）
    outside = tmp_path / "secret.txt"
    outside.write_text("机密", encoding="utf-8")
    traversal = client.get("/ui/%2e%2e/secret.txt")
    assert traversal.status_code == 404
    assert "机密" not in traversal.text


def test_ui_ingest配置key后必须鉴权():
    client, _, _, _ = make_client(rag_api_key="secret")
    assert _upload(client).status_code == 401
    files = [("files", ("a.txt", "内容".encode("utf-8"), "text/plain"))]
    response = client.post(
        "/ui/ingest",
        data={"collection": "docs", "strategy": "paragraph"},
        files=files,
        headers={"Authorization": "Bearer secret"},
    )
    assert response.status_code == 200


def test_ui_ingest上传txt按段落切块入库():
    client, store, _, _ = make_client()
    content = "第一段内容。\n\n第二段内容。\n\n第三段内容。".encode("utf-8")
    files = [("files", ("手册.txt", content, "text/plain"))]
    response = _upload(client, files=files)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["indexed"] == 1
    assert body["docs"] == [{"id": "手册", "name": "手册.txt", "chars": 22, "chunks": 3}]
    rows = store.data["docs"]["手册"]
    assert [row["text"] for row in rows] == ["第一段内容。", "第二段内容。", "第三段内容。"]


def test_ui_ingest粘贴文本走固定长度策略():
    client, store, _, _ = make_client()
    response = _upload(
        client, data={"collection": "docs", "strategy": "fixed", "size": "50", "overlap": "10"},
        files=[],
    )
    assert response.status_code == 400, "既无文件也无文本必须拒绝"
    assert "请选择" in response.json()["detail"]

    response = client.post(
        "/ui/ingest",
        data={"collection": "docs", "strategy": "fixed", "size": "50", "overlap": "10", "text": "字" * 120},
    )
    assert response.status_code == 200
    doc = response.json()["docs"][0]
    assert doc["id"].startswith("pasted-")
    rows = store.data["docs"][doc["id"]]
    assert len(rows) == 3, "120 字符按 size=50/step=40 切成 [0:50][40:90][80:120]"
    assert rows[0]["text"] == "字" * 50


def test_ui_ingest同名文件重传幂等覆盖():
    client, store, _, _ = make_client()
    files_v1 = [("files", ("手册.txt", "版本甲的内容".encode("utf-8"), "text/plain"))]
    files_v2 = [("files", ("手册.txt", "版本乙的内容".encode("utf-8"), "text/plain"))]
    _upload(client, files=files_v1)
    response = _upload(client, files=files_v2)
    assert response.status_code == 200
    rows = store.data["docs"]["手册"]
    assert len(rows) == 1 and rows[0]["text"] == "版本乙的内容"


def test_ui_ingest参数校验错误都是中文():
    client, _, _, _ = make_client()
    files = [("files", ("a.txt", "内容".encode("utf-8"), "text/plain"))]
    cases = [
        ({"collection": "不合法 名字"}, "集合名"),
        ({"strategy": "magic"}, "未知切块策略"),
        ({"size": "10"}, "chunk_size"),
        ({"size": "5000"}, "chunk_size"),
        ({"size": "100", "overlap": "60"}, "chunk_overlap"),
        ({"strategy": "paragraph_context", "context_chars": "2000"}, "context_chars"),
    ]
    for overrides, keyword in cases:
        response = _upload(client, data=overrides, files=files)
        assert response.status_code == 400, overrides
        assert keyword in response.json()["detail"]


def test_ui_ingest不支持doc与未知格式():
    client, _, _, _ = make_client()
    for filename, keyword in (("老文档.doc", "另存为"), ("表格.xlsx", "不支持")):
        files = [("files", (filename, b"data", "application/octet-stream"))]
        response = _upload(client, files=files)
        assert response.status_code == 400
        assert keyword in response.json()["detail"]


def test_文件名消毒保留中文且同批撞名追加序号():
    client, store, _, _ = make_client()
    files = [
        ("files", ("手册.txt", "第一份".encode("utf-8"), "text/plain")),
        ("files", ("手册.txt", "第二份".encode("utf-8"), "text/plain")),
    ]
    response = _upload(client, files=files)
    assert response.status_code == 200
    ids = [doc["id"] for doc in response.json()["docs"]]
    assert ids == ["手册", "手册_2"], "中文保留可读；同批同名第二个追加序号避免静默覆盖"
    assert store.data["docs"]["手册"][0]["text"] == "第一份"
    assert store.data["docs"]["手册_2"][0]["text"] == "第二份"


def test_ui_ingest成功失败都写分析日志且不记正文():
    client, _, _, logs = make_client()

    # 失败调用：错误详情进日志
    _upload(client, data={"strategy": "magic"}, files=[])
    error_entries = [e for e in logs.entries if e.get("status") == "error"]
    assert error_entries and error_entries[-1]["action"] == "ui_ingest"
    assert "未知切块策略" in error_entries[-1]["error"]

    # 成功调用：策略元数据进日志，正文绝不进日志
    files = [("files", ("手册.txt", "第一段内容。\n\n第二段内容。".encode("utf-8"), "text/plain"))]
    response = _upload(client, files=files)
    assert response.status_code == 200
    ok_entries = [e for e in logs.entries if e.get("status") == "ok"]
    assert ok_entries and ok_entries[-1]["action"] == "ui_ingest"
    entry = ok_entries[-1]
    assert entry["strategy"] == "paragraph"
    assert entry["chunk_count"] == 2 and entry["doc_count"] == 1
    for key, value in entry.items():
        if isinstance(value, str):
            assert "第一段内容" not in value, "文档正文不得进入分析日志"


def test_契约调用同样写分析日志():
    client, _, _, logs = make_client()
    client.post("/ingest", json={"collection": "default", "documents": [{"id": "d1", "name": "a.md", "text": "内容" * 30}]})
    client.post("/search", json={"collection": "default", "query": "内容"})
    actions = [e["action"] for e in logs.entries]
    assert "ingest" in actions and "search" in actions
    search_entry = next(e for e in logs.entries if e["action"] == "search")
    assert search_entry["origin"] == "contract" and search_entry["query"] == "内容"
    assert search_entry["hit_count"] >= 1


def test_ui_logs分页与类型过滤():
    client, _, _, _ = make_client()
    for i in range(3):
        client.post("/ingest", json={"collection": "default", "documents": [{"id": f"d{i}", "name": "a.md", "text": "内容"}]})
    client.post("/search", json={"collection": "default", "query": "内容"})

    response = client.get("/ui/logs", params={"limit": 2, "offset": 0})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 4
    assert len(body["items"]) == 2
    assert body["items"][0]["id"] > body["items"][1]["id"], "按时间倒序，最新在前"

    response = client.get("/ui/logs", params={"action": "search"})
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["action"] == "search"

    response = client.get("/ui/logs", params={"limit": 0})
    assert response.status_code == 400 and "limit" in response.json()["detail"]
    response = client.get("/ui/logs", params={"action": "hack"})
    assert response.status_code == 400 and "action" in response.json()["detail"]


def test_ui_logs未配置时明确503提示():
    client, _, _, _ = make_client(with_logs=False)
    response = client.get("/ui/logs")
    assert response.status_code == 503
    assert "LOGS_PG_DSN" in response.json()["detail"]
