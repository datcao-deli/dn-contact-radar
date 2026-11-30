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
WEB_CURSORS_FILE = os.path.join(LOGS_DIR, ".web_cursors.json")

db_lock = Lock()

# Public Da Nang Facebook groups across industries (accessible without login via SSR)
DEFAULT_FB_GROUPS = [
    "hoixeghepdanangtamky",
    "xetienchuyendanangtamky",
    "xeghepquangngaidanang",
    "xeghephuequangnamdanang",
    "muabannhadatdanang",
    "batdongsandanang",
    "raovatdanang43",
    "vieclamdanang43",
]

DEFAULT_FB_DORKS = [
    'site:facebook.com/groups "Đà Nẵng" "bất động sản" "09"',
    'site:facebook.com/groups "Đà Nẵng" "nhà đất" "09"',
    'site:facebook.com/groups "Đà Nẵng" "xe ghép" "09"',
    'site:facebook.com/groups "Đà Nẵng" "xe tiện chuyến" "09"',
    'site:facebook.com/groups "Đà Nẵng" "thuê xe" "09"',
    'site:facebook.com/groups "Đà Nẵng" "thẩm mỹ" "09"',
    'site:facebook.com/groups "Đà Nẵng" "nail" "09"',
    'site:facebook.com/groups "Đà Nẵng" "nối mi" "09"',
    'site:facebook.com/groups "Đà Nẵng" "spa" "09"',
    'site:facebook.com/groups "Đà Nẵng" "phun xăm" "09"',
    'site:facebook.com/groups "Đà Nẵng" "salon tóc" "09"',
    'site:facebook.com/groups "Đà Nẵng" "nội thất" "09"',
    'site:facebook.com/groups "Đà Nẵng" "điện lạnh" "09"',
    'site:facebook.com/groups "Đà Nẵng" "xây dựng" "09"',
    'site:facebook.com/groups "Đà Nẵng" "chuyển nhà" "09"',
    'site:facebook.com/groups "Đà Nẵng" "khách sạn" "09"',
    'site:facebook.com/groups "Đà Nẵng" "homestay" "09"',
    'site:facebook.com/groups "Đà Nẵng" "nhà hàng" "09"',
    'site:facebook.com/groups "Đà Nẵng" "cafe" "09"',
    'site:facebook.com/groups "Đà Nẵng" "cưới hỏi" "09"',
    'site:facebook.com/groups "Đà Nẵng" "hoa tươi" "09"',
    'site:facebook.com/groups "Đà Nẵng" "tuyển dụng" "09"',
    'site:facebook.com/groups "Đà Nẵng" "thanh lý" "09"',
    'site:facebook.com/groups "Đà Nẵng" "bán xe" "09"',
    'site:facebook.com/groups "Đà Nẵng" "0905"',
    'site:facebook.com/groups "Đà Nẵng" "0935"',
    'site:facebook.com/groups "Hải Châu" "09"',
    'site:facebook.com/groups "Sơn Trà" "09"',
    'site:facebook.com/groups "Thanh Khê" "09"',
    'site:facebook.com/groups "Liên Chiểu" "09"',
    'site:facebook.com/groups "Ngũ Hành Sơn" "09"',
    'site:facebook.com/groups "Cẩm Lệ" "09"',
    'site:facebook.com/groups "Hòa Vang" "09"',
    'site:facebook.com "Đà Nẵng" "nail" "0905"',
    'site:facebook.com "Đà Nẵng" "thẩm mỹ" "0905"',
    'site:facebook.com "Đà Nẵng" "spa" "0935"',
    'site:facebook.com "Đà Nẵng" "xe ghép" "0905"',
    'site:facebook.com "Đà Nẵng" "bất động sản" "0905"',
    'site:facebook.com "Đà Nẵng" "chính chủ" "0905"',
]

DEFAULT_THREADS_QUERIES = [
    "đà nẵng bất động sản",
    "đà nẵng nhà đất",
    "đà nẵng xe ghép",
    "đà nẵng thuê xe",
    "đà nẵng thẩm mỹ",
    "đà nẵng nail",
    "đà nẵng nối mi",
    "đà nẵng spa",
    "đà nẵng phun xăm",
    "đà nẵng salon tóc",
    "đà nẵng nội thất",
    "đà nẵng điện lạnh",
    "đà nẵng khách sạn",
    "đà nẵng homestay",
    "đà nẵng nhà hàng",
    "đà nẵng cafe",
    "đà nẵng hoa tươi",
    "đà nẵng chụp ảnh",
    "đà nẵng cưới hỏi",
    "đà nẵng chuyển nhà",
    "đà nẵng tuyển dụng",
    "đà nẵng 0905",
    "đà nẵng 0935",
    "đà nẵng 09",
    "đà nẵng 08",
    "đà nẵng 07",
    "đà nẵng 03",
    "zalo đà nẵng",
    "hải châu đà nẵng",
    "sơn trà đà nẵng",
    "thanh khê đà nẵng",
    "liên chiểu đà nẵng",
    "ngũ hành sơn đà nẵng",
    "cẩm lệ đà nẵng",
    "thanh lý đà nẵng",
    "bán xe đà nẵng",
]

DEFAULT_WEB_URLS = [
    # Bất động sản Đà Nẵng (mua bán + cho thuê)
    "https://bds123.vn/ban-nha-da-nang.html",
    "https://bds123.vn/ban-dat-da-nang.html",
    "https://bds123.vn/ban-can-ho-chung-cu-da-nang.html",
    "https://bds123.vn/cho-thue-nha-da-nang.html",
    "https://bds123.vn/cho-thue-mat-bang-da-nang.html",
    "https://guland.vn/mua-ban-bat-dong-san-da-nang",
    "https://guland.vn/cho-thue-bat-dong-san-da-nang",
    "https://alonhadat.com.vn/can-ban-nha-dat/da-nang",
    "https://alonhadat.com.vn/cho-thue-nha-dat/da-nang",
    # Tuyển dụng / Doanh nghiệp / Cửa hàng đa ngành Đà Nẵng
    "https://vieclamdanang.vn/viec-lam",
    # Danh bạ đa ngành Đà Nẵng (thẩm mỹ, nail, spa, xe ghép, nhà hàng, khách sạn, nội thất...)
    "https://top10danang.com/",
    "https://toplistdanang.com/",
    "https://topdanangaz.com/",
    # Phòng trọ & nhà nguyên căn Đà Nẵng
    "https://phongtro123.com/tinh-thanh/da-nang",
    "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang",
    "https://phongtro123.com/tim-nguoi-o-ghep-da-nang",
    "https://tromoi.com/phong-tro-tai-da-nang",
    "https://tromoi.com/nha-nguyen-can-tai-da-nang",
    "https://tromoi.com/can-ho-tai-da-nang",
    "https://thuephongtro.com/cho-thue-phong-tro-da-nang",
]

DEFAULT_WEB_DORKS = [
    '"Đà Nẵng" "bất động sản" "0905" -nha-khoa',
    '"Đà Nẵng" "nhà đất" "0935" -nha-khoa',
    '"Đà Nẵng" "xe ghép" "09" -nha-khoa',
    '"Đà Nẵng" "xe tiện chuyến" "09" -nha-khoa',
    '"Đà Nẵng" "thuê xe tự lái" "09" -nha-khoa',
    '"Đà Nẵng" "thẩm mỹ" "09" -nha-khoa',
    '"Đà Nẵng" "tiệm nail" "09" -nha-khoa',
    '"Đà Nẵng" "nối mi" "09" -nha-khoa',
    '"Đà Nẵng" "phun xăm" "09" -nha-khoa',
    '"Đà Nẵng" "spa" "0905" -nha-khoa',
    '"Đà Nẵng" "salon tóc" "09" -nha-khoa',
    '"Đà Nẵng" "nội thất" "09" -nha-khoa',
    '"Đà Nẵng" "điện lạnh" "09" -nha-khoa',
    '"Đà Nẵng" "chuyển nhà" "09" -nha-khoa',
    '"Đà Nẵng" "xây dựng" "09" -nha-khoa',
    '"Đà Nẵng" "khách sạn" "09" -nha-khoa',
    '"Đà Nẵng" "homestay" "09" -nha-khoa',
    '"Đà Nẵng" "nhà hàng" "09" -nha-khoa',
    '"Đà Nẵng" "cafe" "09" -nha-khoa',
    '"Đà Nẵng" "hoa tươi" "09" -nha-khoa',
    '"Đà Nẵng" "cưới hỏi" "09" -nha-khoa',
    '"Đà Nẵng" "thú cưng" "09" -nha-khoa',
    '"Đà Nẵng" "sửa xe" "09" -nha-khoa',
    '"Đà Nẵng" "tuyển dụng" "09" -nha-khoa',
    '"Đà Nẵng" "thanh lý" "zalo" "09" -nha-khoa',
    'site:bds123.vn "Đà Nẵng" "09"',
    'site:alonhadat.com.vn "Đà Nẵng" "09"',
    'site:guland.vn "Đà Nẵng" "09"',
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
