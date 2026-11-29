"""
============================================================
logs.py — 分析日志存储（PostgreSQL）
============================================================
记录每次调用（契约 /ingest /search、UI /ui/ingest）的分析元数据，
供 Web 管理界面回看：耗时、块数、策略参数、成败与失败原因。

安全红线（AGENTS.md §5）：
  - 绝不记录文档正文与 Key——append 只接受白名单字段，
    传入多余字段（如 text）会被直接丢弃，不可能落库；
  - query 截断 200 字符、error 截断 500 字符。

用法约束（同 store.py）：全部同步阻塞方法，只由 main.py 经
run_in_threadpool 调用；内部不碰 asyncio。连接懒建立、失败自动复位，
下次调用重连——PG 短暂不可用不要求重启服务。
"""

import logging
import threading
from typing import Any

logger = logging.getLogger("agentatlas-rag")

# 连接超时（秒）：PG 挂掉时让 /ui/logs 快速失败成 503，而不是挂死请求
_CONNECT_TIMEOUT_S = 5

# 白名单列：与表结构一致；append 之外的键一律丢弃（红线：正文与 Key 进不来）
_COLUMNS = (
    "origin",       # contract / ui —— 调用来源
    "action",       # ingest / search / ui_ingest
    "status",       # ok / error
    "collection",   # 逻辑集合名
    "doc_count",    # 本次涉及文档数
    "chunk_count",  # 产出/召回块数
    "char_count",   # 文档字符总量（不含正文，只有数字）
    "strategy",     # 切块策略（search 时为空）
    "size",         # chunk_size
    "overlap",      # chunk_overlap
    "context_chars",  # 段落上下文长度
    "query",        # 搜索词（截断 200；ingest 时为空）
    "top_k",        # 请求 topK
    "hit_count",    # 召回条数
    "duration_ms",  # 端到端耗时
    "error",        # 失败原因（截断 500）
)

# 截断上限：query 不是文档正文，但同样只存摘要长度
_QUERY_MAX = 200
_ERROR_MAX = 500

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS rag_analysis_logs (
    id            BIGSERIAL PRIMARY KEY,
    ts            TIMESTAMPTZ  NOT NULL DEFAULT now(),
    origin        VARCHAR(16)  NOT NULL DEFAULT '',
    action        VARCHAR(16)  NOT NULL DEFAULT '',
    status        VARCHAR(16)  NOT NULL DEFAULT '',
    collection    VARCHAR(256) NOT NULL DEFAULT '',
    doc_count     INTEGER      NOT NULL DEFAULT 0,
    chunk_count   INTEGER      NOT NULL DEFAULT 0,
    char_count    INTEGER      NOT NULL DEFAULT 0,
    strategy      VARCHAR(64)  NOT NULL DEFAULT '',
    size          INTEGER,
    overlap       INTEGER,
    context_chars INTEGER,
    query         VARCHAR(256) NOT NULL DEFAULT '',
    top_k         INTEGER,
    hit_count     INTEGER      NOT NULL DEFAULT 0,
    duration_ms   INTEGER      NOT NULL DEFAULT 0,
    error         VARCHAR(512) NOT NULL DEFAULT ''
)
"""


class LogsUnavailable(RuntimeError):
    """PG 日志库不可用；main.py 映射为 503（仅查询路径，写入路径静默降级）。"""


def _truncate(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    return text[:limit]


class PgLogStore:
    """PostgreSQL 分析日志读写；同步实现，懒连接，单锁串行化。"""

    def __init__(self, dsn: str) -> None:
        if not dsn:
            raise ValueError("PG 日志 DSN 不能为空，请配置 LOGS_PG_DSN")
        self._dsn = dsn
        self._conn: Any = None
        self._table_ready = False
        # psycopg 连接非线程安全；run_in_threadpool 可能并发进入，用单锁串行化
        self._lock = threading.Lock()

    def _connection(self) -> Any:
        if self._conn is None:
            try:
                import psycopg

                self._conn = psycopg.connect(
                    self._dsn, connect_timeout=_CONNECT_TIMEOUT_S, autocommit=True
                )
            except Exception as exc:
                self._conn = None
                raise LogsUnavailable(f"无法连接 PG 日志库，请检查 LOGS_PG_DSN 与 postgres 状态：{exc}") from exc
        if not self._table_ready:
            self._conn.execute(_CREATE_TABLE_SQL)
            self._table_ready = True
        return self._conn

    def _reset(self) -> None:
        """连接异常后复位，下次调用自动重连（避免坏连接常驻）。"""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
        self._conn = None
        self._table_ready = False

    def append(self, entry: dict[str, Any]) -> None:
        """写一条分析日志；只取白名单字段，文本类字段先截断。

        值为 None 的列（如失败路径没有 doc_count）必须从 INSERT 里省略——
        显式传 NULL 会违反 NOT NULL DEFAULT 约束（PG 的 DEFAULT 只在列缺省时生效）。
        """
        row = {key: entry.get(key) for key in _COLUMNS}
        row["query"] = _truncate(row.get("query"), _QUERY_MAX)
        row["error"] = _truncate(row.get("error"), _ERROR_MAX)
        present = [key for key in _COLUMNS if row.get(key) is not None]
        columns = ", ".join(present)
        placeholders = ", ".join(f"%({key})s" for key in present)
        sql = f"INSERT INTO rag_analysis_logs ({columns}) VALUES ({placeholders})"
        with self._lock:
            try:
                self._connection().execute(sql, row)
            except LogsUnavailable:
                raise
            except Exception as exc:
                self._reset()
                raise LogsUnavailable(f"写入分析日志失败：{exc}") from exc

    def query(
        self, limit: int = 50, offset: int = 0, action: str | None = None
    ) -> tuple[list[dict[str, Any]], int]:
        """倒序分页取日志；返回 (items, total)。action 为空串/None 表示不过滤。"""
        where = ""
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if action:
            where = "WHERE action = %(action)s"
            params["action"] = action
        sql = f"""
            SELECT id, ts, {", ".join(_COLUMNS)} FROM rag_analysis_logs
            {where} ORDER BY id DESC LIMIT %(limit)s OFFSET %(offset)s
        """
        count_sql = f"SELECT COUNT(*) FROM rag_analysis_logs {where}"
        with self._lock:
            try:
                conn = self._connection()
                total = conn.execute(count_sql, params).fetchone()[0]
                rows = conn.execute(sql, params).fetchall()
            except LogsUnavailable:
                raise
            except Exception as exc:
                self._reset()
                raise LogsUnavailable(f"读取分析日志失败：{exc}") from exc
        col_names = ("id", "ts", *_COLUMNS)
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(col_names, row))
            # TIMESTAMPTZ → ISO 字符串，UI 直接展示
            item["ts"] = item["ts"].isoformat() if item["ts"] else ""
            items.append(item)
        return items, int(total)

    def close(self) -> None:
        with self._lock:
            self._reset()
