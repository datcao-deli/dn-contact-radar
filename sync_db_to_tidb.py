"""Đồng bộ nhanh toàn bộ SĐT + trạng thái Đã xuất từ dn_phones.db cục bộ lên TiDB Cloud / MySQL theo lô (batch)."""
import sqlite3
import sys

import config
import database


def main() -> None:
    if not database._use_mysql():
        print("❌ Chưa cấu hình MYSQL_HOST trong .env (hoặc chưa cài PyMySQL).")
        sys.exit(1)

    conn = sqlite3.connect(config.DB_PATH)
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

    print(f"📦 Đọc {len(rows)} SĐT từ SQLite cục bộ ({config.DB_PATH})...")
    database.init_db()

    batch_size = 200
    inserted = 0
    with database.get_db() as db:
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
            db.cur.execute(sql, params)
            inserted += len(chunk)

    stats = database.get_db_stats()
    print(f"✅ Đồng bộ xong {inserted} dòng lên TiDB Cloud ({config.MYSQL_HOST}/{config.MYSQL_DB})!")
    print(f"📊 TiDB hiện có: {stats['total_unique']} SĐT (Chưa xuất: {stats['unexported']} | Đã xuất: {stats['exported']})")


if __name__ == "__main__":
    main()
