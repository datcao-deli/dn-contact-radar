"""Đồng bộ nhanh toàn bộ SĐT + trạng thái Đã xuất từ SQLite cục bộ lên 1 hoặc nhiều cụm TiDB Cloud theo lô (batch)."""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

from dotenv import dotenv_values
import pymysql

import config
import database


def _load_target_from_env_file(env_file: str) -> dict:
    env = dotenv_values(env_file, interpolate=False)
    host = (env.get("MYSQL_HOST") or "").strip()
    user = (env.get("MYSQL_USER") or "").strip()
    if not host or not user:
        raise ValueError(f"Thiếu MYSQL_HOST hoặc MYSQL_USER trong {env_file}")
    return {
        "name": Path(env_file).name,
        "host": host,
        "port": int(env.get("MYSQL_PORT") or 4000),
        "user": user,
        "password": env.get("MYSQL_PASSWORD") or "",
        "database": (env.get("MYSQL_DB") or "dn_phones_db").strip(),
    }


def sync_rows_to_target(rows: list, target: dict) -> None:
    ssl_kwargs = {"ssl": {"check_hostname": False}} if target["host"] not in ("127.0.0.1", "localhost") else {}
    try:
        boot = pymysql.connect(
            host=target["host"],
            port=target["port"],
            user=target["user"],
            password=target["password"],
            charset="utf8mb4",
            connect_timeout=10,
            **ssl_kwargs,
        )
        with boot.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{target['database']}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        boot.commit()
        boot.close()
    except Exception:
        pass

    conn = pymysql.connect(
        host=target["host"],
        port=target["port"],
        user=target["user"],
        password=target["password"],
        database=target["database"],
        charset="utf8mb4",
        connect_timeout=10,
        read_timeout=30,
        write_timeout=30,
        autocommit=False,
        **ssl_kwargs,
    )
    try:
        database._create_mysql_schema_on_conn(conn)
        batch_size = 200
        inserted = 0
        with conn.cursor() as cur:
            for i in range(0, len(rows), batch_size):
                chunk = rows[i : i + batch_size]
                placeholders = ",".join(["(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"] * len(chunk))
                params = []
                for r in chunk:
                    params.extend(
                        [
                            r["phone"],
                            r["prefix"],
                            r["carrier"],
                            r["phone_type"],
                            r["district"],
                            r["location"],
                            r["source"],
                            r["source_url"] or "",
                            r["author"] or "",
                            r["status"] or "Cá nhân",
                            r["published_at"] or "",
                            r["exported_at"] or "",
                            r["created_at"],
                            r["updated_at"] or r["created_at"],
                        ]
                    )
                sql = f"""
                    INSERT INTO phones
                        (phone, prefix, carrier, phone_type, district, location, source, source_url,
                         author, status, published_at, exported_at, created_at, updated_at)
                    VALUES {placeholders}
                    ON DUPLICATE KEY UPDATE
                        published_at = IF(VALUES(published_at) > COALESCE(published_at, ''), VALUES(published_at), published_at),
                        exported_at = IF(COALESCE(exported_at, '') = '' AND VALUES(exported_at) != '', VALUES(exported_at), exported_at),
                        author = IF(author IN ('', 'Cá nhân (Đà Nẵng)') AND VALUES(author) != '', VALUES(author), author)
                """
                cur.execute(sql, params)
                inserted += len(chunk)
            conn.commit()
            cur.execute("SELECT COUNT(*) AS total, SUM(CASE WHEN COALESCE(exported_at,'') != '' THEN 1 ELSE 0 END) AS exp FROM phones WHERE phone_type='Di động' AND length(phone)=10")
            total, exp = cur.fetchone()
            exp = int(exp or 0)
            total = int(total or 0)
        print(f"✅ Đồng bộ xong {inserted} dòng lên TiDB [{target['name']}] ({target['host']}/{target['database']})!")
        print(f"📊 TiDB hiện có: {total} SĐT (Chưa xuất: {total - exp} | Đã xuất: {exp})")
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Đẩy danh sách SĐT + trạng thái Đã xuất từ SQLite lên 1 hoặc nhiều TiDB Cloud")
    parser.add_argument("--db", default="", help="Đường dẫn file SQLite nguồn (mặc định macbook/dn_phones.db nếu có)")
    parser.add_argument("--env", default="", help="File env TiDB cụ thể (vd: .env.tidb.2)")
    parser.add_argument("--all", action="store_true", help="Đồng bộ lên toàn bộ cụm TiDB cấu hình trong .env và .env.tidb*")
    args = parser.parse_args()

    default_mac_db = os.path.join(config.BACKEND_DIR, "macbook", "dn_phones.db")
    db_path = args.db or (default_mac_db if os.path.exists(default_mac_db) else config.DB_PATH)
    if not os.path.exists(db_path):
        print(f"❌ Không tìm thấy file SQLite: {db_path}")
        sys.exit(1)

    targets = []
    if args.env:
        targets.append(_load_target_from_env_file(args.env))
    elif args.all:
        targets.extend(config.get_mysql_targets())
        seen = {(t["host"].lower(), t["user"], t["database"]) for t in targets}
        for p in sorted(Path(config.BACKEND_DIR).glob(".env.tidb*")):
            if p.is_file() and not p.name.endswith(".example"):
                try:
                    t = _load_target_from_env_file(str(p))
                    sig = (t["host"].lower(), t["user"], t["database"])
                    if sig not in seen:
                        seen.add(sig)
                        targets.append(t)
                except Exception:
                    pass
    else:
        targets = config.get_mysql_targets()

    if not targets:
        print("❌ Chưa cấu hình cụm TiDB nào (truyền --env .env.tidb.2 hoặc cấu hình MYSQL_HOST trong .env).")
        sys.exit(1)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT phone, prefix, carrier, phone_type, district, location, source, source_url,
                   author, status, published_at, COALESCE(exported_at, '') AS exported_at,
                   created_at, updated_at
            FROM phones
            WHERE phone_type = 'Di động' AND length(phone) = 10
            """
        ).fetchall()
    ]
    conn.close()
    print(f"📦 Đọc {len(rows)} SĐT từ SQLite cục bộ ({db_path})...")

    for t in targets:
        try:
            sync_rows_to_target(rows, t)
        except Exception as exc:
            print(f"⚠️ Lỗi đồng bộ lên TiDB [{t['name']}] ({t['host']}): {exc}")


if __name__ == "__main__":
    main()
