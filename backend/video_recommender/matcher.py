"""Stage A: free matching on title, description, tags, and chapter timestamps."""
from backend.video_recommender import embeddings
from backend.video_recommender.metadata_parser import clean_description, parse_chapters
from backend.video_recommender.normalize import content_tokens


def keyword_score(
    query_tokens: list,
    title: str,
    description: str,
    tags: list,
    chapters: list,
) -> float:
    if not query_tokens:
        return 0.0
    title_t = set(content_tokens(title))
    other_t = (
        set(content_tokens(description))
        | set(content_tokens(" ".join(tags)))
        | set(content_tokens(" ".join(c[1] for c in chapters)))
    )
    total = 0.0
    uniq = set(query_tokens)
    for t in uniq:
        if t in title_t:
            total += 1.0
        elif t in other_t:
            total += 0.5
    return min(1.0, total / len(uniq))


def score_candidates(qi: dict, videos: list) -> list:
    query_text = f"{qi['topic']} {qi['original_query']}".strip()
    q_tokens = content_tokens(query_text)

    jobs = []
    for i, v in enumerate(videos):
        v["chapters"] = parse_chapters(v.get("description", ""))
        jobs.append((i, "title", v.get("title", "")))
        desc = clean_description(v.get("description", ""))
        if desc:
            jobs.append((i, "desc", desc))
        for j, (_, ch_title) in enumerate(v["chapters"]):
            jobs.append((i, f"chapter:{j}", ch_title))
    sims = embeddings.similarity(query_text, [j[2] for j in jobs])

    per_video = {
        i: {"title": 0.0, "desc": 0.0, "chapter": 0.0, "best_ch": None}
        for i in range(len(videos))
    }
    for (i, kind, _), s in zip(jobs, sims):
        slot = per_video[i]
        if kind == "title":
            slot["title"] = s
        elif kind == "desc":
            slot["desc"] = s
        elif s > slot["chapter"]:
            slot["chapter"], slot["best_ch"] = s, int(kind.split(":")[1])

    for i, v in enumerate(videos):
        p = per_video[i]
        v["keyword"] = keyword_score(
            q_tokens,
            v.get("title", ""),
            clean_description(v.get("description", ""), 2000),
            v.get("tags", []),
            v["chapters"],
        )
        v["semantic_raw"] = max(
            0.5 * p["title"] + 0.3 * p["desc"] + 0.2 * p["chapter"],
            0.7 * p["chapter"] + 0.3 * p["title"],
        )
        v["best_chapter"] = None
        if p["best_ch"] is not None:
            start, ch_title = v["chapters"][p["best_ch"]]
            v["best_chapter"] = {"start": start, "title": ch_title, "sim": p["chapter"]}
    return videos
