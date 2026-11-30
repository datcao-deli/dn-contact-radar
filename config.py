import os
import json
from threading import Lock

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))

_env_file = os.path.join(BACKEND_DIR, ".env")
try:
    from dotenv import load_dotenv
    load_dotenv(_env_file)
except ImportError:
    if os.path.exists(_env_file):
        with open(_env_file, "r", encoding="utf-8") as _f:
            for _line in _f:
                _s = _line.strip()
                if _s and not _s.startswith("#") and "=" in _s:
                    _k, _v = _s.split("=", 1)
                    os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

DATA_DIR = os.getenv("DATA_DIR", BACKEND_DIR)
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.getenv("DB_PATH", os.path.join(DATA_DIR, "dn_phones.db"))
LOGS_DIR = os.path.join(DATA_DIR, "logs")
os.makedirs(LOGS_DIR, exist_ok=True)

PORT = int(os.getenv("PORT", "8765"))
HOST = os.getenv("HOST", "0.0.0.0")

import hashlib as _hashlib
import hmac as _hmac
ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASSWORD_SHA256 = (
    _hashlib.sha256(os.environ["ADMIN_PASSWORD"].encode("utf-8")).hexdigest()
    if os.getenv("ADMIN_PASSWORD")
    else "199d11f921fc5448ec12fcb6a513da8acadb10ab743bf2362ba426c4c52e2544"
)
SESSION_SECRET = os.getenv("SESSION_SECRET", "dnr::" + ADMIN_PASSWORD_SHA256)
SESSION_TTL_SECONDS = 30 * 24 * 3600


def get_internal_crawler_token() -> str:
    return _hmac.new(SESSION_SECRET.encode("utf-8"), b"internal_crawler", _hashlib.sha256).hexdigest()

MYSQL_HOST = os.getenv("MYSQL_HOST", "").strip()
_is_remote_mysql = bool(MYSQL_HOST and MYSQL_HOST not in ("127.0.0.1", "localhost"))
DB_TYPE = os.getenv("DB_TYPE", "mysql" if _is_remote_mysql else "sqlite").lower()
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "4000" if _is_remote_mysql else "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DB = os.getenv("MYSQL_DB", "dn_phones_db")

FACEBOOK_SUPERVISOR_PID = os.path.join(LOGS_DIR, ".facebook_crawler_supervisor.pid")
FACEBOOK_CRAWLER_LOG = os.path.join(LOGS_DIR, "facebook_crawler.log")
THREADS_SUPERVISOR_PID = os.path.join(LOGS_DIR, ".threads_crawler_supervisor.pid")
THREADS_CRAWLER_LOG = os.path.join(LOGS_DIR, "threads_crawler.log")
WEB_SUPERVISOR_PID = os.path.join(LOGS_DIR, ".web_crawler_supervisor.pid")
WEB_CRAWLER_LOG = os.path.join(LOGS_DIR, "web_crawler.log")

CRAWLER_DESIRED_STATE_FILE = os.path.join(LOGS_DIR, ".crawler_state.json")
CRAWLER_SOURCES_FILE = os.path.join(LOGS_DIR, ".crawler_sources.json")

db_lock = Lock()

# Public Da Nang Facebook groups (accessible without login via SSR)
DEFAULT_FB_GROUPS = [
    "hoixeghepdanangtamky",
    "xetienchuyendanangtamky",
    "xeghepquangngaidanang",
    "xeghephuequangnamdanang",
]

DEFAULT_FB_DORKS = [
    'site:facebook.com/groups "Đà Nẵng" "0905"',
    'site:facebook.com/groups "Đà Nẵng" "0935"',
    'site:facebook.com/groups "Đà Nẵng" "098"',
    'site:facebook.com/groups "Đà Nẵng" "091"',
    'site:facebook.com/groups "Đà Nẵng" "096"',
    'site:facebook.com/groups "Đà Nẵng" "097"',
    'site:facebook.com/groups "Đà Nẵng" "070"',
    'site:facebook.com/groups "Đà Nẵng" "089"',
    'site:facebook.com/groups "Hải Châu" "09"',
    'site:facebook.com/groups "Sơn Trà" "09"',
    'site:facebook.com/groups "Thanh Khê" "09"',
    'site:facebook.com/groups "Liên Chiểu" "09"',
    'site:facebook.com/groups "Ngũ Hành Sơn" "09"',
    'site:facebook.com/groups "Cẩm Lệ" "09"',
    'site:facebook.com/groups "Hòa Vang" "09"',
    'site:facebook.com/groups "phòng trọ Đà Nẵng" "09"',
    'site:facebook.com/groups "cho thuê Đà Nẵng" "09"',
    'site:facebook.com/groups "thanh lý Đà Nẵng" "09"',
    'site:facebook.com "Đà Nẵng" "chính chủ" "0905"',
    'site:facebook.com "Đà Nẵng" "chính chủ" "0935"',
    'site:facebook.com "Đà Nẵng" "thanh lý" "09"',
    'site:facebook.com "Hải Châu" "0905"',
    'site:facebook.com "Sơn Trà" "0905"',
    'site:facebook.com "Liên Chiểu" "0905"',
]

DEFAULT_THREADS_QUERIES = [
    "đà nẵng 09",
    "đà nẵng 0905",
    "đà nẵng 0935",
    "đà nẵng 090",
    "đà nẵng 098",
    "đà nẵng 096",
    "đà nẵng 097",
    "đà nẵng 091",
    "đà nẵng 070",
    "đà nẵng 079",
    "đà nẵng 03",
    "đà nẵng 08",
    "zalo đà nẵng",
    "hải châu đà nẵng",
    "sơn trà đà nẵng",
    "thanh khê đà nẵng",
    "liên chiểu đà nẵng",
    "ngũ hành sơn đà nẵng",
    "cẩm lệ đà nẵng",
    "phòng trọ đà nẵng",
    "cho thuê phòng đà nẵng",
    "pass phòng đà nẵng",
    "chính chủ đà nẵng",
    "xe ghép đà nẵng",
    "thanh lý đà nẵng",
    "bán xe đà nẵng",
]

DEFAULT_WEB_URLS = [
    "https://phongtro123.com/tinh-thanh/da-nang",
    "https://phongtro123.com/tinh-thanh/da-nang?page=2",
    "https://phongtro123.com/tinh-thanh/da-nang?page=3",
    "https://phongtro123.com/tinh-thanh/da-nang?page=4",
    "https://phongtro123.com/tinh-thanh/da-nang?page=5",
    "https://phongtro123.com/tinh-thanh/da-nang?page=6",
    "https://phongtro123.com/tinh-thanh/da-nang?page=7",
    "https://phongtro123.com/tinh-thanh/da-nang?page=8",
    "https://phongtro123.com/tinh-thanh/da-nang?page=9",
    "https://phongtro123.com/tinh-thanh/da-nang?page=10",
    "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang",
    "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang?page=2",
    "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang?page=3",
    "https://phongtro123.com/tim-nguoi-o-ghep-da-nang",
    "https://phongtro123.com/tim-nguoi-o-ghep-da-nang?page=2",
    "https://phongtro123.com/tim-nguoi-o-ghep-da-nang?page=3",
    "https://tromoi.com/phong-tro-tai-da-nang",
    "https://tromoi.com/phong-tro-tai-da-nang?page=2",
    "https://tromoi.com/phong-tro-tai-da-nang?page=3",
    "https://tromoi.com/phong-tro-tai-da-nang?page=4",
    "https://tromoi.com/phong-tro-tai-da-nang?page=5",
    "https://thuephongtro.com/cho-thue-phong-tro-da-nang",
    "https://thuephongtro.com/cho-thue-phong-tro-da-nang?page=2",
    "https://thuephongtro.com/cho-thue-phong-tro-da-nang?page=3",
    "https://thuephongtro.com/cho-thue-phong-tro-da-nang?page=4",
    "https://thuephongtro.com/cho-thue-phong-tro-da-nang?page=5",
]

DEFAULT_WEB_DORKS = [
    'site:phongtro123.com "Đà Nẵng" "0905"',
    'site:phongtro123.com "Đà Nẵng" "0935"',
    'site:phongtro123.com "Đà Nẵng" "098"',
    'site:phongtro123.com "Hải Châu" "09"',
    'site:phongtro123.com "Sơn Trà" "09"',
    'site:phongtro123.com "Liên Chiểu" "09"',
    'site:phongtro123.com "Ngũ Hành Sơn" "09"',
    'site:tromoi.com "Đà Nẵng" "09"',
    'site:thuephongtro.com "Đà Nẵng" "09"',
    '"Đà Nẵng" "chính chủ" "0905"',
    '"Đà Nẵng" "chính chủ" "0935"',
    '"Đà Nẵng" "thanh lý" "zalo" "09"',
    '"Hải Châu" "cho thuê" "0905"',
    '"Sơn Trà" "cho thuê" "0905"',
    '"Thanh Khê" "cho thuê" "0905"',
]


def load_crawler_sources() -> dict:
    defaults = {
        "fb_groups": list(DEFAULT_FB_GROUPS),
        "fb_dorks": list(DEFAULT_FB_DORKS),
        "threads_queries": list(DEFAULT_THREADS_QUERIES),
        "web_urls": list(DEFAULT_WEB_URLS),
        "web_dorks": list(DEFAULT_WEB_DORKS),
        "enable_ddgs_search": True,
        "enable_osm": False,
        "crawl_interval_seconds": int(os.getenv("CRAWL_INTERVAL_SECONDS", "1800")),
    }
    if os.path.exists(CRAWLER_SOURCES_FILE):
        try:
            with open(CRAWLER_SOURCES_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                return {**defaults, **saved}
        except Exception:
            pass
    return defaults


def save_crawler_sources(data: dict) -> dict:
    merged = {**load_crawler_sources(), **data}
    with open(CRAWLER_SOURCES_FILE, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    return merged
