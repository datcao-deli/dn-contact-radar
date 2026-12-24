import queue
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from threading import Lock
from typing import Dict, List, Optional

try:
    import pymysql
    import pymysql.cursors
except ImportError:
    pymysql = None

import config

VN_TZ = timezone(timedelta(hours=7))


def now_vn_iso() -> str:
    return datetime.now(VN_TZ).isoformat(timespec="seconds")


def _use_mysql() -> bool:
    return config.DB_TYPE == "mysql" and bool(config.MYSQL_HOST) and pymysql is not None


class MySQLWrapper:
    def __init__(self, conn):
        self.conn = conn
        self.cur = conn.cursor(pymysql.cursors.DictCursor)
        self.lastrowid = None
        self.rowcount = 0

    def execute(self, query: str, params=None):
        if query.strip().upper().startswith("PRAGMA"):
            return self
        converted = query.replace("?", "%s")
        if params is not None:
            if not isinstance(params, (list, tuple)):
                params = (params,)
            self.cur.execute(converted, params)
        else:
            self.cur.execute(converted)
        self.lastrowid = self.cur.lastrowid
        self.rowcount = self.cur.rowcount
        return self

    def fetchone(self):
        return self.cur.fetchone()

    def fetchall(self):
        return self.cur.fetchall()

    def close(self):
        self.cur.close()


class _MySQLPool:
    def __init__(self, maxsize: int = 12):
        self.maxsize = maxsize
        self._pool: queue.Queue = queue.Queue(maxsize=maxsize)
        self._lock = Lock()
        self._count = 0

    def _connect(self, database: Optional[str] = None):
        ssl_kwargs = {}
        if config.MYSQL_HOST not in ("127.0.0.1", "localhost"):
            ssl_kwargs["ssl"] = {"check_hostname": False}
        return pymysql.connect(
            host=config.MYSQL_HOST,
            port=config.MYSQL_PORT,
            user=config.MYSQL_USER,
            password=config.MYSQL_PASSWORD,
            database=database,
            charset="utf8mb4",
            connect_timeout=10,
            read_timeout=20,
            write_timeout=20,
            autocommit=False,
            **ssl_kwargs,
        )

    def acquire(self):
        try:
            conn = self._pool.get_nowait()
            conn.ping(reconnect=True)
            return conn
        except queue.Empty:
            return self._connect(config.MYSQL_DB)
        except Exception:
            return self._connect(config.MYSQL_DB)

    def release(self, conn):
        try:
            self._pool.put_nowait(conn)
        except queue.Full:
            try:
                conn.close()
            except Exception:
                pass


_mysql_pool = _MySQLPool()


@contextmanager
def get_db():
    if _use_mysql():
        conn = _mysql_pool.acquire()
        wrapper = MySQLWrapper(conn)
        try:
            yield wrapper
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            wrapper.close()
            _mysql_pool.release(conn)
    else:
        with config.db_lock:
            conn = sqlite3.connect(config.DB_PATH, timeout=15)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()


def normalize_sort_ts(raw_ts: str) -> str:
    s = (raw_ts or "").strip()
    if not s:
        return ""
    s = s.replace("T", " ")
    if len(s) >= 19 and s[4] == "-" and s[7] == "-" and s[10] == " ":
        return s[:19]
    return ""


def init_db() -> None:
    if _use_mysql():
        try:
            boot_conn = _mysql_pool._connect(None)
            with boot_conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE IF NOT EXISTS `{config.MYSQL_DB}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            boot_conn.commit()
            boot_conn.close()
        except Exception:
            pass
        with get_db() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS raw_posts (
                    id BIGINT PRIMARY KEY AUTO_INCREMENT,
                    nguon VARCHAR(64) NOT NULL,
                    source_ref VARCHAR(255) DEFAULT '',
                    author VARCHAR(255) DEFAULT '',
                    noi_dung_tho MEDIUMTEXT NOT NULL,
                    post_url VARCHAR(512) DEFAULT '',
                    thoi_gian_tao VARCHAR(64) DEFAULT '',
                    phones_extracted INT DEFAULT 0,
                    created_at VARCHAR(64) NOT NULL,
                    INDEX idx_raw_post_url (post_url(255))
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS phones (
                    id BIGINT PRIMARY KEY AUTO_INCREMENT,
                    phone VARCHAR(20) NOT NULL UNIQUE,
                    prefix VARCHAR(10) NOT NULL,
                    carrier VARCHAR(64) NOT NULL,
                    phone_type VARCHAR(32) NOT NULL,
                    district VARCHAR(128) NOT NULL,
                    location VARCHAR(255) NOT NULL,
                    source VARCHAR(128) NOT NULL,
                    source_url VARCHAR(512) DEFAULT '',
                    author VARCHAR(255) DEFAULT '',
                    post_id BIGINT NULL,
                    status VARCHAR(64) NOT NULL DEFAULT 'Cá nhân',
                    published_at VARCHAR(64) DEFAULT '',
                    exported_at VARCHAR(64) DEFAULT '',
                    created_at VARCHAR(64) NOT NULL,
                    updated_at VARCHAR(64) NOT NULL,
                    INDEX idx_phones_carrier (carrier),
                    INDEX idx_phones_district (district),
                    INDEX idx_phones_source (source),
                    INDEX idx_phones_source_url (source_url(255)),
                    INDEX idx_phones_published (published_at),
                    INDEX idx_phones_exported (exported_at)
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS crawler_meta (
                    meta_key VARCHAR(255) PRIMARY KEY,
                    meta_value TEXT NOT NULL,
                    updated_at VARCHAR(64) NOT NULL
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
                """
            )
        return

    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS raw_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nguon TEXT NOT NULL,
                source_ref TEXT DEFAULT '',
                author TEXT DEFAULT '',
                noi_dung_tho TEXT NOT NULL,
                post_url TEXT DEFAULT '',
                thoi_gian_tao TEXT DEFAULT '',
                phones_extracted INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS phones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone TEXT NOT NULL UNIQUE,
                prefix TEXT NOT NULL,
                carrier TEXT NOT NULL,
                phone_type TEXT NOT NULL,
                district TEXT NOT NULL,
                location TEXT NOT NULL,
                source TEXT NOT NULL,
                source_url TEXT DEFAULT '',
                author TEXT DEFAULT '',
                post_id INTEGER,
                status TEXT NOT NULL DEFAULT 'Công khai',
                published_at TEXT DEFAULT '',
                exported_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS crawler_meta (
                meta_key TEXT PRIMARY KEY,
                meta_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        cols = {r[1] for r in db.execute("PRAGMA table_info(phones)").fetchall()}
        if "published_at" not in cols:
            db.execute("ALTER TABLE phones ADD COLUMN published_at TEXT DEFAULT ''")
        if "exported_at" not in cols:
            db.execute("ALTER TABLE phones ADD COLUMN exported_at TEXT DEFAULT ''")
        db.execute("CREATE INDEX IF NOT EXISTS idx_raw_post_url ON raw_posts(post_url)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_phones_carrier ON phones(carrier)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_phones_district ON phones(district)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_phones_source ON phones(source)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_phones_source_url ON phones(source_url)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_phones_published ON phones(published_at DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_phones_exported ON phones(exported_at)")


def _clip(val: Optional[str], max_len: int) -> str:
    s = (val or "").strip()
    return s[:max_len] if len(s) > max_len else s


def is_duplicate_raw_post(noi_dung_tho: str, post_url: str = "") -> bool:
    clean = (noi_dung_tho or "").strip()
    if not clean:
        return True
    url_clipped = _clip(post_url, 512)
    with get_db() as db:
        if url_clipped:
            r = db.execute("SELECT id FROM raw_posts WHERE post_url = ? LIMIT 1", (url_clipped,)).fetchone()
            if r:
                return True
        if clean == "_url_check_":
            return False
        r2 = db.execute("SELECT id FROM raw_posts WHERE noi_dung_tho = ? LIMIT 1", (clean,)).fetchone()
        return r2 is not None


def get_known_urls(urls: List[str]) -> set:
    """Kiểm tra hàng loạt URL đã tồn tại trong raw_posts hoặc phones.source_url."""
    clean_urls = list(dict.fromkeys(_clip(u, 512) for u in (urls or []) if u and u.strip()))
    if not clean_urls:
        return set()
    known = set()
    try:
        with get_db() as db:
            for i in range(0, len(clean_urls), 200):
                chunk = clean_urls[i : i + 200]
                placeholders = ",".join("?" for _ in chunk)
                for row in db.execute(
                    f"SELECT post_url FROM raw_posts WHERE post_url IN ({placeholders})",
                    chunk,
                ).fetchall():
                    if row["post_url"]:
                        known.add(row["post_url"])
                for row in db.execute(
                    f"SELECT source_url FROM phones WHERE source_url IN ({placeholders})",
                    chunk,
                ).fetchall():
                    if row["source_url"]:
                        known.add(row["source_url"])
    except Exception:
        pass
    return known


def insert_raw_post(
    nguon: str,
    noi_dung_tho: str,
    source_ref: str = "",
    author: str = "",
    post_url: str = "",
    thoi_gian_tao: str = "",
    phones_extracted: int = 0,
) -> int:
    ts = now_vn_iso()
    with get_db() as db:
        cur = db.execute(
            """
            INSERT INTO raw_posts (nguon, source_ref, author, noi_dung_tho, post_url, thoi_gian_tao, phones_extracted, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _clip(nguon, 64),
                _clip(source_ref, 255),
                _clip(author, 255),
                noi_dung_tho.strip(),
                _clip(post_url, 512),
                _clip(thoi_gian_tao or ts, 64),
                phones_extracted,
                ts,
            ),
        )
        return int(cur.lastrowid)


def upsert_phones_batch(records: List[Dict], post_id: Optional[int] = None, published_at: str = "") -> Dict[str, int]:
    ts = now_vn_iso()
    fallback_pub = normalize_sort_ts(published_at) or normalize_sort_ts(ts)
    added = 0
    duplicates = 0
    with get_db() as db:
        for rec in records:
            if rec.get("type") == "Cố định 0236" or len(rec.get("phone", "")) != 10:
                continue
            phone = rec["phone"]
            rec_pub = normalize_sort_ts(rec.get("published_at", "")) or fallback_pub
            rec_url = _clip(rec.get("source_url", ""), 512)
            existing = db.execute(
                "SELECT id, district, location, author, published_at FROM phones WHERE phone = ?",
                (phone,),
            ).fetchone()
            if existing:
                duplicates += 1
                from utils import clean_author_candidate, is_invalid_author_name
                new_dist = _clip(rec.get("district") or existing["district"], 128)
                new_loc = _clip(rec.get("location") or existing["location"], 255)
                ex_auth = existing["author"] or ""
                rec_auth = clean_author_candidate(rec.get("author") or "")
                ex_auth_weak = (not ex_auth) or is_invalid_author_name(ex_auth) or ex_auth == "Cá nhân (Đà Nẵng)"
                rec_auth_good = bool(rec_auth) and rec_auth != "Cá nhân (Đà Nẵng)"
                if rec_auth_good:
                    new_auth = _clip(rec_auth, 255)
                elif not ex_auth_weak:
                    new_auth = _clip(ex_auth, 255)
                else:
                    new_auth = "Cá nhân (Đà Nẵng)"
                ex_pub = existing["published_at"] or ""
                is_newer = bool(rec_pub and (not ex_pub or rec_pub > ex_pub))
                should_update = (
                    is_newer
                    or (existing["district"] == "Đà Nẵng (Chung)" and new_dist != "Đà Nẵng (Chung)")
                    or (ex_auth_weak and new_auth != ex_auth)
                    or (len(new_loc) > len(existing["location"]) and existing["location"] in ("Đà Nẵng", "Đà Nẵng (Chung)"))
                )
                if should_update:
                    db.execute(
                        """
                        UPDATE phones
                        SET district = ?, location = ?, author = ?,
                            published_at = CASE WHEN ? > COALESCE(published_at, '') THEN ? ELSE published_at END,
                            source_url = CASE WHEN ? != '' THEN ? ELSE source_url END,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            new_dist, new_loc, new_auth,
                            rec_pub, rec_pub,
                            rec_url, rec_url,
                            ts, existing["id"],
                        ),
                    )
                continue
            from utils import clean_author_candidate
            safe_author = clean_author_candidate(rec.get("author") or "") or "Cá nhân (Đà Nẵng)"
            db.execute(
                """
                INSERT INTO phones (phone, prefix, carrier, phone_type, district, location, source, source_url, author, post_id, status, published_at, exported_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    phone,
                    _clip(rec["prefix"], 10),
                    _clip(rec["carrier"], 64),
                    _clip(rec["type"], 32),
                    _clip(rec["district"], 128),
                    _clip(rec["location"], 255),
                    _clip(rec.get("source", "Manual"), 128),
                    rec_url,
                    _clip(safe_author, 255),
                    post_id,
                    _clip(rec.get("status", "Cá nhân"), 64),
                    rec_pub,
                    _clip(rec.get("exported_at", ""), 64),
                    _clip(rec.get("created_at") or ts, 64),
                    ts,
                ),
            )
            added += 1
    return {"added": added, "duplicates": duplicates}


def list_all_phones() -> List[Dict]:
    with get_db() as db:
        rows = db.execute(
            """
            SELECT id, phone, prefix, carrier, phone_type AS type, district, location, source, source_url, author, status, published_at, COALESCE(exported_at, '') AS exported_at, created_at
            FROM phones
            WHERE phone_type = 'Di động' AND length(phone) = 10
            ORDER BY replace(substr(created_at, 1, 19), 'T', ' ') DESC, id DESC
            """
        ).fetchall()
        items = [dict(r) for r in rows]
        unexported_rem = sum(1 for item in items if not item.get("exported_at"))
        exported_rem = len(items) - unexported_rem
        for item in items:
            if item.get("exported_at"):
                item["seq_id"] = exported_rem
                exported_rem -= 1
            else:
                item["seq_id"] = unexported_rem
                unexported_rem -= 1
        return items


def mark_phones_exported(phones: List[str]) -> Dict:
    clean_phones = list(dict.fromkeys(p.strip() for p in (phones or []) if p and p.strip()))
    ts = now_vn_iso()
    if not clean_phones:
        return {"marked": 0, "exported_at": ts}
    updated = 0
    with get_db() as db:
        for i in range(0, len(clean_phones), 500):
            chunk = clean_phones[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            cur = db.execute(
                f"UPDATE phones SET exported_at = ?, updated_at = ? WHERE phone IN ({placeholders})",
                [ts, ts, *chunk],
            )
            updated += int(cur.rowcount)
    return {"marked": updated, "exported_at": ts}


def unmark_phones_exported(phones: Optional[List[str]] = None) -> int:
    ts = now_vn_iso()
    with get_db() as db:
        if not phones:
            cur = db.execute("UPDATE phones SET exported_at = '', updated_at = ? WHERE COALESCE(exported_at, '') != ''", (ts,))
            return int(cur.rowcount)
        clean_phones = list(dict.fromkeys(p.strip() for p in phones if p and p.strip()))
        updated = 0
        for i in range(0, len(clean_phones), 500):
            chunk = clean_phones[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            cur = db.execute(
                f"UPDATE phones SET exported_at = '', updated_at = ? WHERE phone IN ({placeholders})",
                [ts, *chunk],
            )
            updated += int(cur.rowcount)
        return updated


def phone_counts() -> Dict:
    with get_db() as db:
        row = db.execute("""
            SELECT COUNT(*) AS total_unique, COUNT(NULLIF(exported_at, '')) AS exported
            FROM phones WHERE phone_type = 'Di động' AND length(phone) = 10
        """).fetchone()
        return dict(row)


def get_db_stats() -> Dict:
    with get_db() as db:
        total_phones = int(db.execute("SELECT COUNT(*) AS cnt FROM phones WHERE phone_type = 'Di động' AND length(phone) = 10").fetchone()["cnt"])
        exported_phones = int(db.execute("SELECT COUNT(*) AS cnt FROM phones WHERE phone_type = 'Di động' AND length(phone) = 10 AND COALESCE(exported_at, '') != ''").fetchone()["cnt"])
        total_posts = int(db.execute("SELECT COUNT(*) AS cnt FROM raw_posts").fetchone()["cnt"])
        by_source_rows = db.execute(
            "SELECT source, COUNT(*) as cnt FROM phones WHERE phone_type = 'Di động' AND length(phone) = 10 GROUP BY source ORDER BY cnt DESC"
        ).fetchall()
        return {
            "db_engine": "mysql" if _use_mysql() else "sqlite",
            "total_unique": total_phones,
            "mobile": total_phones,
            "exported": exported_phones,
            "unexported": max(0, total_phones - exported_phones),
            "landline": 0,
            "total_posts": total_posts,
            "by_source": {r["source"]: int(r["cnt"]) for r in by_source_rows},
        }


def clear_all_db() -> None:
    with get_db() as db:
        db.execute("DELETE FROM phones")
        db.execute("DELETE FROM raw_posts")


def delete_single_phone(phone: str) -> int:
    with get_db() as db:
        cur = db.execute("DELETE FROM phones WHERE phone = ?", (phone,))
        return int(cur.rowcount)


def cleanup_unexported_directory_noise() -> int:
    """Xóa các số chưa xuất đến từ danh bạ doanh nghiệp/nhà xe đã gỡ bỏ."""
    try:
        with get_db() as db:
            cur = db.execute(
                """
                DELETE FROM phones
                WHERE COALESCE(exported_at, '') = ''
                  AND (
                    source_url LIKE '%top10danang.com%'
                    OR source_url LIKE '%toplistdanang.com%'
                    OR source_url LIKE '%topdanangaz.com%'
                    OR source_url LIKE '%vieclamdanang.vn%'
                  )
                """
            )
            return int(cur.rowcount)
    except Exception:
        return 0


def cleanup_invalid_phone_authors() -> int:
    """Làm sạch các dòng có cột TÊN bị lưu nhầm thành SĐT, email (@vietid/@gmail) hoặc nhãn khách vãng lai."""
    try:
        from utils import extract_contact_name, is_invalid_author_name
        ts = now_vn_iso()
        with get_db() as db:
            rows = db.execute("SELECT id, author, post_id FROM phones").fetchall()
            bad_rows = [r for r in rows if is_invalid_author_name(r["author"] or "")]
            if not bad_rows:
                return 0
            post_ids = list(dict.fromkeys(r["post_id"] for r in bad_rows if r["post_id"]))
            post_texts: Dict[int, str] = {}
            for i in range(0, len(post_ids), 200):
                chunk = post_ids[i : i + 200]
                placeholders = ",".join("?" for _ in chunk)
                for pr in db.execute(
                    f"SELECT id, noi_dung_tho FROM raw_posts WHERE id IN ({placeholders})",
                    chunk,
                ).fetchall():
                    post_texts[int(pr["id"])] = pr["noi_dung_tho"] or ""

            updated = 0
            for r in bad_rows:
                raw_txt = post_texts.get(int(r["post_id"]), "") if r["post_id"] else ""
                fixed = _clip(extract_contact_name(raw_txt, raw_txt, r["author"] or ""), 255) or "Cá nhân (Đà Nẵng)"
                if fixed != (r["author"] or ""):
                    db.execute(
                        "UPDATE phones SET author = ?, updated_at = ? WHERE id = ?",
                        (fixed, ts, r["id"]),
                    )
                    updated += 1
            return updated
    except Exception:
        return 0


def cleanup_out_of_province_phones() -> int:
    """Xóa các SĐT CHƯA XUẤT bị dính ngoài tỉnh, doanh nghiệp/đại lý/sàn BĐS hoặc bác sĩ/nha khoa/thẩm mỹ (tuyệt đối không đụng Đã xuất)."""
    try:
        from utils import has_danang_signal, has_other_city_signal, is_company_contact, is_dental_contact
        with get_db() as db:
            rows = db.execute(
                "SELECT p.id, p.author, p.location, p.source_url, p.post_id, r.noi_dung_tho "
                "FROM phones p LEFT JOIN raw_posts r ON p.post_id = r.id "
                "WHERE (p.status IS NULL OR p.status != 'Đã xuất') "
                "AND (p.exported_at IS NULL OR p.exported_at = '')"
            ).fetchall()
            bad_ids = []
            for r in rows:
                auth = r["author"] or ""
                loc = r["location"] or ""
                url = r["source_url"] or ""
                raw_txt = r["noi_dung_tho"] or ""
                url_low = url.lower()
                raw_clean = re.sub(r"^\s*Đà Nẵng\s*\n+", "", raw_txt, flags=re.IGNORECASE)
                raw_clean = re.sub(
                    r"\nĐịa chỉ:\s*(?:Quận\s+[^,\n]+,\s*|Huyện\s+[^,\n]+,\s*)?Đà Nẵng\b.*$",
                    "",
                    raw_clean,
                    flags=re.IGNORECASE | re.DOTALL,
                )
                is_national_portal = any(
                    d in url_low for d in ("homedy.com", "nhadat247.com.vn", "nhadat.cafeland.vn", "batdongsan.vn")
                )
                missing_real_dn = (
                    is_national_portal
                    and bool(raw_clean.strip())
                    and not has_danang_signal(f"{url}\n{raw_clean}")
                )
                if (
                    "bonbanh.com" in url_low
                    or "raovat321.com" in url_low
                    or "nha-xuong" in url_low
                    or "kho-xuong" in url_low
                    or "van-phong" in url_low
                    or "bat-dong-san-khac" in url_low
                    or "nha-kho" in url_low
                    or has_other_city_signal(auth)
                    or has_other_city_signal(loc)
                    or has_other_city_signal(url)
                    or has_other_city_signal(raw_clean)
                    or missing_real_dn
                    or is_dental_contact(raw_clean, loc, auth, url)
                    or is_company_contact(raw_clean, loc, auth, url)
                ):
                    bad_ids.append(r["id"])
            if not bad_ids:
                return 0
            deleted = 0
            for i in range(0, len(bad_ids), 200):
                chunk = bad_ids[i : i + 200]
                placeholders = ",".join("?" for _ in chunk)
                cur = db.execute(f"DELETE FROM phones WHERE id IN ({placeholders})", chunk)
                deleted += cur.rowcount or 0
            return deleted
    except Exception as e:
        print(f"⚠️ cleanup_out_of_province_phones lỗi: {e}", flush=True)
        return 0


def cloud_scan_deadline(now: datetime, minutes: int) -> float:
    # Shared across restarts. Repeated starts cannot extend today's window.
    key = f"scan_window:{now.date().isoformat()}"
    insert = "INSERT IGNORE" if _use_mysql() else "INSERT OR IGNORE"
    with get_db() as db:
        db.execute(
            f"{insert} INTO crawler_meta (meta_key, meta_value, updated_at) VALUES (?, ?, ?)",
            (key, str(now.timestamp()), now.isoformat()),
        )
        row = db.execute("SELECT meta_value FROM crawler_meta WHERE meta_key = ?", (key,)).fetchone()
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return min(float(row["meta_value"]) + minutes * 60, midnight.timestamp())


def get_web_cursors() -> Dict[str, int]:
    """Đọc vị trí trang (page cursor) của Bot Web lưu bền vững trong DB (TiDB/SQLite)."""
    cursors: Dict[str, int] = {}
    prefix = "web_cursor:"
    try:
        with get_db() as db:
            rows = db.execute(
                "SELECT meta_key, meta_value FROM crawler_meta WHERE meta_key LIKE ?",
                (f"{prefix}%",),
            ).fetchall()
            for r in rows:
                k = (r["meta_key"] or "")[len(prefix):]
                try:
                    val = max(1, int(str(r["meta_value"]).strip()))
                except Exception:
                    continue
                if k:
                    cursors[k] = val
    except Exception:
        pass
    return cursors


def set_web_cursor(root: str, page: int) -> None:
    """Lưu vị trí trang (page cursor) của một nguồn Web vào DB để không mất khi Render restart."""
    clean_root = _clip(root, 230)
    if not clean_root:
        return
    key = f"web_cursor:{clean_root}"
    val = str(max(1, int(page)))
    ts = now_vn_iso()
    try:
        with get_db() as db:
            if _use_mysql():
                db.execute(
                    """
                    INSERT INTO crawler_meta (meta_key, meta_value, updated_at)
                    VALUES (?, ?, ?)
                    ON DUPLICATE KEY UPDATE meta_value = VALUES(meta_value), updated_at = VALUES(updated_at)
                    """,
                    (key, val, ts),
                )
            else:
                db.execute(
                    """
                    INSERT INTO crawler_meta (meta_key, meta_value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(meta_key) DO UPDATE SET meta_value = excluded.meta_value, updated_at = excluded.updated_at
                    """,
                    (key, val, ts),
                )
    except Exception:
        pass
