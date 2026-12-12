"""Extract plain text from Data/Subjects, Data/Syllabus, and Data/Questions,
chunk into overlapping segments, embed with NVIDIA NIM, and upsert into Pinecone.
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import fitz  # PyMuPDF

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import NVIDIA_API_KEY, NVIDIA_EMBED_MODEL, PINECONE_API_KEY, PINECONE_HOST  # noqa: E402

NVIDIA_EMBED_URL = "https://integrate.api.nvidia.com/v1/embeddings"
TARGET_DIRS = [
    ("subjects", ROOT / "Data" / "Subjects"),
    ("syllabus", ROOT / "Data" / "Syllabus"),
    ("questions", ROOT / "Data" / "Questions"),
]
CHUNK_SIZE = 900
CHUNK_OVERLAP = 120
EMBED_BATCH_SIZE = 24
UPSERT_BATCH_SIZE = 50


def clean_whitespace(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text


def extract_plain_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        doc = fitz.open(str(path))
        parts = [page.get_text("text") or "" for page in doc]
        doc.close()
        return clean_whitespace(" ".join(parts))
    if ext == ".json":
        raw = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        texts = []
        def walk(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k in ("question", "q", "title", "topic", "subject", "answer", "a", "unit", "module", "text", "name"):
                        if isinstance(v, str):
                            texts.append(v)
                        else:
                            walk(v)
                    else:
                        walk(v)
            elif isinstance(obj, list):
                for item in obj:
                    walk(item)
            elif isinstance(obj, str) and len(obj.strip()) > 3:
                texts.append(obj)
        walk(raw)
        return clean_whitespace(" ".join(texts))
    if ext in (".txt", ".md", ".csv"):
        return clean_whitespace(path.read_text(encoding="utf-8", errors="ignore"))
    return ""


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    if not text:
        return []
    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(n, start + size)
        chunk = text[start:end].strip()
        if len(chunk) >= 40:
            chunks.append(chunk)
        if end >= n:
            break
        start = max(start + 1, end - overlap)
    return chunks


def embed_batch(texts: list[str]) -> list[list[float]]:
    payload = json.dumps({
        "model": NVIDIA_EMBED_MODEL,
        "input": texts,
        "input_type": "passage",
        "encoding_format": "float",
        "truncate": "END",
    }).encode("utf-8")
    for attempt in range(4):
        req = urllib.request.Request(
            NVIDIA_EMBED_URL,
            data=payload,
            headers={
                "Authorization": f"Bearer {NVIDIA_API_KEY}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
            return [item["embedding"] for item in items]
        except Exception as e:
            if attempt == 3:
                raise
            print(f"[EMBED RETRY {attempt + 1}] {e}")
            time.sleep(2 * (attempt + 1))


def upsert_batch(vectors: list[dict]) -> None:
    url = f"https://{PINECONE_HOST}/vectors/upsert"
    payload = json.dumps({"vectors": vectors, "namespace": "btechx"}).encode("utf-8")
    for attempt in range(4):
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Api-Key": PINECONE_API_KEY,
                "Content-Type": "application/json",
                "X-Pinecone-API-Version": "2024-07",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                resp.read()
            return
        except Exception as e:
            if attempt == 3:
                raise
            print(f"[UPSERT RETRY {attempt + 1}] {e}")
            time.sleep(2 * (attempt + 1))


def wait_for_pinecone_ready() -> None:
    for _ in range(20):
        req = urllib.request.Request(
            "https://api.pinecone.io/indexes",
            headers={"Api-Key": PINECONE_API_KEY},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            for idx in json.loads(r.read().decode()).get("indexes", []):
                if idx.get("host") == PINECONE_HOST and idx.get("status", {}).get("ready"):
                    return
        time.sleep(2)


def main():
    if not NVIDIA_API_KEY or not PINECONE_API_KEY or not PINECONE_HOST:
        raise RuntimeError("Missing NVIDIA_API_KEY, PINECONE_API_KEY, or PINECONE_HOST in .env")

    wait_for_pinecone_ready()

    all_records = []
    for category, folder in TARGET_DIRS:
        if not folder.exists():
            continue
        for root_dir, _, files in os.walk(folder):
            for fname in sorted(files):
                fpath = Path(root_dir) / fname
                if fpath.suffix.lower() not in (".pdf", ".json", ".txt", ".md"):
                    continue
                try:
                    plain = extract_plain_text(fpath)
                except Exception as exc:
                    print(f"[SKIP] {fpath.name}: {exc}")
                    continue
                if not plain:
                    continue
                rel = str(fpath.relative_to(ROOT)).replace("\\", "/")
                parts = rel.split("/")
                subject = parts[3] if len(parts) > 4 else (parts[2] if len(parts) > 3 else category)
                for idx, chunk in enumerate(chunk_text(plain)):
                    vec_id = hashlib.sha1(f"{rel}#{idx}".encode("utf-8")).hexdigest()[:24]
                    all_records.append({
                        "id": vec_id,
                        "text": chunk,
                        "metadata": {
                            "source": rel,
                            "category": category,
                            "subject": subject,
                            "chunk_index": idx,
                            "text": chunk,
                        },
                    })

    start_at = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    print(f"Total chunks prepared: {len(all_records)} (starting at {start_at})")

    upserted = start_at
    pending_vectors = []
    for i in range(start_at, len(all_records), EMBED_BATCH_SIZE):
        batch = all_records[i : i + EMBED_BATCH_SIZE]
        texts = [r["text"] for r in batch]
        try:
            embeddings = embed_batch(texts)
        except urllib.error.HTTPError as e:
            print(f"[EMBED ERR] batch {i}: {e.code} {e.read().decode()[:160]}")
            time.sleep(2)
            continue
        for rec, vec in zip(batch, embeddings):
            pending_vectors.append({
                "id": rec["id"],
                "values": vec,
                "metadata": rec["metadata"],
            })
        if len(pending_vectors) >= UPSERT_BATCH_SIZE:
            upsert_batch(pending_vectors)
            upserted += len(pending_vectors)
            print(f"Upserted {upserted}/{len(all_records)} chunks...")
            pending_vectors = []

    if pending_vectors:
        upsert_batch(pending_vectors)
        upserted += len(pending_vectors)

    print(f"DONE! Total upserted to Pinecone: {upserted}")


if __name__ == "__main__":
    main()
