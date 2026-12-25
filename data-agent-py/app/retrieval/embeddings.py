"""Independent embedding endpoint. BGE-M3 uses its native 1024 dimensions."""

from openai import OpenAI

from app import settings

_client: OpenAI | None = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        if not settings.EMBEDDING_API_KEY:
            raise RuntimeError(
                "没有配置向量密钥（OpenRouter 使用 OPENROUTER_API_KEY）。请在 data-agent-py/.env 里填上你的 key。"
            )
        _client = OpenAI(
            api_key=settings.EMBEDDING_API_KEY,
            base_url=settings.EMBEDDING_BASE_URL,
        )
    return _client


def embed_texts(texts: list[str]) -> list[list[float]]:
    """把一批文本转成向量，返回顺序与输入一致。"""
    if settings.USE_OPENROUTER and (settings.EMBEDDING_MODEL != "baai/bge-m3" or settings.EMBEDDING_DIMENSIONS != 1024):
        raise ValueError("OpenRouter index requires baai/bge-m3 at 1024 dimensions")
    response = _get_client().embeddings.create(
        model=settings.EMBEDDING_MODEL,
        input=texts,
        encoding_format="float",
        **({} if settings.USE_OPENROUTER else {"dimensions": settings.EMBEDDING_DIMENSIONS}),
    )
    # API 不保证返回顺序，按 index 排序后再取
    items = sorted(response.data, key=lambda d: d.index)
    if [item.index for item in items] != list(range(len(texts))) or any(
        len(item.embedding) != settings.EMBEDDING_DIMENSIONS for item in items
    ):
        raise ValueError("Unexpected embedding count, order or dimensions")
    return [item.embedding for item in items]


def embed_one(text: str) -> list[float]:
    """单条文本转向量（调试用）。"""
    return embed_texts([text])[0]
