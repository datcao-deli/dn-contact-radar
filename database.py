import hashlib
import queue
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from threading import Lock
from typing import Dict, List, Optional, Tuple

try:
    import pymysql
    import pymysql.cursors
except ImportError:
    pymysql = None

import config

VN_TZ = timezone(timedelta(hours=7))

# RAM caches (giảm mạnh RU đốt trên TiDB Free, tự xóa ngay khi có ghi/xuất/xóa)
_cache_lock = Lock()
_stats_cache: Optional[Dict] = None
_stats_cache_ts: float = 0.0
_counts_cache: Optional[Dict] = None
_counts_cache_ts: float = 0.0
_phones_cache: Optional[List[Dict]] = None
_phones_cache_ts: float = 0.0
_known_url_cache: set = set()
_known_body_hash_cache: set = set()
_cursor_last_written: Dict[str, Tuple[int, float]] = {}


def _invalidate_read_caches() -> None:
    global _stats_cache, _stats_cache_ts, _counts_cache, _counts_cache_ts, _phones_cache, _phones_cache_ts
    with _cache_lock:
        _stats_cache = None
        _stats_cache_ts = 0.0
        _counts_cache = None
        _counts_cache_ts = 0.0
        _phones_cache = None
        _phones_cache_ts = 0.0


def _cache_url(url: str) -> None:
    if not url:
        return
    with _cache_lock:
        if len(_known_url_cache) >= 25000:
            _known_url_cache.clear()
        _known_url_cache.add(url)


def now_vn_iso() -> str:
    return datetime.now(VN_TZ).isoformat(timespec="seconds")


def _use_mysql() -> bool:
    return config.DB_TYPE == "mysql" and bool(config.get_mysql_targets()) and pymysql is not None


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc or "").lower()
    code = exc.args[0] if getattr(exc, "args", None) and isinstance(exc.args[0], int) else None
    if code in (1226, 8252):
        return True
    return any(
        k in msg
        for k in ("quota", "request unit", "resource control", "limit exceeded", "exceeded the", "insufficient")
    )


def _is_failover_error(exc: Exception) -> bool:
    if isinstance(exc, (OSError, TimeoutError)):
        return True
    if _is_quota_error(exc):
        return True
    code = exc.args[0] if getattr(exc, "args", None) and isinstance(exc.args[0], int) else None
    if code in (1040, 1203, 1226, 2002, 2003, 2006, 2013, 8252):
        return True
    msg = str(exc or "").lower()
    return any(k in msg for k in ("gone away", "lost connection", "timed out", "can't connect", "overloaded"))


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


def _create_mysql_schema_on_conn(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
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
        cur.execute(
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
                INDEX idx_phones_exported (exported_at),
                INDEX idx_phones_updated (updated_at)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS crawler_meta (
                meta_key VARCHAR(255) PRIMARY KEY,
                meta_value TEXT NOT NULL,
                updated_at VARCHAR(64) NOT NULL
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
            """
        )
    conn.commit()


class _MySQLPool:
    def __init__(self, maxsize: int = 10):
        self.maxsize = maxsize
        self._lock = Lock()
        self._pools: Dict[int, queue.Queue] = {}
        self._cooldown_until: Dict[int, float] = {}
        self._initialized: set = set()
        self._active_idx: int = 0

    def targets(self) -> List[Dict]:
        return config.get_mysql_targets()

    def _connect_target(self, target: Dict, database: Optional[str] = None):
        ssl_kwargs = {}
        if target["host"] not in ("127.0.0.1", "localhost"):
            ssl_kwargs["ssl"] = {"check_hostname": False}
        return pymysql.connect(
            host=target["host"],
            port=int(target["port"]),
            user=target["user"],
            password=target["password"],
            database=database,
            charset="utf8mb4",
            connect_timeout=10,
            read_timeout=20,
            write_timeout=20,
            autocommit=False,
            **ssl_kwargs,
        )

    def ensure_target_schema(self, idx: int, target: Dict) -> None:
        with self._lock:
            if idx in self._initialized:
                return
        try:
            boot_conn = self._connect_target(target, None)
            try:
                with boot_conn.cursor() as cur:
                    cur.execute(
                        f"CREATE DATABASE IF NOT EXISTS `{target['database']}` "
                        "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                    )
                boot_conn.commit()
            finally:
                boot_conn.close()
        except Exception:
            pass
        conn = self._connect_target(target, target["database"])
        try:
            _create_mysql_schema_on_conn(conn)
        finally:
            conn.close()
        with self._lock:
            self._initialized.add(idx)

    def _drain_pool(self, idx: int) -> None:
        q = self._pools.get(idx)
        if not q:
            return
        while True:
            try:
                c = q.get_nowait()
                try:
                    c.close()
                except Exception:
                    pass
            except queue.Empty:
                break

    def mark_failed(self, idx: int, exc: Exception) -> None:
        targets = self.targets()
        if not targets:
            return
        cooldown = 900.0 if _is_quota_error(exc) else 120.0
        now = time.time()
        with self._lock:
            self._cooldown_until[idx] = now + cooldown
            self._drain_pool(idx)
            old_host = targets[idx]["host"] if idx < len(targets) else "?"
            if len(targets) > 1 and self._active_idx == idx:
                for offset in range(1, len(targets)):
                    cand = (idx + offset) % len(targets)
                    if now >= self._cooldown_until.get(cand, 0.0):
                        self._active_idx = cand
                        print(
                            f"🔀 TiDB [{old_host}] hết hạn mức/lỗi ({type(exc).__name__}) "
                            f"— tự động chuyển sang TiDB dự phòng [{targets[cand]['host']}]!",
                            flush=True,
                        )
                        break

    def _candidate_order(self, n: int) -> List[int]:
        now = time.time()
        with self._lock:
            start = self._active_idx % n
            healthy = [
                (start + i) % n
                for i in range(n)
                if now >= self._cooldown_until.get((start + i) % n, 0.0)
            ]
            cooling = sorted(
                [i for i in range(n) if i not in healthy],
                key=lambda i: self._cooldown_until.get(i, 0.0),
            )
            return healthy + cooling

    def acquire(self) -> Tuple[int, object]:
        targets = self.targets()
        if not targets:
            raise RuntimeError("Chưa cấu hình cụm MySQL/TiDB nào")
        last_exc: Optional[Exception] = None
        for idx in self._candidate_order(len(targets)):
            target = targets[idx]
            q = self._pools.setdefault(idx, queue.Queue(maxsize=self.maxsize))
            try:
                try:
                    conn = q.get_nowait()
                    conn.ping(reconnect=True)
                except queue.Empty:
                    if idx not in self._initialized:
                        self.ensure_target_schema(idx, target)
                    conn = self._connect_target(target, target["database"])
                except Exception:
                    if idx not in self._initialized:
                        self.ensure_target_schema(idx, target)
                    conn = self._connect_target(target, target["database"])
                with self._lock:
                    self._active_idx = idx
                return idx, conn
            except Exception as exc:
                last_exc = exc
                self.mark_failed(idx, exc)
        raise last_exc or RuntimeError("Không kết nối được cụm TiDB nào")

    def release(self, idx: int, conn) -> None:
        q = self._pools.get(idx)
        if q is None:
            try:
                conn.close()
            except Exception:
                pass
            return
        try:
            q.put_nowait(conn)
        except queue.Full:
            try:
                conn.close()
            except Exception:
                pass

    def status_info(self) -> Dict:
        targets = self.targets()
        if not targets:
            return {"mode": "sqlite", "active_host": "local-sqlite", "targets_total": 0, "healthy_targets": 0}
        now = time.time()
        with self._lock:
            active = targets[self._active_idx % len(targets)]
            nodes = []
            healthy = 0
            for idx, t in enumerate(targets):
                rem = max(0, int(self._cooldown_until.get(idx, 0.0) - now))
                if rem == 0:
                    healthy += 1
                nodes.append({"name": t["name"], "host": t["host"], "cooldown_sec": rem})
            return {
                "mode": "mysql-cluster" if len(targets) > 1 else "mysql",
                "active_host": active["host"],
                "active_name": active["name"],
                "targets_total": len(targets),
                "healthy_targets": healthy,
                "nodes": nodes,
            }


_mysql_pool = _MySQLPool()


def get_active_db_info() -> Dict:
    return _mysql_pool.status_info() if _use_mysql() else {
        "mode": "sqlite",
        "active_host": "local-sqlite",
        "targets_total": 1,
        "healthy_targets": 1,
    }


@contextmanager
def get_db():
    if _use_mysql():
        idx, conn = _mysql_pool.acquire()
        wrapper = MySQLWrapper(conn)
        broken = False
        try:
            yield wrapper
            conn.commit()
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            if _is_failover_error(exc):
                broken = True
                _mysql_pool.mark_failed(idx, exc)
            raise
        finally:
            try:
                wrapper.close()
            except Exception:
                pass
            if broken:
                try:
                    conn.close()
                except Exception:
                    pass
            else:
                _mysql_pool.release(idx, conn)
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


def _run_with_db_failover(fn):
    """Nếu cụm TiDB đang dùng bất ngờ hết hạn mức giữa chừng, tự động thử lại ngay trên cụm TiDB dự phòng."""
    attempts = max(1, len(config.get_mysql_targets())) if _use_mysql() else 1
    last_exc = None
    for _ in range(attempts):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if _use_mysql() and _is_failover_error(exc) and attempts > 1:
                continue
            raise
    raise last_exc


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
        targets = config.get_mysql_targets()
        ok_any = False
        for idx, target in enumerate(targets):
            try:
                _mysql_pool.ensure_target_schema(idx, target)
                ok_any = True
            except Exception as exc:
                _mysql_pool.mark_failed(idx, exc)
        if not ok_any and targets:
            raise RuntimeError("Không khởi tạo được cụm TiDB nào (kiểm tra quota hoặc thông số kết nối).")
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
    if url_clipped:
        with _cache_lock:
            if url_clipped in _known_url_cache:
                return True

        def _check_url():
            with get_db() as db:
                return db.execute("SELECT id FROM raw_posts WHERE post_url = ? LIMIT 1", (url_clipped,)).fetchone()

        r = _run_with_db_failover(_check_url)
        if r:
            _cache_url(url_clipped)
            return True
        # Khi đã có post_url (có index), KHÔNG quét toàn bảng noi_dung_tho (MEDIUMTEXT) để tiết kiệm ~85% RU TiDB
        return False

    if clean == "_url_check_":
        return False
    body_hash = hashlib.sha256(clean.encode("utf-8", errors="ignore")).hexdigest()
    with _cache_lock:
        if body_hash in _known_body_hash_cache:
            return True

    def _check_body():
        with get_db() as db:
            return db.execute("SELECT id FROM raw_posts WHERE noi_dung_tho = ? LIMIT 1", (clean,)).fetchone()

    r2 = _run_with_db_failover(_check_body)
    if r2 is not None:
        with _cache_lock:
            if len(_known_body_hash_cache) >= 15000:
                _known_body_hash_cache.clear()
            _known_body_hash_cache.add(body_hash)
        return True
    return False


def get_known_urls(urls: List[str]) -> set:
    """Kiểm tra hàng loạt URL đã tồn tại (ưu tiên RAM cache để giảm RU TiDB)."""
    clean_urls = list(dict.fromkeys(_clip(u, 512) for u in (urls or []) if u and u.strip()))
    if not clean_urls:
        return set()
    known = set()
    to_query = []
    with _cache_lock:
        for u in clean_urls:
            if u in _known_url_cache:
                known.add(u)
            else:
                to_query.append(u)
    if not to_query:
        return known
    try:
        def _query():
            found_db = set()
            with get_db() as db:
                for i in range(0, len(to_query), 200):
                    chunk = to_query[i : i + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    for row in db.execute(
                        f"SELECT post_url FROM raw_posts WHERE post_url IN ({placeholders})",
                        chunk,
                    ).fetchall():
                        if row["post_url"]:
                            found_db.add(row["post_url"])
                    for row in db.execute(
                        f"SELECT source_url FROM phones WHERE source_url IN ({placeholders})",
                        chunk,
                    ).fetchall():
                        if row["source_url"]:
                            found_db.add(row["source_url"])
            return found_db

        found_db = _run_with_db_failover(_query)
        known.update(found_db)
        for u in found_db:
            _cache_url(u)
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
    url_clipped = _clip(post_url, 512)
    clean_body = noi_dung_tho.strip()

    def _insert():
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
                    clean_body,
                    url_clipped,
                    _clip(thoi_gian_tao or ts, 64),
                    phones_extracted,
                    ts,
                ),
            )
            return int(cur.lastrowid)

    post_id = _run_with_db_failover(_insert)
    if url_clipped:
        _cache_url(url_clipped)
    else:
        with _cache_lock:
            if len(_known_body_hash_cache) >= 15000:
                _known_body_hash_cache.clear()
            _known_body_hash_cache.add(hashlib.sha256(clean_body.encode("utf-8", errors="ignore")).hexdigest())
    _invalidate_read_caches()
    return post_id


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
    if added or duplicates:
        _invalidate_read_caches()
    return {"added": added, "duplicates": duplicates}


def list_all_phones() -> List[Dict]:
    global _phones_cache, _phones_cache_ts
    ttl = 15.0 if _use_mysql() else 2.0
    now = time.time()
    with _cache_lock:
        if _phones_cache is not None and (now - _phones_cache_ts) < ttl:
            return _phones_cache

    def _query():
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

    items = _run_with_db_failover(_query)
    with _cache_lock:
        _phones_cache = items
        _phones_cache_ts = time.time()
    return items


def mark_phones_exported(phones: List[str]) -> Dict:
    clean_phones = list(dict.fromkeys(p.strip() for p in (phones or []) if p and p.strip()))
    ts = now_vn_iso()
    if not clean_phones:
        return {"marked": 0, "exported_at": ts}

    def _update():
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
        return updated

    updated = _run_with_db_failover(_update)
    _invalidate_read_caches()
    return {"marked": updated, "exported_at": ts}


def unmark_phones_exported(phones: Optional[List[str]] = None) -> int:
    ts = now_vn_iso()

    def _update():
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

    res = _run_with_db_failover(_update)
    _invalidate_read_caches()
    return res


def phone_counts() -> Dict:
    global _counts_cache, _counts_cache_ts
    ttl = 15.0 if _use_mysql() else 2.0
    now = time.time()
    with _cache_lock:
        if _counts_cache is not None and (now - _counts_cache_ts) < ttl:
            return dict(_counts_cache)

    def _query():
        with get_db() as db:
            row = db.execute("""
                SELECT COUNT(*) AS total_unique, COUNT(NULLIF(exported_at, '')) AS exported
                FROM phones WHERE phone_type = 'Di động' AND length(phone) = 10
            """).fetchone()
            return dict(row)

    res = _run_with_db_failover(_query)
    with _cache_lock:
        _counts_cache = dict(res)
        _counts_cache_ts = time.time()
    return res


def get_db_stats() -> Dict:
    global _stats_cache, _stats_cache_ts
    ttl = 30.0 if _use_mysql() else 3.0
    now = time.time()
    with _cache_lock:
        if _stats_cache is not None and (now - _stats_cache_ts) < ttl:
            return dict(_stats_cache)

    def _query():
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

    res = _run_with_db_failover(_query)
    with _cache_lock:
        _stats_cache = dict(res)
        _stats_cache_ts = time.time()
    return res


def clear_all_db() -> None:
    def _clear():
        with get_db() as db:
            db.execute("DELETE FROM phones")
            db.execute("DELETE FROM raw_posts")

    _run_with_db_failover(_clear)
    with _cache_lock:
        _known_url_cache.clear()
        _known_body_hash_cache.clear()
    _invalidate_read_caches()


def delete_single_phone(phone: str) -> int:
    def _del():
        with get_db() as db:
            cur = db.execute("DELETE FROM phones WHERE phone = ?", (phone,))
            return int(cur.rowcount)

    res = _run_with_db_failover(_del)
    _invalidate_read_caches()
    return res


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
            cnt = int(cur.rowcount)
            if cnt:
                _invalidate_read_caches()
            return cnt
    except Exception:
        return 0


def cleanup_invalid_phone_authors() -> int:
    """Làm sạch các dòng có cột TÊN bị lưu nhầm thành SĐT, email (@vietid/@gmail) hoặc nhãn khách vãng lai."""
    try:
        from utils import extract_contact_name, is_invalid_author_name
        ts = now_vn_iso()
        with get_db() as db:
            rows = db.execute(
                "SELECT id, author, post_id FROM phones "
                "WHERE author = '' OR author LIKE '%@%' OR author LIKE '0%' OR author LIKE '+84%' OR author LIKE '84%' "
                "OR lower(author) IN ('ẩn danh', 'khách vãng lai', 'người dùng', 'unknown', 'user', 'guest')"
            ).fetchall()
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
            if deleted:
                _invalidate_read_caches()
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
    safe_page = max(1, int(page))
    # Trên TiDB Cloud, gom ghi mỗi 3 trang hoặc 60s (vẫn ghi ngay khi reset về trang 1) để tiết kiệm RU
    if _use_mysql() and safe_page > 1:
        now = time.time()
        with _cache_lock:
            prev = _cursor_last_written.get(clean_root)
            if prev and abs(safe_page - prev[0]) < 3 and (now - prev[1]) < 60.0:
                return
            _cursor_last_written[clean_root] = (safe_page, now)

    key = f"web_cursor:{clean_root}"
    val = str(safe_page)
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


_PEER_SYNC_FIELDS = (
    "phone", "prefix", "carrier", "phone_type", "district", "location", "source",
    "source_url", "author", "status", "published_at", "exported_at", "created_at", "updated_at",
)


def _batch_upsert_phones_mysql(conn, rows: List[Dict]) -> int:
    if not rows:
        return 0
    cols = ", ".join(_PEER_SYNC_FIELDS)
    row_ph = "(" + ",".join(["%s"] * len(_PEER_SYNC_FIELDS)) + ")"
    total = 0
    with conn.cursor() as cur:
        for i in range(0, len(rows), 200):
            chunk = rows[i : i + 200]
            placeholders = ",".join([row_ph] * len(chunk))
            params = []
            for r in chunk:
                params.extend(
                    [
                        r.get("phone") or "",
                        r.get("prefix") or "",
                        r.get("carrier") or "",
                        r.get("phone_type") or "Di động",
                        r.get("district") or "Đà Nẵng (Chung)",
                        r.get("location") or "Đà Nẵng",
                        r.get("source") or "Web URL",
                        r.get("source_url") or "",
                        r.get("author") or "Cá nhân (Đà Nẵng)",
                        r.get("status") or "Cá nhân",
                        r.get("published_at") or "",
                        r.get("exported_at") or "",
                        r.get("created_at") or now_vn_iso(),
                        r.get("updated_at") or r.get("created_at") or now_vn_iso(),
                    ]
                )
            sql = f"""
                INSERT INTO phones ({cols}) VALUES {placeholders}
                ON DUPLICATE KEY UPDATE
                    exported_at = IF(COALESCE(exported_at, '') = '' AND VALUES(exported_at) != '', VALUES(exported_at), exported_at),
                    status = IF(status = 'Đã xuất' OR VALUES(status) = 'Đã xuất', 'Đã xuất', status),
                    published_at = IF(VALUES(published_at) > COALESCE(published_at, ''), VALUES(published_at), published_at),
                    author = IF((author IN ('', 'Cá nhân (Đà Nẵng)') OR VALUES(updated_at) > updated_at) AND VALUES(author) != '', VALUES(author), author),
                    district = IF(VALUES(updated_at) > updated_at AND VALUES(district) != '', VALUES(district), district),
                    location = IF(VALUES(updated_at) > updated_at AND VALUES(location) != '', VALUES(location), location),
                    updated_at = IF(VALUES(updated_at) > updated_at, VALUES(updated_at), updated_at)
            """
            cur.execute(sql, params)
            total += len(chunk)
    conn.commit()
    return total


def sync_peer_tidb_clusters() -> Dict[str, int]:
    """Đồng bộ delta 2 chiều (SĐT mới + trạng thái Đã xuất) giữa cụm TiDB đang hoạt động và các cụm TiDB dự phòng/song song."""
    if not _use_mysql():
        return {"pulled": 0, "pushed": 0}
    targets = config.get_mysql_targets()
    if len(targets) < 2:
        return {"pulled": 0, "pushed": 0}

    pulled_total = 0
    pushed_total = 0
    try:
        active_idx, active_conn = _mysql_pool.acquire()
    except Exception:
        return {"pulled": 0, "pushed": 0}

    try:
        active_target = targets[active_idx]
        now_ts = now_vn_iso()
        now_epoch = time.time()

        for peer_idx, peer in enumerate(targets):
            if peer_idx == active_idx:
                continue
            with _mysql_pool._lock:
                if now_epoch < _mysql_pool._cooldown_until.get(peer_idx, 0.0):
                    continue
            peer_conn = None
            try:
                _mysql_pool.ensure_target_schema(peer_idx, peer)
                peer_conn = _mysql_pool._connect_target(peer, peer["database"])

                pull_key = f"peer_pull:{peer['host']}:{peer['user']}"
                push_key = f"peer_push:{peer['host']}:{peer['user']}"
                with active_conn.cursor(pymysql.cursors.DictCursor) as acur:
                    acur.execute("SELECT meta_key, meta_value FROM crawler_meta WHERE meta_key IN (%s, %s)", (pull_key, push_key))
                    meta = {r["meta_key"]: r["meta_value"] for r in acur.fetchall()}
                since_pull = meta.get(pull_key, "")
                since_push = meta.get(push_key, "")

                cols_sql = ", ".join(_PEER_SYNC_FIELDS)
                with peer_conn.cursor(pymysql.cursors.DictCursor) as pcur:
                    pcur.execute(
                        f"SELECT {cols_sql} FROM phones WHERE phone_type='Di động' AND length(phone)=10 AND updated_at >= %s ORDER BY updated_at ASC LIMIT 4000",
                        (since_pull,),
                    )
                    peer_rows = pcur.fetchall()
                if peer_rows:
                    pulled_total += _batch_upsert_phones_mysql(active_conn, peer_rows)

                with active_conn.cursor(pymysql.cursors.DictCursor) as acur:
                    acur.execute(
                        f"SELECT {cols_sql} FROM phones WHERE phone_type='Di động' AND length(phone)=10 AND updated_at >= %s ORDER BY updated_at ASC LIMIT 4000",
                        (since_push,),
                    )
                    local_rows = acur.fetchall()
                if local_rows:
                    pushed_total += _batch_upsert_phones_mysql(peer_conn, local_rows)

                new_cursor = (datetime.now(VN_TZ) - timedelta(minutes=2)).isoformat(timespec="seconds")
                with active_conn.cursor() as acur:
                    for mk in (pull_key, push_key):
                        acur.execute(
                            "INSERT INTO crawler_meta (meta_key, meta_value, updated_at) VALUES (%s, %s, %s) "
                            "ON DUPLICATE KEY UPDATE meta_value = VALUES(meta_value), updated_at = VALUES(updated_at)",
                            (mk, new_cursor, now_ts),
                        )
                active_conn.commit()
                if pulled_total or pushed_total:
                    _invalidate_read_caches()
                    print(
                        f"🔄 Peer TiDB sync [{active_target['host']} <-> {peer['host']}]: "
                        f"kéo {pulled_total}, đẩy {pushed_total} SĐT.",
                        flush=True,
                    )
            except Exception as exc:
                if _is_failover_error(exc):
                    _mysql_pool.mark_failed(peer_idx, exc)
                else:
                    print(f"⚠️ Peer TiDB sync lỗi ({peer['host']}): {exc}", flush=True)
            finally:
                if peer_conn is not None:
                    try:
                        peer_conn.close()
                    except Exception:
                        pass
    finally:
        _mysql_pool.release(active_idx, active_conn)

    return {"pulled": pulled_total, "pushed": pushed_total}
