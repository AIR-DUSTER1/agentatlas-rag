"""
============================================================
embedding.py — OpenAI 兼容 /embeddings 客户端
============================================================
- baseURL 形如 https://api.siliconflow.cn/v1（自动拼 /embeddings）；
- embed() 按批切分调用（批大小来自 Settings.embedding_batch_size），
  返回向量顺序与输入文本严格一致（按响应里的 index 排序回位）；
- 重试策略：429 / 5xx / 网络错误指数退避重试共 3 次；4xx 参数类错误
  直接失败不重试（重试也不会好）；
- probe_dimension() 用一条样例文本探测向量维度，供 Milvus 建集合使用。
"""

import asyncio
import logging

import httpx

logger = logging.getLogger("agentatlas-rag")

_MAX_RETRIES = 3
_RETRY_BASE_DELAY_S = 0.8
# 可重试的 HTTP 状态：限流与网关类瞬态错误
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class EmbeddingError(RuntimeError):
    """embedding 调用失败（中文原因），由 main.py 统一转成 502 响应。"""


class OpenAIEmbeddingClient:
    """同步生命周期由 create_app 持有；所有请求走同一个 AsyncClient。"""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        model: str = "BAAI/bge-m3",
        timeout_s: float = 30.0,
        batch_size: int = 64,
    ) -> None:
        if not base_url:
            raise EmbeddingError("未配置 EMBEDDING_BASE_URL：请在 .env 填写 OpenAI 兼容 embedding 服务地址")
        self._base = base_url.strip().rstrip("/")
        self._api_key = api_key
        self._model = model
        self._batch_size = max(1, batch_size)
        self._client = httpx.AsyncClient(timeout=timeout_s)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """向量化一组文本；返回与输入顺序一致的向量列表（空输入返回空列表）。"""
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            vectors.extend(await self._embed_batch(batch))
        return vectors

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        payload = {"model": self._model, "input": batch}
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        last_error: EmbeddingError | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                response = await self._client.post(f"{self._base}/embeddings", json=payload, headers=headers)
            except httpx.HTTPError as exc:
                last_error = EmbeddingError(f"embedding 请求失败：{exc}（检查 EMBEDDING_BASE_URL 与网络）")
            else:
                if response.status_code in _RETRYABLE_STATUS:
                    last_error = EmbeddingError(
                        f"embedding 服务返回 HTTP {response.status_code}（第 {attempt}/{_MAX_RETRIES} 次尝试，限流或网关瞬态错误）"
                    )
                elif response.status_code >= 400:
                    # 参数类错误（401 key 错 / 400 模型名错）：重试无意义，直接失败
                    raise EmbeddingError(
                        f"embedding 服务返回 HTTP {response.status_code}：{response.text[:300]}"
                        "（检查 EMBEDDING_BASE_URL / EMBEDDING_MODEL / EMBEDDING_API_KEY）"
                    )
                else:
                    return self._parse_vectors(response, len(batch))

            if attempt < _MAX_RETRIES:
                await asyncio.sleep(_RETRY_BASE_DELAY_S * (2 ** (attempt - 1)))
        assert last_error is not None
        raise last_error

    @staticmethod
    def _parse_vectors(response: httpx.Response, expected: int) -> list[list[float]]:
        try:
            body = response.json()
            data = body.get("data", [])
        except ValueError as exc:
            raise EmbeddingError(f"embedding 服务返回了无法解析的 JSON：{response.text[:300]}") from exc
        if len(data) != expected:
            raise EmbeddingError(f"embedding 服务返回 {len(data)} 条向量，与输入 {expected} 条不一致")
        ordered = sorted(data, key=lambda item: item.get("index", 0))
        vectors = [item.get("embedding") for item in ordered]
        if not all(isinstance(v, list) and v for v in vectors):
            raise EmbeddingError("embedding 服务返回的向量格式异常（期望非空数值数组）")
        return vectors  # type: ignore[return-value]

    async def probe_dimension(self) -> int:
        """探测向量维度：用一条样例文本，取返回向量长度。"""
        vectors = await self.embed(["dimension probe 维度探测"])
        if not vectors or not vectors[0]:
            raise EmbeddingError("embedding 服务返回空向量，无法确定维度")
        return len(vectors[0])
