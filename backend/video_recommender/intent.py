"""Phase 1b: resolve {topic, intent, level, language} from query + recent history."""
from backend.video_recommender import settings
from backend.video_recommender.detector import match_topic
from backend.video_recommender.keywords import INTENT_WORDS, LANGUAGE_WORDS, LEVEL_WORDS
from backend.video_recommender.normalize import (
    content_tokens,
    detect_script_language,
    normalize,
    tokens,
)

CLARIFY_OPTIONS = [
    {"id": "concept", "label": "Understand the concept"},
    {"id": "numerical", "label": "Solve numericals / problems"},
    {"id": "revision", "label": "Quick exam revision"},
]


def _match(q: str, q_tokens: set, table: dict):
    for key, words in table.items():
        for w in words:
            if (" " in w and w in q) or (" " not in w and w in q_tokens):
                return key
    return None


def extract(text: str) -> dict:
    q = normalize(text)
    q_tokens = set(tokens(q))
    topic, _ = match_topic(q)
    lang = detect_script_language(text) or _match(q, q_tokens, LANGUAGE_WORDS)
    return {
        "intent": _match(q, q_tokens, INTENT_WORDS),
        "level": _match(q, q_tokens, LEVEL_WORDS),
        "language": lang,
        "topic": topic,
    }


def _topic_from_text(q: str) -> str:
    return " ".join(content_tokens(q)[:6])


def resolve_intent(
    query: str,
    history=None,
    intent_answer=None,
    skip_clarify=False,
    preferred_language=None,
) -> dict:
    history = (history or [])[-settings.HISTORY_MESSAGES :]
    found = extract(query)

    if intent_answer in {o["id"] for o in CLARIFY_OPTIONS}:
        found["intent"] = intent_answer

    for msg in reversed(history):
        text = msg.get("content", "") if isinstance(msg, dict) else str(msg)
        past = extract(text)
        for k in ("intent", "level", "language", "topic"):
            if not found[k] and past[k]:
                found[k] = past[k]

    topic = found["topic"] or _topic_from_text(normalize(query))
    if not topic:
        for msg in reversed(history):
            text = msg.get("content", "") if isinstance(msg, dict) else str(msg)
            topic = _topic_from_text(normalize(text))
            if topic:
                break

    if (
        not found["intent"]
        and settings.CLARIFY_ENABLED
        and not skip_clarify
        and intent_answer is None
    ):
        return {
            "needs_clarification": True,
            "topic": topic,
            "question": "What do you want from the video?",
            "options": CLARIFY_OPTIONS,
        }

    return {
        "needs_clarification": False,
        "topic": topic,
        "intent": found["intent"] or settings.DEFAULT_INTENT,
        "level": found["level"] or settings.DEFAULT_LEVEL,
        "language": found["language"] or preferred_language or settings.DEFAULT_LANGUAGE,
        "source": "query/history" if found["intent"] else "default",
    }
