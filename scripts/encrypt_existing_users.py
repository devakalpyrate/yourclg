"""Idempotent migration script to encrypt existing plain-text rows in public.users & public.deleted_users.

Usage:
    python scripts/encrypt_existing_users.py --dry-run
    python scripts/encrypt_existing_users.py
"""
import argparse
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from psycopg2.extras import RealDictCursor  # noqa: E402

from backend.core.crypto import decrypt_text, encrypt_text, hash_email  # noqa: E402
from backend.core.database import (  # noqa: E402
    _ensure_two_table_schema,
    _is_rest_configured,
    _rest_request,
    get_db_conn,
    is_db_configured,
)

USER_FIELDS = (
    ("name", 80),
    ("email", 320),
    ("phone", 20),
    ("college_name", 120),
    ("course", 80),
    ("branch", 80),
)


def _needs_user_patch(row: dict) -> dict:
    patch: dict = {}
    plain_email = decrypt_text(str(row.get("email") or "")).strip().lower()
    if plain_email:
        eh = hash_email(plain_email)
        if row.get("email_hash") != eh:
            patch["email_hash"] = eh
    for field, max_len in USER_FIELDS:
        raw = str(row.get(field) or "").strip()
        if raw and not raw.startswith("aes256gcm."):
            val = plain_email if field == "email" and plain_email else raw
            patch[field] = encrypt_text(val, max_len=max_len)
    return patch


def migrate_pg(dry_run: bool) -> bool:
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_two_table_schema(cur)
                cur.execute(
                    "SELECT id::text, name, email, phone, college_name, course, branch, email_hash FROM public.users;"
                )
                users = cur.fetchall()
                u_changed = 0
                for row in users:
                    patch = _needs_user_patch(dict(row))
                    if patch:
                        u_changed += 1
                        if not dry_run:
                            cols = ", ".join(f"{k} = %s" for k in patch.keys())
                            cur.execute(
                                f"UPDATE public.users SET {cols}, updated_at = NOW() WHERE id = %s::uuid;",
                                (*patch.values(), row["id"]),
                            )

                cur.execute("SELECT id, name, email, reason, email_hash FROM public.deleted_users;")
                deleted = cur.fetchall()
                d_changed = 0
                for row in deleted:
                    plain_email = str(row.get("email") or "").strip().lower()
                    eh = hash_email(plain_email) if plain_email else str(row.get("email_hash") or "")
                    if plain_email or str(row.get("name") or "").strip() or str(row.get("reason") or "").strip() or (eh and row.get("email_hash") != eh):
                        d_changed += 1
                        if not dry_run:
                            cur.execute(
                                "UPDATE public.deleted_users SET name = '', email = '', reason = '', email_hash = %s WHERE id = %s;",
                                (eh, row["id"]),
                            )
            print(f"[PG] users scanned={len(users)} to_update={u_changed} | deleted_users scanned={len(deleted)} to_scrub={d_changed} (dry_run={dry_run})")
            return True
    except Exception as exc:
        print(f"[PG] migration failed/skipped: {exc}")
        return False


def migrate_rest(dry_run: bool) -> bool:
    if not _is_rest_configured():
        return False
    users = _rest_request("GET", "users?select=id,name,email,phone,college_name,course,branch,email_hash&limit=1000") or []
    u_changed = 0
    for row in users:
        patch = _needs_user_patch(row)
        if patch:
            u_changed += 1
            if not dry_run:
                _rest_request("PATCH", f"users?id=eq.{quote(str(row['id']), safe='')}", patch, prefer="return=minimal")

    deleted = _rest_request("GET", "deleted_users?select=id,name,email,reason,email_hash&limit=1000") or []
    d_changed = 0
    for row in deleted:
        plain_email = str(row.get("email") or "").strip().lower()
        eh = hash_email(plain_email) if plain_email else str(row.get("email_hash") or "")
        if plain_email or str(row.get("name") or "").strip() or str(row.get("reason") or "").strip() or (eh and row.get("email_hash") != eh):
            d_changed += 1
            if not dry_run:
                _rest_request(
                    "PATCH",
                    f"deleted_users?id=eq.{quote(str(row['id']), safe='')}",
                    {"name": "", "email": "", "reason": "", "email_hash": eh},
                    prefer="return=minimal",
                )
    print(f"[REST] users scanned={len(users)} to_update={u_changed} | deleted_users scanned={len(deleted)} to_scrub={d_changed} (dry_run={dry_run})")
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Report rows needing encryption without modifying DB.")
    args = parser.parse_args()
    if not is_db_configured():
        print("Database is not configured.")
        return 1
    if migrate_pg(args.dry_run):
        return 0
    if migrate_rest(args.dry_run):
        return 0
    print("Could not connect via PG or REST.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
