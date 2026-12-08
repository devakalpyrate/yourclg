import csv
import random
import re
from pathlib import Path
from typing import Dict, List, Optional, Set
from urllib.parse import quote

from fastapi import APIRouter, Cookie, HTTPException, Request
from pydantic import BaseModel

from backend.auth import verify_access_token
from backend.config import BASE_DIR
from backend.rate_limit import check_rate_limit

router = APIRouter(prefix="/api/paper", tags=["paper"])

SUBJECT_CSV_MAP: Dict[str, Path] = {
    "bee": BASE_DIR / "Data" / "Questions" / "bee.csv",
    "uhv": BASE_DIR / "Data" / "Questions" / "uhv.csv",
    "dbe": BASE_DIR / "Data" / "Questions" / "dbe.csv",
}

TOPIC_STOPWORDS: Set[str] = {
    "what", "when", "where", "which", "whose", "whom", "with", "that", "this",
    "these", "those", "from", "into", "onto", "over", "under", "between", "among",
    "about", "define", "explain", "describe", "state", "write", "list", "give",
    "name", "mention", "distinguish", "differentiate", "compare", "contrast",
    "discuss", "illustrate", "derive", "prove", "show", "find", "calculate",
    "compute", "determine", "evaluate", "solve", "short", "notes", "note",
    "briefly", "brief", "example", "examples", "suitable", "neat", "diagram",
    "diagrams", "advantages", "disadvantages", "applications", "significance",
    "importance", "role", "types", "steps", "properties", "characteristics",
    "following", "relation", "relationship", "using", "used", "need", "used",
    "their", "there", "them", "they", "have", "been", "were", "will", "would",
    "should", "could", "also", "only", "both", "each", "such", "many", "more",
    "most", "some", "very", "how", "why",
}

TOPIC_BUCKETS = [
    ("db_arch", ["schema", "instance", "abstraction", "independence", "architecture", "three-schema", "three-level", "dbms", "file system"]),
    ("er_model", ["entity", "attribute", "relationship", "cardinality", "participation", "weak entity", "er diagram", "eer", "generalization", "specialization", "aggregation"]),
    ("keys_constraints", ["super key", "candidate key", "primary key", "foreign key", "referential", "integrity", "domain constraint", "entity integrity"]),
    ("sql_joins", ["sql", "ddl", "dml", "dcl", "tcl", "join", "outer join", "inner join", "natural join", "view", "aggregate", "group by", "having", "nested", "correlated", "trigger", "cursor", "self join"]),
    ("rel_algebra", ["relational algebra", "selection", "projection", "rename", "division", "cartesian", "union", "set difference"]),
    ("rel_calculus", ["relational calculus", "tuple relational", "domain relational", "trc", "drc"]),
    ("anomalies", ["anomaly", "anomalies", "insertion", "deletion", "update anomaly", "redundancy"]),
    ("fd_axioms", ["functional dependency", "armstrong", "axiom", "closure", "f+", "x+", "equivalent", "minimal cover", "canonical"]),
    ("normal_forms", ["1nf", "2nf", "3nf", "bcnf", "4nf", "5nf", "normal form", "normalization", "partial dependency", "transitive dependency", "multivalued"]),
    ("decomposition", ["decomposition", "lossless", "dependency preservation", "dependency preserving"]),
    ("acid_states", ["acid", "atomicity", "consistency", "isolation", "durability", "transaction state", "state diagram"]),
    ("serializability", ["serializability", "serializable", "conflict", "view serializable", "precedence", "schedule", "serial schedule"]),
    ("concurrency", ["2pl", "two-phase locking", "lock", "deadlock", "wait-die", "wound-wait", "timestamp", "thomas", "dirty read", "lost update"]),
    ("recovery", ["recovery", "log", "wal", "write-ahead", "checkpoint", "shadow paging", "deferred", "immediate", "aries", "failure"]),
]


class GeneratePaperRequest(BaseModel):
    subject_key: str
    exam_mode: str = "mid"


def _norm_q_text(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", "", str(text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _format_math_text(raw: str) -> str:
    s = str(raw or "")
    s = s.replace("<->", " $\\leftrightarrow$ ")
    s = s.replace("->", "$\\rightarrow$")
    s = re.sub(r"sigma_\{([^}]+)\}", lambda m: f"$\\sigma_{{{m.group(1)}}}$", s)
    s = re.sub(r"pi_\{([^}]+)\}", lambda m: f"$\\pi_{{{m.group(1)}}}$", s)
    s = re.sub(r"\b([PQR])\s*\*\s*([PQR])\b", lambda m: f"${m.group(1)} \\bowtie {m.group(2)}$", s)
    s = re.sub(r"\b(X|F)\+", lambda m: f"${m.group(1)}^+$", s)
    return s


def _format_question_html(raw_text: str) -> str:
    text = str(raw_text or "").strip()
    has_num = bool(re.search(r"\(1\)\s+", text) and re.search(r"\(2\)\s+", text))
    has_roman = bool(re.search(r"\(i\)\s+", text) and re.search(r"\(ii\)\s+", text))

    if not has_num and not has_roman:
        return _format_math_text(text)

    if has_num:
        token_re = re.compile(r"\s*(?:[;:]\s*)?(?=\((?:[1-9]|10)\)\s+)")
        item_re = re.compile(r"^(\(\d+\))\s+([\s\S]+)$")
    else:
        token_re = re.compile(r"\s*(?:[;:]\s*)?(?=\((?:i|ii|iii|iv|v|vi|vii|viii)\)\s+)")
        item_re = re.compile(r"^(\((?:i|ii|iii|iv|v|vi|vii|viii)\))\s+([\s\S]+)$")

    parts = [p.strip() for p in token_re.split(text) if p and p.strip()]
    if len(parts) < 2:
        return _format_math_text(text)

    lead = ""
    items = []
    for idx, p in enumerate(parts):
        m = item_re.match(p)
        if m:
            body = re.sub(r"[;]+$", "", m.group(2)).strip()
            items.append((m.group(1), body))
        elif idx == 0:
            lead = re.sub(r"[;]+$", "", p).strip()
        else:
            items.append(("", p))

    if len(items) < 2:
        return _format_math_text(text)

    out = f'<span class="q-text">{_format_math_text(lead)}</span>' if lead else ""
    out += '<div class="q-sublist">'
    for num, body in items:
        out += (
            '<div class="q-sublist-item">'
            f'<span class="q-sublist-num">{num}</span>'
            f'<span class="q-sublist-body">{_format_math_text(body)}</span>'
            "</div>"
        )
    out += "</div>"
    return out


def _render_diagram_html(diagram_path: str) -> str:
    if not diagram_path:
        return ""
    safe_src = quote(diagram_path, safe="/:_.-")
    return (
        '<div class="question-diagram-wrap">'
        f'<img src="{safe_src}" alt="Question Diagram" class="question-diagram-img" loading="eager" />'
        "</div>"
    )


def _resolve_csv_path(subject_key: str) -> Optional[Path]:
    clean_key = str(subject_key or "").strip().lower()
    if not clean_key or not re.fullmatch(r"[a-z0-9_-]+", clean_key):
        return None
    if clean_key in SUBJECT_CSV_MAP:
        return SUBJECT_CSV_MAP[clean_key]
    candidate = (BASE_DIR / "Data" / "Questions" / f"{clean_key}.csv").resolve()
    questions_root = (BASE_DIR / "Data" / "Questions").resolve()
    if candidate.parent == questions_root and candidate.is_file():
        return candidate
    return None


def _load_questions(subject_key: str) -> List[dict]:
    csv_path = _resolve_csv_path(subject_key)
    if not csv_path or not csv_path.exists():
        return []

    rows: List[dict] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        next(reader, None)  # skip header
        for values in reader:
            if len(values) < 3:
                continue
            col0 = values[0].strip()
            col1 = values[1].strip()
            col2 = values[2].strip()
            col3 = values[3].strip() if len(values) >= 4 else ""
            col4 = values[4].strip() if len(values) >= 5 else ""

            if not col0.isdigit():
                continue
            chapter = int(col0)
            mark: Optional[int] = None
            question = ""
            if col1.isdigit():
                mark = int(col1)
                question = col2
            elif col2.isdigit():
                mark = int(col2)
                question = col1

            diagram = col3 if (col3 and re.search(r"\.(png|jpe?g|webp|gif|svg)$", col3, re.I)) else ""
            expected_marks = int(col4) if col4.isdigit() else mark

            if mark is not None and question:
                rows.append(
                    {
                        "chapter": chapter,
                        "mark": mark,
                        "expectedMarks": expected_marks,
                        "question": question,
                        "diagram": diagram,
                    }
                )
    return rows


def _topic_profile(q_text: str):
    lower = str(q_text or "").lower()
    buckets = set()
    for tag, keywords in TOPIC_BUCKETS:
        if any(kw in lower for kw in keywords):
            buckets.add(tag)
    words = {w for w in _norm_q_text(q_text).split(" ") if len(w) > 3 and w not in TOPIC_STOPWORDS}
    return buckets, words


def _compute_topic_similarity(q_a: str, q_b: str) -> int:
    b_a, w_a = _topic_profile(q_a)
    b_b, w_b = _topic_profile(q_b)
    return 10 * len(b_a & b_b) + 2 * len(w_a & w_b)


def _pick_with_cross_set(
    pool: List[dict],
    count: int,
    used_in_paper: Set[str],
    global_used: Set[str],
) -> List[dict]:
    available = [q for q in pool if _norm_q_text(q["question"]) not in used_in_paper]
    fresh = [q for q in available if _norm_q_text(q["question"]) not in global_used]
    reused = [q for q in available if _norm_q_text(q["question"]) in global_used]
    random.shuffle(fresh)
    random.shuffle(reused)
    chosen = (fresh + reused)[:count]
    for q in chosen:
        k = _norm_q_text(q["question"])
        used_in_paper.add(k)
        global_used.add(k)
    return chosen


def _build_set_html(
    questions: List[dict],
    exam_mode: str,
    global_used: Set[str],
) -> str:
    used_in_paper: Set[str] = set()

    if exam_mode == "mid":
        pool2_ch1 = [q for q in questions if q["chapter"] == 1 and q["mark"] == 2]
        pool2_ch2 = [q for q in questions if q["chapter"] == 2 and q["mark"] == 2]
        ch1_picked = _pick_with_cross_set(pool2_ch1, 2, used_in_paper, global_used)
        ch2_picked = _pick_with_cross_set(pool2_ch2, 2, used_in_paper, global_used)
        rem2 = [q for q in questions if q["chapter"] in (1, 2) and q["mark"] == 2]
        rand5 = _pick_with_cross_set(rem2, 1, used_in_paper, global_used)
        shuffled2m = ch1_picked + ch2_picked + rand5
        random.shuffle(shuffled2m)

        pool5_ch1 = [q for q in questions if q["chapter"] == 1 and (q["expectedMarks"] == 5 or q["mark"] == 5)]
        pool_long_ch1 = pool5_ch1 or [q for q in questions if q["chapter"] == 1 and q["mark"] == 7]
        pool5_ch2 = [q for q in questions if q["chapter"] == 2 and (q["expectedMarks"] == 5 or q["mark"] == 5)]
        pool_long_ch2 = pool5_ch2 or [q for q in questions if q["chapter"] == 2 and q["mark"] == 7]

        q2a = (_pick_with_cross_set(pool_long_ch1, 1, used_in_paper, global_used) or [None])[0]
        q2b = (_pick_with_cross_set(pool_long_ch2, 1, used_in_paper, global_used) or [None])[0]

        third_ch = 1 if random.random() < 0.5 else 2
        primary_third = pool_long_ch1 if third_ch == 1 else pool_long_ch2
        fallback_third = pool_long_ch2 if third_ch == 1 else pool_long_ch1
        q2c = (_pick_with_cross_set(primary_third, 1, used_in_paper, global_used) or [None])[0]
        if not q2c:
            q2c = (_pick_with_cross_set(fallback_third, 1, used_in_paper, global_used) or [None])[0]

        long_qs = [q for q in (q2a, q2b, q2c) if q]
        bits_q1 = ["(a)", "(b)", "(c)", "(d)", "(e)"]
        bits_q2 = ["(a)", "(b)", "(c)"]

        html = (
            '<div class="paper-section">'
            '<div class="paper-section-head">'
            "<span>Q1. Answer ALL the following questions:</span>"
            '<span class="paper-section-marks">[5 &times; 2 = 10 Marks]</span>'
            "</div>"
            '<ul class="question-list" style="padding-left: 14px;">'
        )
        for idx, q in enumerate(shuffled2m):
            lbl = bits_q1[idx] if idx < len(bits_q1) else f"({idx + 1})"
            html += (
                '<li class="question-item">'
                f'<span class="q-number">{lbl}</span>'
                f'<span class="q-text">{_format_question_html(q["question"])}</span>'
                f'<span class="q-meta">[Ch-{q["chapter"]}] [2M]</span>'
                f'{_render_diagram_html(q["diagram"])}'
                "</li>"
            )
        html += "</ul></div>"

        html += (
            '<div class="paper-section">'
            '<div class="paper-section-head">'
            "<span>Q2. Answer any TWO of the following:</span>"
            '<span class="paper-section-marks">[2 &times; 5 = 10 Marks]</span>'
            "</div>"
            '<ul class="question-list" style="padding-left: 14px;">'
        )
        for idx, q in enumerate(long_qs):
            lbl = bits_q2[idx] if idx < len(bits_q2) else f"({idx + 1})"
            html += (
                '<li class="question-item">'
                f'<span class="q-number">{lbl}</span>'
                f'<span class="q-text">{_format_question_html(q["question"])}</span>'
                f'<span class="q-meta">[Ch-{q["chapter"]}] [5M]</span>'
                f'{_render_diagram_html(q["diagram"])}'
                "</li>"
            )
        html += "</ul></div>"
        return html

    # End-Sem Mode (100 Marks)
    part_a = []
    for ch in range(1, 6):
        ch_pool2 = [q for q in questions if q["chapter"] == ch and q["mark"] == 2]
        part_a.extend(_pick_with_cross_set(ch_pool2, 3, used_in_paper, global_used))

    def pick_related_unused_2m(primary_q: dict, chapter: int) -> Optional[dict]:
        candidates = [
            q for q in questions
            if q["chapter"] == chapter and q["mark"] == 2 and _norm_q_text(q["question"]) not in used_in_paper
        ]
        if not candidates:
            return None
        scored = []
        for cand in candidates:
            sim = _compute_topic_similarity(primary_q["question"], cand["question"])
            fresh_bonus = 0 if _norm_q_text(cand["question"]) in global_used else 3
            scored.append((sim + fresh_bonus, random.random(), cand))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        chosen = scored[0][2]
        k = _norm_q_text(chosen["question"])
        used_in_paper.add(k)
        global_used.add(k)
        return chosen

    def get_long_questions(chapter: int, count: int) -> List[dict]:
        pool_true7 = [q for q in questions if q["chapter"] == chapter and q["mark"] == 7 and q["expectedMarks"] == 7]
        pool_short5 = [
            q for q in questions
            if q["chapter"] == chapter and (q["mark"] == 5 or (q["mark"] == 7 and q["expectedMarks"] == 5))
        ]
        picked: List[dict] = []
        diag5 = [q for q in pool_short5 if q["diagram"]]
        non_diag5 = [q for q in pool_short5 if not q["diagram"]]

        if len(pool_true7) >= count:
            want5 = 1 if (diag5 and count >= 2) else 0
            if want5 > 0:
                picked.extend(_pick_with_cross_set(diag5, 1, used_in_paper, global_used))
            rem = count - len(picked)
            picked.extend(_pick_with_cross_set(pool_true7, rem, used_in_paper, global_used))
        else:
            picked.extend(_pick_with_cross_set(pool_true7, len(pool_true7), used_in_paper, global_used))
            rem = count - len(picked)
            if rem > 0:
                picked.extend(_pick_with_cross_set(diag5 + non_diag5, rem, used_in_paper, global_used))

        if len(picked) < count:
            fallback_any = [q for q in questions if q["chapter"] == chapter and q["mark"] in (5, 7)]
            picked.extend(_pick_with_cross_set(fallback_any, count - len(picked), used_in_paper, global_used))

        random.shuffle(picked)
        out_entries = []
        for q in picked:
            if q["expectedMarks"] == 5 or q["mark"] == 5:
                pair2 = pick_related_unused_2m(q, chapter)
                if pair2:
                    out_entries.append({"type": "pair5_2", "primary": q, "secondary": pair2})
                    continue
            out_entries.append({"type": "single7", "primary": q})
        return out_entries

    sub_labels = ["(a)", "(b)", "(c)"]
    part_a_bits = ["(a)", "(b)", "(c)", "(d)", "(e)", "(f)", "(g)", "(h)", "(i)", "(j)", "(k)", "(l)", "(m)", "(n)", "(o)"]

    html = (
        '<div class="paper-section">'
        '<div class="paper-section-head">'
        "<span>Part — A (Short Answer Questions &bull; Compulsory)</span>"
        '<span class="paper-section-marks">[15 &times; 2 = 30 Marks]</span>'
        "</div>"
        '<div style="display: flex; justify-content: space-between; align-items: baseline; font-weight: 800; font-family: \'Inter\', system-ui, sans-serif; font-size: 0.98rem; margin-bottom: 10px; color: #000000;">'
        "<span>Q1. Answer ALL the following questions:</span>"
        '<span style="font-size: 0.86rem; color: #444444; font-weight: 600;">[3 from each Module I to V]</span>'
        "</div>"
        '<ul class="question-list" style="padding-left: 14px;">'
    )
    for idx, q in enumerate(part_a):
        lbl = part_a_bits[idx] if idx < len(part_a_bits) else f"({idx + 1})"
        html += (
            '<li class="question-item">'
            f'<span class="q-number">{lbl}</span>'
            f'<span class="q-text">{_format_question_html(q["question"])}</span>'
            f'<span class="q-meta">[Ch-{q["chapter"]}] [2M]</span>'
            f'{_render_diagram_html(q["diagram"])}'
            "</li>"
        )
    html += "</ul></div>"

    html += (
        '<div class="paper-section">'
        '<div class="paper-section-head">'
        "<span>Part — B (Long Answer Questions)</span>"
        '<span class="paper-section-marks">[5 &times; 14 = 70 Marks]</span>'
        "</div>"
    )

    def render_sub_item(s_idx: int, entry: dict) -> str:
        if entry["type"] == "pair5_2":
            q5 = entry["primary"]
            q2 = entry["secondary"]
            return (
                '<li class="question-item" style="margin-bottom: 12px;">'
                f'<span class="q-number" style="font-weight: 700; color: #000000;">{sub_labels[s_idx]}</span>'
                '<span class="q-text" style="font-weight: 600;">Answer both related parts:</span>'
                f'<span class="q-meta">[Ch-{q5["chapter"]}] [5+2=7M]</span>'
                '<div class="sub-part-block">'
                '<div class="sub-part-line">'
                '<span class="sub-part-label">(i)</span>'
                f'<span class="q-text">{_format_question_html(q5["question"])}</span>'
                '<span class="sub-part-marks">[5M]</span>'
                "</div>"
                f'{_render_diagram_html(q5["diagram"])}'
                '<div class="sub-part-line">'
                '<span class="sub-part-label">(ii)</span>'
                f'<span class="q-text">{_format_question_html(q2["question"])}</span>'
                '<span class="sub-part-marks">[2M]</span>'
                "</div>"
                f'{_render_diagram_html(q2["diagram"])}'
                "</div></li>"
            )
        q = entry["primary"]
        return (
            '<li class="question-item" style="margin-bottom: 10px;">'
            f'<span class="q-number" style="font-weight: 700; color: #000000;">{sub_labels[s_idx]}</span>'
            f'<span class="q-text">{_format_question_html(q["question"])}</span>'
            f'<span class="q-meta">[Ch-{q["chapter"]}] [7M]</span>'
            f'{_render_diagram_html(q["diagram"])}'
            "</li>"
        )

    def render_block(q_num: int, mod_roman: str, sub_list: List[dict], compulsory: bool) -> str:
        prompt = (
            f"Q{q_num}. [Module — {mod_roman}] Answer BOTH of the following (Compulsory):"
            if compulsory
            else f"Q{q_num}. [Module — {mod_roman}] Answer any TWO of the following:"
        )
        items_html = "".join(render_sub_item(i, entry) for i, entry in enumerate(sub_list))
        return (
            '<div class="main-question-block" style="margin-bottom: 22px; padding-bottom: 12px; border-bottom: 1px dashed #cccccc;">'
            '<div style="display: flex; justify-content: space-between; align-items: baseline; font-weight: 800; font-family: \'Inter\', system-ui, sans-serif; font-size: 0.98rem; margin-bottom: 10px; color: #000000;">'
            f"<span>{prompt}</span>"
            '<span style="font-size: 0.88rem; color: #333333;">[2 &times; 7 = 14 Marks]</span>'
            "</div>"
            '<ul class="sub-question-list" style="list-style: none; padding-left: 14px; margin: 0;">'
            f"{items_html}"
            "</ul></div>"
        )

    html += render_block(2, "I", get_long_questions(1, 3), False)
    html += render_block(3, "II", get_long_questions(2, 3), False)
    html += render_block(4, "III", get_long_questions(3, 3), False)
    html += render_block(5, "IV", get_long_questions(4, 2), True)
    html += render_block(6, "V", get_long_questions(5, 2), True)
    html += "</div>"
    return html


@router.post("/generate")
def generate_paper_sets(
    payload: GeneratePaperRequest,
    request: Request,
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
):
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    check_rate_limit(
        request,
        "paper_generate",
        limit=15,
        window_s=60,
        subject=str(user.get("id") or user.get("email") or ""),
    )

    subject_key = payload.subject_key.strip().lower()
    exam_mode = payload.exam_mode.strip().lower()
    if exam_mode not in ("mid", "end"):
        raise HTTPException(status_code=400, detail="Invalid exam mode.")

    questions = _load_questions(subject_key)
    if not questions:
        raise HTTPException(status_code=404, detail="Question bank not available for this subject.")

    global_used: Set[str] = set()
    sets = {
        str(s): _build_set_html(questions, exam_mode, global_used)
        for s in range(1, 6)
    }
    return {"ok": True, "subject_key": subject_key, "exam_mode": exam_mode, "sets": sets}
