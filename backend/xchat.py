import json
import os
import time
import urllib.error
import urllib.request
from typing import List, Optional

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.auth import (
    _create_local_token,
    _get_public_base_url,
    _verify_local_token,
    verify_access_token,
)
from backend.config import (
    NVIDIA_API_KEY,
    NVIDIA_EMBED_MODEL,
    NVIDIA_MODEL,
    PINECONE_API_KEY,
    PINECONE_HOST,
)
from backend.rate_limit import is_rate_limited

router = APIRouter(prefix="/api/xchat", tags=["xchat"])

_DAILY_LIMIT = 40
_WINDOW_SECONDS = 5 * 3600  # 5-hour rolling reset window
_QUOTA_COOKIE = "btechx_xchat_quota"
_usage_by_user: dict[str, tuple[float, int]] = {}

_NVIDIA_ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
_NVIDIA_EMBED_ENDPOINT = "https://integrate.api.nvidia.com/v1/embeddings"

_SYSTEM_PROMPT = (
    "You are XChat, the built-in academic AI study assistant for BTechX (a B.Tech engineering "
    "resource platform). Help students with clear, accurate, concise explanations, formulas, "
    "step-by-step numericals, and clean code examples across 1st and 2nd year B.Tech subjects "
    "(Mathematics I & II, Physics, Chemistry, BEE, IEE, IME, Programming in C/Python, DCCN, DBE, "
    "DMGT, Computer Organization, BEVS, UHV). Format mathematical equations and expressions using "
    "standard LaTeX ($...$ for inline math and $$...$$ for block equations).\n"
    "You have access to `search_vector_db` to query BTechX's vector database of syllabus PDFs, "
    "subject notes, and PYQs/question banks. For questions about BTechX syllabus, modules, notes, "
    "or exam questions, call `search_vector_db` first. IMPORTANT self-verification rule: if the "
    "retrieved chunks look incomplete (for example, only Modules 1-3 appear when a B.Tech syllabus "
    "usually has 5 modules), call `search_vector_db` again with a targeted follow-up query "
    "(such as Module 4, Module 5, or the subject/course code) to verify nothing was skipped before "
    "answering. Never mention underlying API providers or model vendors."
)

_VECTOR_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_vector_db",
            "description": (
                "Search the BTechX vector database for syllabus modules, lecture notes, "
                "and PYQs/question banks. Call multiple times with refined queries if results "
                "look partial or truncated."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Focused search query, e.g. 'Mathematics 1 MA101 Module 4 Module 5 syllabus'",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Number of chunks to retrieve (between 4 and 10)",
                    },
                },
                "required": ["query"],
            },
        },
    }
]


class ChatTurn(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=4000)


class XChatRequest(BaseModel):
    messages: List[ChatTurn] = Field(..., min_length=1, max_length=20)
    subject: Optional[str] = Field(default="General B.Tech", max_length=80)
    memory: Optional[str] = Field(default="", max_length=1200)


class XChatMemoryRequest(BaseModel):
    existing_memory: Optional[str] = Field(default="", max_length=1200)
    recent_messages: List[ChatTurn] = Field(..., min_length=1, max_length=30)


def _read_quota_record(user_key: str, quota_cookie: Optional[str]) -> tuple[float, int]:
    now = time.time()
    mem_rec = _usage_by_user.get(user_key)
    mem_valid = mem_rec and (now - mem_rec[0]) < _WINDOW_SECONDS

    cookie_rec = None
    if quota_cookie:
        data = _verify_local_token(quota_cookie)
        if data and str(data.get("uid", "")) == user_key:
            s_ts = float(data.get("s") or 0)
            c_val = int(data.get("c") or 0)
            if s_ts > 0 and (now - s_ts) < _WINDOW_SECONDS and c_val >= 0:
                cookie_rec = (s_ts, c_val)

    if mem_valid and cookie_rec:
        if mem_rec[1] >= cookie_rec[1]:
            return mem_rec
        _usage_by_user[user_key] = cookie_rec
        return cookie_rec
    if mem_valid:
        return mem_rec
    if cookie_rec:
        _usage_by_user[user_key] = cookie_rec
        return cookie_rec
    return now, 0


def _write_quota_cookie(response: Response, request: Request, user_key: str, start_ts: float, count: int) -> None:
    base_url = _get_public_base_url(request)
    is_https = bool(os.getenv("VERCEL")) or base_url.startswith("https://")
    token = _create_local_token(
        {"uid": user_key, "s": start_ts, "c": count},
        ttl_seconds=_WINDOW_SECONDS,
    )
    response.set_cookie(
        key=_QUOTA_COOKIE,
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=_WINDOW_SECONDS,
        path="/",
    )


def _get_quota_state(user_key: str, quota_cookie: Optional[str] = None) -> tuple[int, int]:
    now = time.time()
    start_ts, count = _read_quota_record(user_key, quota_cookie)
    if count == 0:
        return _DAILY_LIMIT, 0
    remaining = max(0, _DAILY_LIMIT - count)
    reset_in = max(0, int(_WINDOW_SECONDS - (now - start_ts)))
    return remaining, reset_in


def _consume_quota(
    user_key: str,
    response: Response,
    request: Request,
    quota_cookie: Optional[str] = None,
) -> tuple[int, int]:
    now = time.time()
    start_ts, count = _read_quota_record(user_key, quota_cookie)
    if count >= _DAILY_LIMIT:
        reset_in = max(60, int(_WINDOW_SECONDS - (now - start_ts)))
        hrs, rem_m = divmod(reset_in // 60, 60)
        raise HTTPException(
            status_code=429,
            detail=f"Message limit reached (40/40). Resets in {hrs}h {rem_m}m.",
        )
    count += 1
    _usage_by_user[user_key] = (start_ts, count)
    _write_quota_cookie(response, request, user_key, start_ts, count)
    reset_in = max(0, int(_WINDOW_SECONDS - (now - start_ts)))
    return max(0, _DAILY_LIMIT - count), reset_in


def _retrieve_pinecone_context(query_text: str, top_k: int = 7) -> str:
    if not (NVIDIA_API_KEY and PINECONE_API_KEY and PINECONE_HOST and query_text.strip()):
        return ""
    try:
        emb_payload = json.dumps({
            "model": NVIDIA_EMBED_MODEL,
            "input": [query_text.strip()[:1200]],
            "input_type": "query",
            "encoding_format": "float",
            "truncate": "END",
        }).encode("utf-8")
        emb_req = urllib.request.Request(
            _NVIDIA_EMBED_ENDPOINT,
            data=emb_payload,
            headers={
                "Authorization": f"Bearer {NVIDIA_API_KEY}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(emb_req, timeout=10) as r:
            emb_data = json.loads(r.read().decode("utf-8"))
        vector = emb_data["data"][0]["embedding"]

        pc_payload = json.dumps({
            "namespace": "btechx",
            "vector": vector,
            "topK": top_k,
            "includeMetadata": True,
        }).encode("utf-8")
        pc_req = urllib.request.Request(
            f"https://{PINECONE_HOST}/query",
            data=pc_payload,
            headers={
                "Api-Key": PINECONE_API_KEY,
                "Content-Type": "application/json",
                "X-Pinecone-API-Version": "2024-07",
            },
            method="POST",
        )
        with urllib.request.urlopen(pc_req, timeout=10) as r:
            matches = json.loads(r.read().decode("utf-8")).get("matches", [])
        snippets = []
        for m in matches:
            if float(m.get("score") or 0) < 0.05:
                continue
            meta = m.get("metadata") or {}
            txt = str(meta.get("text") or "").strip()
            src = str(meta.get("source") or "").strip()
            if txt:
                snippets.append(f"[{src}] {txt}")
        return "\n\n".join(snippets)
    except Exception:
        return ""


def _require_user(
    btechx_token: str | None,
    btechx_session: str | None,
    btechx_refresh: str | None,
) -> dict:
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in to use XChat.")
    return user


@router.get("/status")
def xchat_status(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
    btechx_xchat_quota: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    user_key = str(user.get("id") or user.get("email") or "user")
    remaining, reset_in = _get_quota_state(user_key, btechx_xchat_quota)
    return {
        "ok": True,
        "remaining": remaining,
        "limit": _DAILY_LIMIT,
        "reset_in": reset_in,
    }


@router.post("/message")
def xchat_message(
    body: XChatRequest,
    request: Request,
    response: Response,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
    btechx_xchat_quota: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    user_key = str(user.get("id") or user.get("email") or "user")

    limited, _ = is_rate_limited(request, "xchat", limit=12, window_s=60, subject=user_key)
    if limited:
        raise HTTPException(
            status_code=429,
            detail="Too many messages sent too quickly. Please wait a moment.",
        )

    if not NVIDIA_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="XChat is currently unavailable. Please try again shortly.",
        )

    remaining, reset_in = _consume_quota(user_key, response, request, btechx_xchat_quota)

    subject_note = (body.subject or "General B.Tech").strip()
    memory_note = (body.memory or "").strip()

    sys_content = f"{_SYSTEM_PROMPT}\nCurrent study focus: {subject_note}."
    if memory_note:
        sys_content += f"\nUser Memory Summary (use subtly to personalize help): {memory_note}"
    api_messages: list[dict] = [{"role": "system", "content": sys_content}]
    for turn in body.messages[-12:]:
        api_messages.append({"role": turn.role, "content": turn.content.strip()})

    use_tools = bool(PINECONE_API_KEY and PINECONE_HOST)
    reply = ""
    searches_done = 0

    for _step in range(4):
        req_body: dict = {
            "model": NVIDIA_MODEL,
            "messages": api_messages,
            "temperature": 0.4,
            "top_p": 0.9,
            "max_tokens": 1024,
            "stream": False,
        }
        if use_tools and _step < 3:
            req_body["tools"] = _VECTOR_TOOLS
            req_body["tool_choice"] = "auto"

        req = urllib.request.Request(
            _NVIDIA_ENDPOINT,
            data=json.dumps(req_body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {NVIDIA_API_KEY}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError:
            raise HTTPException(
                status_code=502,
                detail="XChat could not generate a response right now. Please try again.",
            )
        except Exception:
            raise HTTPException(
                status_code=502,
                detail="XChat connection timed out. Please try again.",
            )

        choices = data.get("choices") or []
        msg = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
        tool_calls = msg.get("tool_calls") or []

        if tool_calls and use_tools and _step < 3:
            api_messages.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": tool_calls,
            })
            for tc in tool_calls:
                fn = tc.get("function") or {}
                if fn.get("name") == "search_vector_db":
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except Exception:
                        args = {}
                    q = str(args.get("query") or "").strip()
                    k = max(4, min(10, int(args.get("top_k") or 6)))
                    searches_done += 1
                    result_txt = _retrieve_pinecone_context(q, top_k=k)
                    api_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id") or f"call_{searches_done}",
                        "content": result_txt or "No matching chunks found for that query. Try another query.",
                    })
            continue

        reply = str(msg.get("content") or "").strip()
        break

    if not reply:
        raise HTTPException(
            status_code=502,
            detail="XChat received an empty response. Please try again.",
        )

    return {
        "ok": True,
        "reply": reply,
        "remaining": remaining,
        "limit": _DAILY_LIMIT,
        "reset_in": reset_in,
        "searches": searches_done,
    }


@router.post("/memory")
def xchat_update_memory(
    body: XChatMemoryRequest,
    request: Request,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    user_key = str(user.get("id") or user.get("email") or "user")

    limited, _ = is_rate_limited(request, "xchat_mem", limit=10, window_s=60, subject=user_key)
    if limited:
        raise HTTPException(
            status_code=429,
            detail="Please wait a moment before updating memory.",
        )

    if not NVIDIA_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Memory update is currently unavailable.",
        )

    convo_lines = []
    for turn in body.recent_messages[-24:]:
        speaker = "User" if turn.role == "user" else "Assistant"
        convo_lines.append(f"{speaker}: {turn.content.strip()[:500]}")
    transcript = "\n".join(convo_lines)
    existing = (body.existing_memory or "").strip()

    prompt = (
        "Analyze the user's chats and existing memory below, and write ONE short paragraph "
        "(maximum 55 words, plain text, no bullet points, no headings) describing who this user is, "
        "what they do or study, their subjects/interests, and current goals.\n\n"
        f"Existing memory: {existing or 'None'}\n\n"
        f"Recent chats:\n{transcript}"
    )

    payload = json.dumps(
        {
            "model": NVIDIA_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": "You summarize user profiles from chat history into one concise paragraph.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.3,
            "max_tokens": 140,
            "stream": False,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        _NVIDIA_ENDPOINT,
        data=payload,
        headers={
            "Authorization": f"Bearer {NVIDIA_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=502,
            detail="Could not update memory right now.",
        )

    choices = data.get("choices") or []
    summary = ""
    if choices and isinstance(choices[0], dict):
        summary = str((choices[0].get("message") or {}).get("content") or "").strip()

    if not summary:
        raise HTTPException(status_code=502, detail="Empty memory summary.")

    return {"ok": True, "memory": summary[:1000]}
