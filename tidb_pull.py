# Python 3.9+ | tidb_pull.py | macOS | TiDB -> SQLite
import argparse
import fcntl
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import certifi
import pymysql
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / "macbook"
DB = LOCAL / "dn_phones.db"
VN = timezone(timedelta(hours=7))
POST = "nguon source_ref author noi_dung_tho post_url thoi_gian_tao phones_extracted created_at".split()
PHONE = "phone prefix carrier phone_type district location source source_url author post_id status published_at exported_at created_at updated_at".split()


def discover_tidb_env_files():
    files = sorted(
        p for p in ROOT.glob(".env.tidb*")
        if p.is_file() and not p.name.endswith(".example")
    )
    return files


def fetch(env_path, since):
    env = dotenv_values(env_path, interpolate=False)
    host = (env.get("MYSQL_HOST") or "").strip()
    db_name = (env.get("MYSQL_DB") or "dn_phones_db").strip()
    if db_name != "dn_phones_db" or not host.endswith(".tidbcloud.com"):
        raise ValueError(f"Unexpected database in {env_path.name}")
    with pymysql.connect(host=host, port=int(env.get("MYSQL_PORT") or 4000),
                         user=env["MYSQL_USER"], password=env["MYSQL_PASSWORD"],
                         database=db_name, charset="utf8mb4", ssl_ca=certifi.where(),
                         ssl_verify_cert=True, ssl_verify_identity=True, connect_timeout=10,
                         read_timeout=60, write_timeout=15, cursorclass=pymysql.cursors.DictCursor) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT UNIX_TIMESTAMP() AS ts")
            cutoff = datetime.fromtimestamp(int(cur.fetchone()["ts"]), VN) - timedelta(minutes=2)
            cur.execute("SELECT id," + ",".join(POST) + " FROM raw_posts WHERE created_at >= %s ORDER BY id", (since,))
            posts = cur.fetchall()
            cur.execute("SELECT " + ",".join(PHONE) + " FROM phones WHERE updated_at >= %s", (since,))
            return host, posts, cur.fetchall(), cutoff.isoformat()


def backup(path):
    directory = path.parent / "backups"
    directory.mkdir(mode=0o700, exist_ok=True)
    dest = directory / f"before-tidb-{time.time_ns()}.db"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(dest)) as out:
        src.backup(out)
        if out.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Invalid backup")
    return dest


def insert_row(db, table, fields, row, suffix=""):
    sql = f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)}) "
    return db.execute(sql + suffix, [row[k] for k in fields]).lastrowid


def sync_one(env_path, path=DB):
    env = dotenv_values(env_path, interpolate=False)
    host = (env.get("MYSQL_HOST") or "").strip()
    cursor_key = "tidb_since" if env_path.name == ".env.tidb" else f"tidb_since:{host}"
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=20)) as db:
        state = db.execute("SELECT meta_value FROM crawler_meta WHERE meta_key=?", (cursor_key,)).fetchone()
        host, posts, phones, cutoff = fetch(env_path, state[0] if state else "")
        with db:
            db.execute("BEGIN IMMEDIATE")
            snapshot = backup(path) if posts or phones else None
            db.execute("CREATE TABLE IF NOT EXISTS tidb_posts(remote_id INTEGER PRIMARY KEY, local_id INTEGER REFERENCES raw_posts(id) ON DELETE CASCADE)")
            for post in posts:
                match = db.execute("SELECT id FROM raw_posts WHERE post_url=? AND (?<>'' OR noi_dung_tho=?) LIMIT 1",
                                   (post["post_url"], post["post_url"], post["noi_dung_tho"])).fetchone()
                local_id = match[0] if match else insert_row(db, "raw_posts", POST, post)
                db.execute("INSERT OR REPLACE INTO tidb_posts VALUES (?,?)", (post["id"], local_id))
            before = db.total_changes
            for phone in phones:
                ref = db.execute("SELECT id FROM raw_posts JOIN tidb_posts ON local_id=id WHERE remote_id=?",
                                 (phone["post_id"],)).fetchone()
                row = dict(phone, post_id=ref[0] if ref else None)
                insert_row(db, "phones", PHONE, row, """
                    ON CONFLICT(phone) DO UPDATE SET
                      exported_at=COALESCE(NULLIF(phones.exported_at,''),excluded.exported_at,''),
                      updated_at=MAX(phones.updated_at,excluded.updated_at),
                      district=CASE WHEN excluded.updated_at>phones.updated_at THEN excluded.district ELSE phones.district END,
                      location=CASE WHEN excluded.updated_at>phones.updated_at THEN excluded.location ELSE phones.location END,
                      source_url=CASE WHEN excluded.updated_at>phones.updated_at AND excluded.source_url<>''
                                      THEN excluded.source_url ELSE phones.source_url END,
                      author=CASE WHEN excluded.updated_at>phones.updated_at AND excluded.author<>''
                                  THEN excluded.author ELSE phones.author END,
                      published_at=MAX(COALESCE(phones.published_at,''),COALESCE(excluded.published_at,''))
                    WHERE excluded.updated_at>phones.updated_at OR
                      (COALESCE(phones.exported_at,'')='' AND excluded.exported_at<>'')
                """)
            changes = db.total_changes - before
            db.execute("INSERT OR REPLACE INTO crawler_meta VALUES (?,?,?)",
                       (cursor_key, cutoff, datetime.now(VN).isoformat()))
        if snapshot:
            for old in sorted(snapshot.parent.glob("before-tidb-*.db"))[:-7]:
                old.unlink()
        print(f"{cutoff} TiDB[{env_path.name}]: {len(posts)} bài đọc, {len(phones)} liên hệ đọc, {changes} liên hệ thay đổi", flush=True)


def sync(path=DB):
    env_files = discover_tidb_env_files()
    if not env_files:
        return 0
    any_ok = False
    for env_path in env_files:
        try:
            sync_one(env_path, path=path)
            any_ok = True
        except Exception as exc:
            code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else "-"
            reason = "hết hạn mức" if "quota" in str(exc).lower() else type(exc).__name__
            print(datetime.now(VN).isoformat(), f"TiDB[{env_path.name}]:", reason, code, flush=True)
    return 0 if any_ok else 1


def main():
    parser = argparse.ArgumentParser(description="Đồng bộ một hoặc nhiều cụm TiDB (.env.tidb*) về SQLite trên MacBook")
    parser.add_argument("--watch", type=int, help="PID máy chủ cần theo dõi")
    args = parser.parse_args()
    os.umask(0o077)
    with (LOCAL / "logs" / f"tidb-{args.watch}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        while True:
            try:
                with (LOCAL / "logs" / "tidb-merge.lock").open("a") as merge_lock:
                    fcntl.flock(merge_lock, fcntl.LOCK_EX)
                    result = sync()
            except Exception as exc:
                code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else "-"
                reason = "hết hạn mức" if "quota" in str(exc).lower() else type(exc).__name__
                print(datetime.now(VN).isoformat(), "TiDB:", reason, code, flush=True)
                result = 1
            if not args.watch:
                return result
            for _ in range(180):
                time.sleep(10)
                try:
                    os.kill(args.watch, 0)
                except ProcessLookupError:
                    return 0


if __name__ == "__main__":
    raise SystemExit(main())
