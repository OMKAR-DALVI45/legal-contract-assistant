"""Redis cache for successful Q&A answers and contract summaries."""

import hashlib
import json
import logging
import os

from dotenv import load_dotenv
from redis import Redis
from redis.exceptions import RedisError

load_dotenv()

logger = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
ANSWER_CACHE_TTL_SECONDS = max(1, int(os.getenv("ANSWER_CACHE_TTL_SECONDS", "3600")))
CACHE_VERSION = "v1"
_redis_client: Redis | None = None


def _client() -> Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = Redis.from_url(
            REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
    return _redis_client


def _digest(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _cache_key(user_id: str, document_id: str, pdf_content: bytes, question: str) -> str:
    normalized_question = " ".join(question.split()).casefold()
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    return ":".join(
        (
            "legal-assistant",
            "qa",
            CACHE_VERSION,
            user_id,
            document_id,
            _digest(pdf_content),
            _digest(model),
            _digest(normalized_question),
        )
    )


def get_cached_answer(user_id: str, document_id: str, pdf_content: bytes, question: str) -> dict | None:
    key = _cache_key(user_id, document_id, pdf_content, question)
    try:
        cached = _client().get(key)
        if not cached:
            return None
        result = json.loads(cached)
        if isinstance(result, dict) and isinstance(result.get("answer"), str) and isinstance(result.get("sources"), list):
            return result
    except (RedisError, ValueError, TypeError):
        logger.warning("Could not read Q&A cache; falling back to Chroma and the answer service", exc_info=True)
    return None


def cache_answer(
    user_id: str,
    document_id: str,
    pdf_content: bytes,
    question: str,
    result: dict,
) -> None:
    key = _cache_key(user_id, document_id, pdf_content, question)
    try:
        _client().setex(key, ANSWER_CACHE_TTL_SECONDS, json.dumps(result, separators=(",", ":")))
    except (RedisError, TypeError, ValueError):
        logger.warning("Could not write Q&A cache; returning the generated answer", exc_info=True)


def _summary_key(user_id: str, document_id: str, pdf_content: bytes, chunking_version: int) -> str:
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    return ":".join((
        "legal-assistant", "summary", CACHE_VERSION, user_id, document_id,
        _digest(pdf_content), _digest(model), str(chunking_version),
    ))


def get_cached_summary(user_id: str, document_id: str, pdf_content: bytes, chunking_version: int) -> dict | None:
    key = _summary_key(user_id, document_id, pdf_content, chunking_version)
    try:
        cached = _client().get(key)
        if cached:
            result = json.loads(cached)
            if isinstance(result, dict) and isinstance(result.get("summary"), str) and isinstance(result.get("sources"), list):
                return result
    except (RedisError, ValueError, TypeError):
        logger.warning("Could not read summary cache; generating the summary", exc_info=True)
    return None


def cache_summary(user_id: str, document_id: str, pdf_content: bytes, chunking_version: int, result: dict) -> None:
    key = _summary_key(user_id, document_id, pdf_content, chunking_version)
    try:
        _client().setex(key, ANSWER_CACHE_TTL_SECONDS, json.dumps(result, separators=(",", ":")))
    except (RedisError, TypeError, ValueError):
        logger.warning("Could not write summary cache; returning the generated summary", exc_info=True)
