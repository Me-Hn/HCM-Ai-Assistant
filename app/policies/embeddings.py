"""Single boundary for creating policy text embeddings."""

from collections.abc import Awaitable, Callable, Sequence
import inspect
import math
from typing import Literal

import httpx
import psycopg

from app.config import Settings, get_settings
from app.cache.memory import MemoryCache, digest_key


EmbeddingInputType = Literal["document", "question"]
EmbeddingVectors = Sequence[Sequence[float]]
Embedder = Callable[
    [list[str]],
    EmbeddingVectors | Awaitable[EmbeddingVectors],
]

_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_TASK_TYPES: dict[EmbeddingInputType, str] = {
    "document": "RETRIEVAL_DOCUMENT",
    "question": "RETRIEVAL_QUERY",
}
_cache_settings = get_settings()
_QUERY_CACHE: MemoryCache[list[float]] = MemoryCache(
    name="query_embedding",
    ttl_seconds=_cache_settings.embedding_cache_ttl_seconds,
    max_entries=_cache_settings.embedding_cache_max_entries,
    max_bytes=_cache_settings.embedding_cache_max_bytes,
)


class EmbeddingError(RuntimeError):
    pass


async def embed_texts(
    texts: Sequence[str],
    *,
    input_type: EmbeddingInputType,
    embedder: Embedder | None = None,
    tenant_id: str | None = None,
) -> list[list[float]]:
    """Embed text through the configured provider boundary."""

    clean_texts = [text.strip() for text in texts]
    if any(not text for text in clean_texts):
        raise EmbeddingError("Text to embed cannot be empty")
    if not clean_texts:
        return []

    settings = get_settings()
    if embedder is None and input_type == "question" and tenant_id:
        keys = [digest_key(
            "query_embedding", tenant_id, input_type,
            settings.gemini_embedding_model, settings.gemini_embedding_dimensions, text,
        ) for text in clean_texts]
        text_by_key = dict(zip(keys, clean_texts))

        async def create(missing: list[str]) -> list[list[float]]:
            return await _embed_with_gemini(
                [text_by_key[key] for key in missing], input_type, settings,
            )

        found = await _QUERY_CACHE.get_many_or_create(keys, create)
        return [result.value for result in found]
    if embedder is None:
        raw_vectors = await _embed_with_gemini(clean_texts, input_type, settings)
    else:
        raw_vectors = embedder(clean_texts)
        if inspect.isawaitable(raw_vectors):
            raw_vectors = await raw_vectors

    return _validate_vectors(raw_vectors, len(clean_texts), settings)


async def ensure_embedding_column_size() -> None:
    """Stop before embedding when pgvector and configuration disagree."""

    settings = get_settings()
    async with await psycopg.AsyncConnection.connect(
        settings.database_url,
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT attribute.atttypmod AS dimensions
            FROM pg_attribute AS attribute
            WHERE attribute.attrelid = TO_REGCLASS('public.policy_chunks')
              AND attribute.attname = 'embedding'
              AND NOT attribute.attisdropped
            """
        )
        record = await cursor.fetchone()

    if record is None:
        raise EmbeddingError(
            "policy_chunks.embedding is missing; apply the database migrations"
        )
    actual_dimensions = record[0]
    if actual_dimensions != settings.gemini_embedding_dimensions:
        actual_size = (
            "unspecified"
            if actual_dimensions < 0
            else str(actual_dimensions)
        )
        raise EmbeddingError(
            "policy_chunks.embedding has vector size "
            f"{actual_size}, but GEMINI_EMBEDDING_DIMENSIONS is "
            f"{settings.gemini_embedding_dimensions}; apply the matching migration"
        )


async def _embed_with_gemini(
    texts: list[str],
    input_type: EmbeddingInputType,
    settings: Settings,
) -> list[list[float]]:
    if settings.gemini_api_key is None:
        raise EmbeddingError("GEMINI_API_KEY is not configured")

    last_error: Exception | None = None
    for _attempt in range(2):
        try:
            raw_vectors = await _request_gemini(
                texts,
                _TASK_TYPES[input_type],
                settings,
            )
            return _validate_vectors(raw_vectors, len(texts), settings)
        except (EmbeddingError, httpx.HTTPError, ValueError, TypeError) as error:
            last_error = error
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429:
                break

    raise EmbeddingError(
        "Gemini embedding request failed after one retry"
    ) from last_error


async def _request_gemini(
    texts: list[str],
    task_type: str,
    settings: Settings,
) -> EmbeddingVectors:
    model = settings.gemini_embedding_model.strip()
    if not model:
        raise EmbeddingError("GEMINI_EMBEDDING_MODEL cannot be empty")

    model_resource = f"models/{model}"
    payload = {
        "requests": [
            {
                "model": model_resource,
                "content": {"parts": [{"text": text}]},
                "taskType": task_type,
                "outputDimensionality": settings.gemini_embedding_dimensions,
            }
            for text in texts
        ]
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": settings.gemini_api_key.get_secret_value(),
    }
    timeout = httpx.Timeout(settings.gemini_embedding_timeout_seconds)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{_GEMINI_BASE_URL}/{model}:batchEmbedContents",
            headers=headers,
            json=payload,
        )
        response.raise_for_status()
        data = response.json()

    embeddings = data.get("embeddings")
    if not isinstance(embeddings, list):
        raise EmbeddingError("Gemini returned an invalid embedding response")
    try:
        return [embedding["values"] for embedding in embeddings]
    except (KeyError, TypeError) as error:
        raise EmbeddingError("Gemini returned an invalid embedding response") from error


def _validate_vectors(
    raw_vectors: EmbeddingVectors,
    expected_count: int,
    settings: Settings,
) -> list[list[float]]:
    vectors = [[float(value) for value in vector] for vector in raw_vectors]
    if len(vectors) != expected_count:
        raise EmbeddingError("Embedding provider returned the wrong number of vectors")

    dimensions = len(vectors[0])
    if dimensions == 0:
        raise EmbeddingError("Embedding vectors cannot be empty")
    if any(len(vector) != dimensions for vector in vectors):
        raise EmbeddingError("Embedding vectors must have matching dimensions")
    if any(not math.isfinite(value) for vector in vectors for value in vector):
        raise EmbeddingError("Embedding vectors must contain finite numbers")
    if dimensions != settings.gemini_embedding_dimensions:
        raise EmbeddingError(
            "Embedding provider returned vector size "
            f"{dimensions}; expected {settings.gemini_embedding_dimensions}"
        )
    return vectors
