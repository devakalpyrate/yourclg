"""Restore Google Drive PDFs from Data/pdf-links.json to local Data/ folders."""
import http.cookiejar
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINKS_FILE = ROOT / "Data" / "pdf-links.json"


def extract_drive_id(url: str) -> str:
    m = re.search(r"/d/([a-zA-Z0-9_-]{10,})", url or "")
    if m:
        return m.group(1)
    m2 = re.search(r"[?&]id=([a-zA-Z0-9_-]{10,})", url or "")
    return m2.group(1) if m2 else ""


def download_drive_file(file_id: str, dest: Path) -> bool:
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", "Mozilla/5.0")]
    url = f"https://drive.google.com/uc?export=download&id={file_id}"
    with opener.open(url, timeout=45) as resp:
        data = resp.read()
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if b"%PDF" not in data[:16] and "text/html" in ctype:
            html = data.decode("utf-8", errors="ignore")
            m = re.search(r'confirm=([0-9A-Za-z_-]+)', html)
            uuid_m = re.search(r'name="uuid"\s+value="([^"]+)"', html)
            if m:
                confirm_url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm={m.group(1)}"
                if uuid_m:
                    confirm_url += f"&uuid={uuid_m.group(1)}"
                with opener.open(confirm_url, timeout=60) as r2:
                    data = r2.read()
    if not data or len(data) < 500 or b"<html" in data[:200].lower():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return True


def main():
    data = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
    items = []
    for yr_key, arr in (data.get("syllabus") or {}).items():
        if isinstance(arr, list):
            for it in arr:
                items.append(("syllabus", yr_key, it))
    for yr_key, subj_map in (data.get("subjects") or {}).items():
        if isinstance(subj_map, dict):
            for subj_key, arr in subj_map.items():
                if isinstance(arr, list):
                    for it in arr:
                        items.append((f"subjects/{yr_key}/{subj_key}", yr_key, it))

    seen_ids = set()
    downloaded = 0
    already_local = 0
    failed = []

    for kind, yr_key, it in items:
        if not isinstance(it, dict):
            continue
        url = str(it.get("url") or "").strip()
        if "drive.google.com" not in url:
            continue
        fid = extract_drive_id(url)
        if not fid or fid in seen_ids:
            continue
        seen_ids.add(fid)

        lp = str(it.get("local_path") or "").strip().replace("\\", "/")
        if not lp:
            if kind == "syllabus":
                yr_folder = "1st Year" if "1st" in yr_key else "2nd Year"
                safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(it.get("id") or fid))
                lp = f"Data/Syllabus/{yr_folder}/{safe_id}.pdf"
            else:
                continue

        dest = ROOT / lp
        if dest.exists() and dest.stat().st_size > 500:
            already_local += 1
            continue

        try:
            ok = download_drive_file(fid, dest)
            if ok:
                downloaded += 1
                print(f"[OK] {lp} ({dest.stat().st_size // 1024} KB)")
            else:
                failed.append((lp, "HTML/not PDF"))
                print(f"[SKIP] {lp}: not a direct PDF")
        except Exception as e:
            failed.append((lp, str(e)))
            print(f"[ERR] {lp}: {e}")

    print(f"Summary -> Already local: {already_local}, Newly downloaded: {downloaded}, Failed: {len(failed)}")


if __name__ == "__main__":
    main()
