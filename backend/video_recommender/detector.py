"""Phase 1a: hand-coded (no LLM) decision — does this query benefit from YouTube videos?"""
import json
from backend.video_recommender import settings
from backend.video_recommender.keywords import EXPLAIN_WORDS, SKIP_WORDS, STOPWORDS, VIDEO_WORDS
from backend.video_recommender.normalize import normalize, tokens

_topics_cache = None


def load_topics():
    global _topics_cache
    if _topics_cache is None:
        try:
            with open(settings.TOPICS_PATH, encoding="utf-8") as f:
                data = json.load(f)
                _topics_cache = [str(t).lower().strip() for t in data if str(t).strip()] if isinstance(data, list) else []
        except (OSError, ValueError):
            _topics_cache = []
    return _topics_cache


def _has(q: str, q_tokens: set, words) -> bool:
    for w in words:
        if " " in w:
            if w in q:
                return True
        elif w in q_tokens:
            return True
    return False


def match_topic(q: str, topics=None):
    topics = topics if topics is not None else load_topics()
    q_tokens = set(tokens(q))
    best, best_ratio = None, 0.0
    for topic in topics:
        t_words = [w for w in tokens(topic) if w not in STOPWORDS]
        if not t_words:
            continue
        ratio = sum(1 for w in t_words if w in q_tokens) / len(t_words)
        if ratio > best_ratio:
            best, best_ratio = topic, ratio
    if best_ratio >= settings.TOPIC_MATCH_RATIO:
        return best, best_ratio
    return None, best_ratio


def detect(raw_query: str, topics=None) -> dict:
    q = normalize(raw_query)
    q_tokens = set(tokens(q))
    n_words = len(tokens(q))
    score, reasons = 0.0, []

    if _has(q, q_tokens, VIDEO_WORDS):
        score += 0.60
        reasons.append("asked for video (+0.60)")
    if _has(q, q_tokens, EXPLAIN_WORDS):
        score += 0.35
        reasons.append("explain/how/what-is words (+0.35)")
    topic, _ = match_topic(q, topics)
    if topic:
        score += 0.25
        reasons.append(f"syllabus topic '{topic}' (+0.25)")
    if n_words >= 3:
        score += 0.15
        reasons.append("long enough (+0.15)")
    if _has(q, q_tokens, SKIP_WORDS):
        score -= 0.60
        reasons.append("skip words (-0.60)")
    if n_words <= 2 and not topic and not _has(q, q_tokens, EXPLAIN_WORDS + VIDEO_WORDS):
        score -= 0.20
        reasons.append("too short, no signal (-0.20)")

    return {
        "need_video": score >= settings.DETECT_THRESHOLD,
        "score": round(score, 3),
        "topic": topic,
        "reasons": reasons,
        "normalized_query": q,
    }
