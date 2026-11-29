// ============================================================
// api.ts — 后端 API 封装
// 统一处理：Bearer 鉴权头（localStorage 存 RAG_API_KEY，与旧版页面
// 共用同一个 key，用户已保存的 Key 不丢）、detail 中文错误提取。
// 路径全部相对：生产走同源 FastAPI，开发走 vite 代理。
// ============================================================

import type { IngestResult, LogsResult, SearchResult } from "./types";

const API_KEY_STORAGE = "rag_api_key";

/** 读当前 API Key；未配置鉴权的服务会忽略这个头 */
export function getApiKey(): string {
  return localStorage.getItem(API_KEY_STORAGE) ?? "";
}

export function setApiKey(key: string): void {
  localStorage.setItem(API_KEY_STORAGE, key.trim());
}

function headers(withBody: boolean): HeadersInit {
  const h: Record<string, string> = {};
  const key = getApiKey();
  if (key) h["Authorization"] = `Bearer ${key}`;
  if (withBody) h["Content-Type"] = "application/json";
  return h;
}

/** 把非 2xx 响应转成后端 detail 里的中文消息；拿不到 detail 时给 HTTP 状态 */
async function toErrorMessage(response: Response): Promise<string> {
  try {
    const data = await response.json();
    if (typeof data.detail === "string") return data.detail;
  } catch {
    // 响应不是 JSON（如网关错误页），退回状态码
  }
  return `HTTP ${response.status}`;
}

async function handle<T>(response: Response): Promise<T> {
  if (!response.ok) throw new Error(await toErrorMessage(response));
  return (await response.json()) as T;
}

/** 上传文件/文本入库（multipart）；报告解析字符数与块数 */
export async function uiIngest(form: FormData, signal?: AbortSignal): Promise<IngestResult> {
  return handle(
    await fetch("/ui/ingest", { method: "POST", headers: headers(false), body: form, signal }),
  );
}

/** 检索（契约 /search）；score 为余弦相似度，后端已降序 */
export async function search(
  collection: string,
  query: string,
  topK: number,
  signal?: AbortSignal,
): Promise<SearchResult> {
  return handle(
    await fetch("/search", {
      method: "POST",
      headers: headers(true),
      body: JSON.stringify({ collection, query, topK }),
      signal,
    }),
  );
}

/** 分析日志分页查询；action 为空串表示不过滤 */
export async function uiLogs(
  limit: number,
  offset: number,
  action: string,
  signal?: AbortSignal,
): Promise<LogsResult> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (action) params.set("action", action);
  return handle(await fetch(`/ui/logs?${params}`, { headers: headers(false), signal }));
}
