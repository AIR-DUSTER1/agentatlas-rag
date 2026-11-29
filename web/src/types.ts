// ============================================================
// types.ts — 与后端契约对齐的类型定义
// 字段名与 app/main.py 的响应逐一对应；后端改字段时这里同步。
// ============================================================

/** 可选的切块策略（与 app/chunking.py 的 STRATEGIES 一致） */
export type Strategy = "fixed" | "paragraph" | "paragraph_context";

/** 分析日志动作类型（与 /ui/logs 的 action 过滤值一致） */
export type LogAction = "ingest" | "search" | "ui_ingest";

/** /ui/ingest 响应里的单文档报告 */
export interface IngestDocReport {
  id: string;
  name: string;
  chars: number;
  chunks: number;
}

/** /ui/ingest 响应 */
export interface IngestResult {
  ok: boolean;
  indexed: number;
  chunks: number;
  docs: IngestDocReport[];
}

/** /search 响应里的单条命中 */
export interface Hit {
  text: string;
  score: number;
  name: string;
  source: string;
}

/** /search 响应 */
export interface SearchResult {
  query: string;
  hits: Hit[];
}

/** /ui/logs 响应里的单条日志（字段与 app/logs.py 白名单列一致） */
export interface LogItem {
  id: number;
  ts: string;
  origin: string;
  action: LogAction;
  status: "ok" | "error";
  collection: string;
  doc_count: number | null;
  chunk_count: number | null;
  char_count: number | null;
  strategy: string;
  size: number | null;
  overlap: number | null;
  context_chars: number | null;
  query: string;
  top_k: number | null;
  hit_count: number | null;
  duration_ms: number;
  error: string;
}

/** /ui/logs 响应 */
export interface LogsResult {
  total: number;
  items: LogItem[];
}
