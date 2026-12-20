"""Semantic similarity via NVIDIA /embeddings with automatic lexical fallback."""
import json
import logging
import math
import urllib.request
from collections import Counter

from backend.video_recommender import settings
from backend.video_recommender.normalize import content_tokens

logger = logging.getLogger("btechx.video.embeddings")


def lexical_similarity(query: str, text: str) -> float:
    q_toks = content_tokens(query)
    t_toks = content_tokens(text)
    if not q_toks or not t_toks:
        return 0.0
    cq, ct = Counter(q_toks), Counter(t_toks)
    common = set(cq) & set(ct)
    if not common:
        return 0.0
    dot = sum(cq[w] * ct[w] for w in common)
    nq = math.sqrt(sum(v * v for v in cq.values()))
    nt = math.sqrt(sum(v * v for v in ct.values()))
    return dot / (nq * nt) if nq and nt else 0.0


def _embed(texts: list, input_type: str) -> list:
    vectors = []
    for i in range(0, len(texts), 32):
        payload = json.dumps(
            {
                "model": settings.EMBEDDING_MODEL,
                "input": [str(t)[:1000] for t in texts[i : i + 32]],
                "input_type": input_type,
                "encoding_format": "float",
                "truncate": "END",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{settings.NVIDIA_BASE_URL}/embeddings",
            data=payload,
            headers={
                "Authorization": f"Bearer {settings.NVIDIA_API_KEY}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=settings.EMBED_TIMEOUT_SEC) as r:
            data = json.loads(r.read().decode("utf-8"))
        vectors += [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
    return vectors


def _cos(u, v) -> float:
    dot = sum(x * y for x, y in zip(u, v))
    nu = math.sqrt(sum(x * x for x in u))
    nv = math.sqrt(sum(y * y for y in v))
    return dot / (nu * nv) if nu and nv else 0.0


def similarity(query: str, texts: list) -> list:
    if not texts:
        return []
    if settings.EMBEDDING_MODEL and settings.NVIDIA_API_KEY:
        try:
            q_vec = _embed([query], "query")[0]
            return [_cos(q_vec, v) for v in _embed(texts, "passage")]
        except Exception as exc:
            logger.warning("Embedding API fallback to lexical: %s", exc)
    return [lexical_similarity(query, t) for t in texts]
