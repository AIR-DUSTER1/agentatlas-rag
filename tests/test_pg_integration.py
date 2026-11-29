"""
============================================================
test_pg_integration.py — PostgreSQL 分析日志集成测试（可选）
============================================================
设 RAG_TEST_PG_DSN 才跑（如 compose 里 postgres 就绪后）：

    RAG_TEST_PG_DSN=postgresql://rag:rag@127.0.0.1:5432/rag pytest tests/test_pg_integration.py

没设环境变量自动 skip——本机跑测试永远不依赖外部服务。
"""

import os

import pytest

from app.logs import LogsUnavailable, PgLogStore

PG_DSN = os.environ.get("RAG_TEST_PG_DSN", "")
pytestmark = pytest.mark.skipif(not PG_DSN, reason="未设置 RAG_TEST_PG_DSN，跳过 PG 集成测试")


@pytest.fixture(autouse=True)
def _clean_log_table():
    """每个用例前清空真实库里的日志表：集成测试必须可重复执行。

    测试库可能是共享的真实库（例如与 agentatlas 复用同一实例），
    rag_analysis_logs 是本服务专属表，清空不影响其他表。
    """
    import psycopg

    with psycopg.connect(PG_DSN, connect_timeout=5) as conn:
        conn.execute("DELETE FROM rag_analysis_logs")


def _sample_entry(**overrides) -> dict:
    entry = {
        "origin": "ui",
        "action": "ui_ingest",
        "status": "ok",
        "collection": "docs",
        "doc_count": 1,
        "chunk_count": 3,
        "char_count": 120,
        "strategy": "paragraph",
        "size": 100,
        "overlap": 0,
        "context_chars": 0,
        "query": "",
        "top_k": None,
        "hit_count": 0,
        "duration_ms": 42,
        "error": "",
    }
    entry.update(overrides)
    return entry


def test_建表写入与倒序分页():
    store = PgLogStore(PG_DSN)
    try:
        store.append(_sample_entry(query="检索词" * 100))  # 触发 200 字符截断
        store.append(_sample_entry(action="search", query="q", top_k=5, hit_count=2))
        store.append(_sample_entry(status="error", error="切块失败原因"))

        items, total = store.query(limit=2)
        assert total >= 3
        assert len(items) == 2
        assert items[0]["error"] == "切块失败原因", "最新在前"
        assert len(items[0]["ts"]) > 0, "TIMESTAMPTZ 已转 ISO 字符串"

        filtered, filtered_total = store.query(action="search")
        assert filtered_total == 1 and filtered[0]["action"] == "search"

        truncated = next(
            item for item in store.query(limit=50)[0]
            if item["action"] == "ui_ingest" and item["query"]
        )
        assert len(truncated["query"]) == 200, "query 落库前截断 200 字符（红线）"
    finally:
        store.close()


def test_白名单外字段不落库():
    store = PgLogStore(PG_DSN)
    try:
        # 红线：调用方多传的字段（比如误传文档正文）必须被丢弃
        store.append(_sample_entry(text="这段正文绝不能进日志", secret_key="sk-xxx"))
        items, _ = store.query(limit=5)
        target = next(item for item in items if item["action"] == "ui_ingest")
        assert "text" not in target and "secret_key" not in target
    finally:
        store.close()


def test_失败路径的稀疏条目用数据库默认值():
    """真实场景：契约调用失败时只有 origin/action/status/collection/error，
    其余数值列省略后必须落成 DEFAULT 0 / NULL，而不是违反 NOT NULL 报错。"""
    store = PgLogStore(PG_DSN)
    try:
        store.append(
            {
                "origin": "contract",
                "action": "ingest",
                "status": "error",
                "collection": "docs",
                "error": "未配置 EMBEDDING_BASE_URL",
            }
        )
        items, total = store.query(limit=5)
        assert total == 1
        entry = items[0]
        assert entry["doc_count"] == 0 and entry["chunk_count"] == 0
        assert entry["size"] is None and entry["top_k"] is None
        assert entry["query"] == "" and entry["error"] == "未配置 EMBEDDING_BASE_URL"
    finally:
        store.close()


def test_连不上时抛LogsUnavailable():
    # 端口 1 上不会有 PG；connect_timeout 让它快速失败
    store = PgLogStore("postgresql://rag:rag@127.0.0.1:1/rag")
    with pytest.raises(LogsUnavailable):
        store.append(_sample_entry())
    with pytest.raises(LogsUnavailable):
        store.query(limit=1)
    store.close()
