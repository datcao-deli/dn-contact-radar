"""Đồng bộ toàn bộ SĐT + trạng thái Đã xuất từ dn_phones.db cục bộ lên TiDB Cloud / MySQL."""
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
            "SELECT phone, prefix, carrier, phone_type AS type, district, location, source, source_url, author, status, published_at, COALESCE(exported_at, '') AS exported_at, created_at FROM phones WHERE phone_type = 'Di động' AND length(phone) = 10"
        ).fetchall()
    ]
    conn.close()

    print(f"📦 Đọc {len(rows)} SĐT từ SQLite cục bộ ({config.DB_PATH})...")
    database.init_db()
    res = database.upsert_phones_batch(rows)
    exported_phones = [r["phone"] for r in rows if r.get("exported_at")]
    if exported_phones:
        database.mark_phones_exported(exported_phones)
    print(f"✅ Đã đẩy lên TiDB Cloud ({config.MYSQL_HOST}/{config.MYSQL_DB}): thêm mới {res['added']}, đã có {res['duplicates']}, giữ nguyên {len(exported_phones)} số Đã xuất.")


if __name__ == "__main__":
    main()
