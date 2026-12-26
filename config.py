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
MYSQL_FALLBACK_HOST = os.getenv("MYSQL_FALLBACK_HOST", "").strip()
_has_any_remote_mysql = any(
    h and h not in ("127.0.0.1", "localhost")
    for h in (MYSQL_HOST, MYSQL_FALLBACK_HOST, os.getenv("MYSQL_2_HOST", "").strip())
)
DB_TYPE = os.getenv("DB_TYPE", "mysql" if _has_any_remote_mysql else "sqlite").lower()
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "4000" if _has_any_remote_mysql else "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DB = os.getenv("MYSQL_DB", "dn_phones_db")

# Phân chia tải khi chạy song song nhiều cụm Render (vd: Render #1 đặt NODE_INDEX=0 NODE_TOTAL=2, Render #2 đặt NODE_INDEX=1 NODE_TOTAL=2)
NODE_TOTAL = max(1, int(os.getenv("NODE_TOTAL", "1") or 1))
NODE_INDEX = max(0, min(NODE_TOTAL - 1, int(os.getenv("NODE_INDEX", "0") or 0)))


def get_mysql_targets() -> list:
    """Trả về danh sách các cụm MySQL/TiDB theo thứ tự ưu tiên (chính -> dự phòng/song song)."""
    targets = []
    seen = set()

    def _add(name: str, host: str, port_raw, user: str, password: str, database: str):
        h = (host or "").strip()
        u = (user or "").strip()
        if not h or not u:
            return
        try:
            p = int(port_raw or (4000 if h not in ("127.0.0.1", "localhost") else 3306))
        except Exception:
            p = 4000
        db_name = (database or MYSQL_DB or "dn_phones_db").strip()
        sig = (h.lower(), p, u, db_name)
        if sig in seen:
            return
        seen.add(sig)
        targets.append(
            {
                "name": name,
                "host": h,
                "port": p,
                "user": u,
                "password": password or "",
                "database": db_name,
            }
        )

    _add("primary", MYSQL_HOST, os.getenv("MYSQL_PORT", ""), MYSQL_USER, MYSQL_PASSWORD, MYSQL_DB)
    _add(
        "fallback",
        MYSQL_FALLBACK_HOST,
        os.getenv("MYSQL_FALLBACK_PORT", "4000"),
        os.getenv("MYSQL_FALLBACK_USER", ""),
        os.getenv("MYSQL_FALLBACK_PASSWORD", ""),
        os.getenv("MYSQL_FALLBACK_DB", MYSQL_DB),
    )
    for idx in range(2, 6):
        _add(
            f"node{idx}",
            os.getenv(f"MYSQL_{idx}_HOST", ""),
            os.getenv(f"MYSQL_{idx}_PORT", "4000"),
            os.getenv(f"MYSQL_{idx}_USER", ""),
            os.getenv(f"MYSQL_{idx}_PASSWORD", ""),
            os.getenv(f"MYSQL_{idx}_DB", MYSQL_DB),
        )
    return targets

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
    # 3 nhóm có link trực tiếp từ file 100 nguồn hội nhóm Facebook Đà Nẵng
    "1284198799129452",  # Review Đà Nẵng - Hội An
    "1637156823467901",  # Chợ Quảng Nam - Đà Nẵng
    "1495981913994547",  # Hội Mua Bán Đà Nẵng
    # Xe ghép / Tiện chuyến / Di chuyển Đà Nẵng
    "hoixeghepdanangtamky",
    "xetienchuyendanangtamky",
    "xeghepquangngaidanang",
    "xeghephuequangnamdanang",
    "xeghepdanang",
    "xeghepdananghue",
    "xeghepdananghoian",
    "xeghepdanangquangnam",
    "xeghepdanangquangngai",
    "hoixeghepdanang",
    "xetienchuyendanang",
    "xeghephuedanang",
    "xeghepdanangquangtri",
    "xeghepdanangquangbinh",
    "thuexemaydanang",
    "thuexetulaidanang",
    # Nhà đất / BĐS chính chủ / Phòng trọ / Ở ghép / Chung cư Đà Nẵng
    "muabannhadatdanang",
    "batdongsandanang",
    "nhadatdanang",
    "nhadatdanangchinhchu",
    "muabannhadatdanangchinhchu",
    "bdsdanang",
    "chothuenhadanang",
    "chothuecanhodanang",
    "phongtrodanang",
    "phongtrodananggiare",
    "timphongtrodanang",
    "chothuephongtrodanang",
    "nhanguyencandanang",
    "timnguoioghepdanang",
    "oghepdanang",
    "passphongtrodanang",
    "phongtrohaichau",
    "phongtrosontra",
    "phongtrolienchieu",
    "phongtrothanhkhe",
    "phongtronguhanhson",
    "phongtrocamle",
    "nhadathaichau",
    "nhadatsontra",
    "nhadatthanhkhe",
    "nhadatlienchieu",
    "nhadatnguhanhson",
    "nhadatcamle",
    "nhadathoavang",
    "nhadathoaxuan",
    "nhadatnamhoaxuan",
    "cudanhoaxuan",
    "cudanfptcitydanang",
    "chungcudanang",
    "cudanchungcudanang",
    # Cư dân từng quận & cộng đồng địa phương Đà Nẵng
    "nguoidanang",
    "congdongdanang",
    "danang24h",
    "toiyeudanang",
    "cudanhaichau",
    "cudansontra",
    "cudanthanhkhe",
    "cudanlienchieu",
    "cudancamle",
    "cudannguhanhson",
    "cudanhoavang",
    # Rao vặt / Chợ đồ cũ / Pass đồ / Thanh lý / Ô tô / Xe máy / Điện tử Đà Nẵng
    "raovatdanang43",
    "raovatdanang",
    "muabandanang",
    "chototdanang",
    "chototdanang43",
    "choonline43",
    "thanhlydodanang",
    "thanhlydanang",
    "passdodanang",
    "chodocudanang",
    "chosinhviendanang",
    "thanhlydomevabedanang",
    "muabanxemaycudanang",
    "xemaycudanang",
    "otocudanang",
    "otodanang",
    "dienthoaicudanang",
    "laptopcudanang",
    "noithatcudanang",
    # Review / Ăn uống / Du lịch / Expats / Gia đình / Mẹ bỉm / Sinh viên / Việc làm / Sở thích Đà Nẵng
    "reviewdanang",
    "reviewanuongdanang",
    "angiordanang",
    "anvatdanang",
    "dulichdanang",
    "homestaydanang",
    "danangexpats",
    "mebimsuadanang",
    "mevabedanang",
    "giupviecdanang",
    "sinhviendanang",
    "sinhvienkinhtedanang",
    "sinhvienbachkhoadanang",
    "sinhvienduytandanang",
    "vieclamdanang43",
    "vieclamdanang",
    "vieclamthem43",
    "timvieclamdanang",
    "pickleballdanang",
    "caulongdanang",
    "chaybodanang",
    "yeuchomeodanang",
]

DEFAULT_FB_DORKS = [
    # Xe ghép — CHỈ bài nhu cầu khách tìm xe / đặt ghế
    'site:facebook.com/groups "Đà Nẵng" "cần tìm xe ghép" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "tìm xe ghép" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "cần xe tiện chuyến" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "cần 1 ghế" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "cần 2 ghế" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "ai có xe" "09" -nha-khoa',
    # Nail — CHỈ bài nhu cầu khách hỏi/tìm chỗ làm
    'site:facebook.com/groups "Đà Nẵng" "cần làm nail" "09" -nha-khoa -tham-my',
    'site:facebook.com/groups "Đà Nẵng" "xin review" "nail" "09" -nha-khoa -tham-my',
    'site:facebook.com/groups "Đà Nẵng" "tìm chỗ làm nail" "09" -nha-khoa -tham-my',
    'site:facebook.com/groups "Đà Nẵng" "tìm chỗ nối mi" "09" -nha-khoa -tham-my',
    'site:facebook.com/groups "Đà Nẵng" "tìm chỗ gội đầu" "09" -nha-khoa -tham-my',
    # BĐS chính chủ / mua bán cá nhân
    'site:facebook.com/groups "Đà Nẵng" "chính chủ bán nhà" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "chính chủ bán đất" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "cần mua nhà" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "cần mua đất" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "cần thuê nhà" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "cho thuê chính chủ" "09" -nha-khoa',
    # Rao vặt cá nhân / thanh lý / pass đồ / xe cũ chính chủ / phòng trọ
    'site:facebook.com/groups "Đà Nẵng" "thanh lý" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "pass lại" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "bán xe chính chủ" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "tìm phòng trọ" "09" -nha-khoa',
    'site:facebook.com/groups "Đà Nẵng" "ở ghép" "09" -nha-khoa',
    'site:facebook.com/groups "Hải Châu" "chính chủ" "09" -nha-khoa',
    'site:facebook.com/groups "Sơn Trà" "chính chủ" "09" -nha-khoa',
    'site:facebook.com/groups "Thanh Khê" "chính chủ" "09" -nha-khoa',
    'site:facebook.com/groups "Liên Chiểu" "chính chủ" "09" -nha-khoa',
    'site:facebook.com/groups "Ngũ Hành Sơn" "chính chủ" "09" -nha-khoa',
    'site:facebook.com/groups "Cẩm Lệ" "chính chủ" "09" -nha-khoa',
]

DEFAULT_THREADS_QUERIES = [
    "đà nẵng cần tìm xe ghép",
    "đà nẵng tìm xe ghép",
    "đà nẵng cần làm nail",
    "đà nẵng xin review nail",
    "đà nẵng chính chủ bán nhà",
    "đà nẵng chính chủ bán đất",
    "đà nẵng cần mua nhà",
    "đà nẵng cần thuê phòng",
    "đà nẵng pass phòng",
    "đà nẵng pass lại",
    "đà nẵng thanh lý",
    "đà nẵng bán xe chính chủ",
    "đà nẵng ở ghép",
    "đà nẵng 0905",
    "đà nẵng 0935",
    "hải châu chính chủ",
    "sơn trà chính chủ",
    "thanh khê chính chủ",
    "liên chiểu chính chủ",
    "cẩm lệ chính chủ",
]

DEFAULT_WEB_URLS = [
    # Mogi.vn — BĐS & phòng trọ Đà Nẵng toàn thành phố + từng quận (lượng tin mới cực lớn)
    "https://mogi.vn/da-nang/mua-nha-dat",
    "https://mogi.vn/da-nang/thue-nha-dat",
    "https://mogi.vn/da-nang/thue-phong-tro-nha-tro",
    "https://mogi.vn/da-nang/quan-hai-chau/mua-nha-dat",
    "https://mogi.vn/da-nang/quan-son-tra/mua-nha-dat",
    "https://mogi.vn/da-nang/quan-ngu-hanh-son/mua-nha-dat",
    "https://mogi.vn/da-nang/quan-thanh-khe/mua-nha-dat",
    "https://mogi.vn/da-nang/quan-lien-chieu/mua-nha-dat",
    "https://mogi.vn/da-nang/quan-cam-le/mua-nha-dat",
    "https://mogi.vn/da-nang/huyen-hoa-vang/mua-nha-dat",
    "https://mogi.vn/da-nang/quan-hai-chau/thue-nha-dat",
    "https://mogi.vn/da-nang/quan-son-tra/thue-nha-dat",
    "https://mogi.vn/da-nang/quan-ngu-hanh-son/thue-nha-dat",
    "https://mogi.vn/da-nang/quan-thanh-khe/thue-nha-dat",
    "https://mogi.vn/da-nang/quan-lien-chieu/thue-nha-dat",
    "https://mogi.vn/da-nang/quan-cam-le/thue-nha-dat",
    # i-Batdongsan.com — Đà Nẵng (t3)
    "https://i-batdongsan.com/can-ban-nha-dat/da-nang-t3.htm",
    "https://i-batdongsan.com/can-ban-nha-ngo-hem/da-nang-t3.htm",
    "https://i-batdongsan.com/can-ban-dat/da-nang-t3.htm",
    "https://i-batdongsan.com/cho-thue-nha-ngo-hem/da-nang-t3.htm",
    "https://i-batdongsan.com/cho-thue-can-ho-chung-cu/da-nang-t3.htm",
    "https://i-batdongsan.com/cho-thue-phong-tro-nha-tro/da-nang-t3.htm",
    # Meeyland.com — Đà Nẵng
    "https://meeyland.com/mua-ban-nha-dat-da-nang",
    "https://meeyland.com/cho-thue-nha-dat-da-nang",
    "https://meeyland.com/ban-nha-rieng-da-nang",
    "https://meeyland.com/ban-dat-da-nang",
    "https://meeyland.com/ban-can-ho-chung-cu-da-nang",
    "https://meeyland.com/cho-thue-nha-rieng-da-nang",
    "https://meeyland.com/cho-thue-can-ho-chung-cu-da-nang",
    "https://meeyland.com/cho-thue-phong-tro-nha-tro-da-nang",
    # Rao vặt cá nhân Đà Nẵng (chỉ giữ nhà đất & xe cá nhân)
    "https://rongbay.com/Da-Nang/Mua-ban-nha-dat-c15.html",
    "https://rongbay.com/Da-Nang/Thue-va-cho-thue-nha-c272.html",
    "https://rongbay.com/Da-Nang/O-to-c19.html",
    "https://rongbay.com/Da-Nang/Xe-may-Xe-dap-c20.html",
    # Bất động sản cá nhân / chính chủ Đà Nẵng (tổng + từng quận)
    "https://alonhadat.com.vn/can-ban-nha-dat/da-nang",
    "https://alonhadat.com.vn/cho-thue-nha-dat/da-nang",
    "https://guland.vn/mua-ban-bat-dong-san-da-nang",
    "https://guland.vn/cho-thue-bat-dong-san-da-nang",
    "https://bds123.vn/ban-nha-da-nang.html",
    "https://bds123.vn/ban-dat-da-nang.html",
    "https://bds123.vn/ban-can-ho-chung-cu-da-nang.html",
    "https://bds123.vn/cho-thue-nha-da-nang.html",
    "https://bds123.vn/cho-thue-can-ho-chung-cu-da-nang.html",
    "https://nhadat.cafeland.vn/nha-dat-ban-tai-da-nang/",
    "https://nhadat.cafeland.vn/cho-thue-tai-da-nang/",
    "https://nhadat.cafeland.vn/nha-dat-ban-tai-quan-hai-chau-da-nang/",
    "https://nhadat.cafeland.vn/nha-dat-ban-tai-quan-son-tra-da-nang/",
    "https://nhadat.cafeland.vn/nha-dat-ban-tai-quan-ngu-hanh-son-da-nang/",
    "https://nhadat.cafeland.vn/nha-dat-ban-tai-quan-lien-chieu-da-nang/",
    "https://nhadat.cafeland.vn/nha-dat-ban-tai-quan-thanh-khe-da-nang/",
    "https://nhadat.cafeland.vn/nha-dat-ban-tai-quan-cam-le-da-nang/",
    "https://nhadat.cafeland.vn/cho-thue-tai-quan-hai-chau-da-nang/",
    "https://nhadat.cafeland.vn/cho-thue-tai-quan-son-tra-da-nang/",
    "https://nhadat.cafeland.vn/cho-thue-tai-quan-ngu-hanh-son-da-nang/",
    "https://nhadat.cafeland.vn/cho-thue-tai-quan-lien-chieu-da-nang/",
    "https://nhadat.cafeland.vn/cho-thue-tai-quan-thanh-khe-da-nang/",
    "https://nhadat.cafeland.vn/cho-thue-tai-quan-cam-le-da-nang/",
    "https://batdongsan.vn/ban-nha-da-nang",
    "https://batdongsan.vn/ban-nha-rieng-da-nang",
    "https://batdongsan.vn/ban-dat-da-nang",
    "https://batdongsan.vn/ban-can-ho-chung-cu-da-nang",
    "https://batdongsan.vn/cho-thue-nha-rieng-da-nang",
    "https://batdongsan.vn/cho-thue-can-ho-chung-cu-da-nang",
    "https://homedy.com/ban-nha-dat-da-nang",
    "https://homedy.com/ban-nha-rieng-da-nang",
    "https://homedy.com/ban-dat-da-nang",
    "https://homedy.com/ban-can-ho-da-nang",
    "https://homedy.com/ban-nha-dat-quan-hai-chau-da-nang",
    "https://homedy.com/ban-nha-dat-quan-son-tra-da-nang",
    "https://homedy.com/ban-nha-dat-quan-ngu-hanh-son-da-nang",
    "https://homedy.com/ban-nha-dat-quan-lien-chieu-da-nang",
    "https://homedy.com/ban-nha-dat-quan-thanh-khe-da-nang",
    "https://homedy.com/ban-nha-dat-quan-cam-le-da-nang",
    "https://homedy.com/ban-nha-dat-huyen-hoa-vang-da-nang",
    "https://homedy.com/cho-thue-nha-dat-da-nang",
    "https://homedy.com/cho-thue-nha-tro-phong-tro-da-nang",
    "https://homedy.com/cho-thue-nha-rieng-da-nang",
    "https://homedy.com/cho-thue-can-ho-da-nang",
    "https://homedy.com/cho-thue-nha-dat-quan-hai-chau-da-nang",
    "https://homedy.com/cho-thue-nha-dat-quan-son-tra-da-nang",
    "https://homedy.com/cho-thue-nha-dat-quan-ngu-hanh-son-da-nang",
    "https://homedy.com/cho-thue-nha-dat-quan-lien-chieu-da-nang",
    "https://homedy.com/cho-thue-nha-dat-quan-thanh-khe-da-nang",
    "https://homedy.com/cho-thue-nha-dat-quan-cam-le-da-nang",
    # Phòng trọ & nhà nguyên căn chính chủ Đà Nẵng (tổng + từng quận)
    "https://phongtro123.com/tinh-thanh/da-nang",
    "https://phongtro123.com/tinh-thanh/da-nang/quan-hai-chau",
    "https://phongtro123.com/tinh-thanh/da-nang/quan-thanh-khe",
    "https://phongtro123.com/tinh-thanh/da-nang/quan-son-tra",
    "https://phongtro123.com/tinh-thanh/da-nang/quan-ngu-hanh-son",
    "https://phongtro123.com/tinh-thanh/da-nang/quan-lien-chieu",
    "https://phongtro123.com/tinh-thanh/da-nang/quan-cam-le",
    "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang",
    "https://phongtro123.com/tim-nguoi-o-ghep-da-nang",
    "https://tromoi.com/phong-tro-tai-da-nang",
    "https://tromoi.com/phong-tro-tai-quan-hai-chau-da-nang",
    "https://tromoi.com/phong-tro-tai-quan-thanh-khe-da-nang",
    "https://tromoi.com/phong-tro-tai-quan-son-tra-da-nang",
    "https://tromoi.com/phong-tro-tai-quan-ngu-hanh-son-da-nang",
    "https://tromoi.com/phong-tro-tai-quan-lien-chieu-da-nang",
    "https://tromoi.com/phong-tro-tai-quan-cam-le-da-nang",
    "https://tromoi.com/nha-nguyen-can-tai-da-nang",
    "https://tromoi.com/can-ho-tai-da-nang",
    "https://thuephongtro.com/cho-thue-phong-tro-da-nang",
    "https://thuephongtro.com/cho-thue-can-ho-da-nang",
]

DEFAULT_WEB_DORKS = [
    '"Đà Nẵng" "cần tìm xe ghép" "09" -nha-khoa -tham-my',
    '"Đà Nẵng" "tìm xe ghép" "09" -nha-khoa -tham-my',
    '"Đà Nẵng" "cần 1 ghế" "09" -nha-khoa -tham-my',
    '"Đà Nẵng" "xin review" "nail" "09" -nha-khoa -tham-my',
    '"Đà Nẵng" "cần làm nail" "09" -nha-khoa -tham-my',
    '"Đà Nẵng" "chính chủ bán nhà" "09" -nha-khoa',
    '"Đà Nẵng" "chính chủ bán đất" "09" -nha-khoa',
    '"Đà Nẵng" "cần mua nhà" "09" -nha-khoa',
    '"Đà Nẵng" "cần mua đất" "09" -nha-khoa',
    '"Đà Nẵng" "thanh lý" "zalo" "09" -nha-khoa',
    '"Đà Nẵng" "pass lại" "09" -nha-khoa',
    '"Đà Nẵng" "bán xe chính chủ" "09" -nha-khoa',
    '"Đà Nẵng" "tìm phòng trọ" "09" -nha-khoa',
    'site:alonhadat.com.vn "Đà Nẵng" "chính chủ" "09"',
    'site:bds123.vn "Đà Nẵng" "chính chủ" "09"',
    'site:guland.vn "Đà Nẵng" "09"',
]


def load_crawler_sources() -> dict:
    defaults = {
        "fb_groups": list(DEFAULT_FB_GROUPS),
        "fb_cookie": os.getenv("FB_COOKIE", "").strip(),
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
