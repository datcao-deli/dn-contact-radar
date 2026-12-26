import html as html_lib
import json
import os
import random
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

try:
    from ddgs import DDGS
    HAS_DDGS = True
except ImportError:
    HAS_DDGS = False

import config
import database
from crawler_service import is_scan_budget_exhausted
from utils import (
    PHONE_RE,
    clean_author_candidate,
    clean_unicode_text,
    create_http_client,
    detect_district,
    extract_danang_phones_from_text,
    has_danang_signal,
    has_other_city_signal,
    is_company_contact,
    is_dental_contact,
    scrape_osm_danang,
)

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

IS_RENDER = bool(os.getenv("RENDER"))
WEB_SHARD_WORKERS = max(2, int(os.getenv("WEB_WORKERS", "4" if IS_RENDER else "12")))
WEB_DETAIL_WORKERS = max(2, int(os.getenv("WEB_DETAIL_WORKERS", "3" if IS_RENDER else "5")))
MAX_PER_DOMAIN_WORKERS = max(1, int(os.getenv("WEB_PER_DOMAIN_WORKERS", "2" if IS_RENDER else "3")))
BACKEND_API_URL = os.getenv(
    "BACKEND_API_URL",
    f"http://127.0.0.1:{config.PORT}/api/crawler/posts",
)

FALLBACK_OLD_TS = "2000-01-01 00:00:00"
PT123_EXCLUDED_PHONES = {"0909316890"}
MOGI_EXCLUDED_PHONES = {"02873001234", "0909316890"}
IBDS_EXCLUDED_PHONES = {"0909090090", "0909911911"}
MEEYLAND_EXCLUDED_PHONES = {"0869092929", "02499992999"}
BDS123_EXCLUDED_PHONES = {"0839202123", "0903642123", "0909316890"}
TROMOI_EXCLUDED_PHONES = {"0332661579", "0385286189"}
THUEPHONGTRO_EXCLUDED_PHONES = {"0938346879", "0909316890"}
ALONHADAT_EXCLUDED_PHONES = {"0857001001", "0857002002", "0762003003", "02543890425"}
GULAND_EXCLUDED_PHONES = {"0985771133", "0937599768"}
RONGBAY_EXCLUDED_PHONES = {"0936194226", "02473095555"}
OTO_EXCLUDED_PHONES = {"0904573739"}
CAFELAND_EXCLUDED_PHONES = {"0942825711"}
BATDONGSANVN_EXCLUDED_PHONES = {"0767875999", "0996161511", "0987901827"}
HOMEDY_EXCLUDED_PHONES = {"0768283968", "0932682687"}
NHADAT247_EXCLUDED_PHONES = {"0901415247", "0902679639"}
RAOVAT321_EXCLUDED_PHONES = {"0898157809", "0370006105"}


def _safe_date_str(y: int, mo: int, d: int, hh: int = 0, mm: int = 0) -> str:
    if mo > 12 and d <= 12:
        d, mo = mo, d
    try:
        return datetime(y, mo, d, hh, mm).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""


def parse_phongtro123_datetime(raw_text: str) -> str:
    """Chuẩn hóa chuỗi ngày đăng / cập nhật trên các trang rao vặt thành YYYY-MM-DD HH:MM:SS."""
    txt = re.sub(r"\s+", " ", (raw_text or "")).strip()
    if not txt:
        return ""
    low = txt.lower()

    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?", txt)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        hh = int(m_iso.group(4) or 0)
        mm = int(m_iso.group(5) or 0)
        return _safe_date_str(y, mo, d, hh, mm)

    now = datetime.now()
    if "vừa xong" in low or "mới đăng" in low:
        return now.strftime("%Y-%m-%d %H:%M:%S")
    m_rel = re.search(r"(\d+)\s*(phút|giờ|tiếng|ngày|tuần|tháng)\s*trước", low)
    if m_rel:
        val = int(m_rel.group(1))
        unit = m_rel.group(2)
        if unit == "phút":
            dt = now - timedelta(minutes=val)
        elif unit in ("giờ", "tiếng"):
            dt = now - timedelta(hours=val)
        elif unit == "ngày":
            dt = now - timedelta(days=val)
        elif unit == "tuần":
            dt = now - timedelta(weeks=val)
        else:
            dt = now - timedelta(days=30 * val)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    m_dmy_hm = re.search(r"(\d{1,2}):(\d{2})[, ]+\s*(\d{1,2})[-/](\d{1,2})[-/](\d{4})", txt)
    if m_dmy_hm:
        hh, mm, d, mo, y = map(int, m_dmy_hm.groups())
        res = _safe_date_str(y, mo, d, hh, mm)
        if res:
            return res

    m_dmy_hm2 = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})[, ]+\s*(\d{1,2}):(\d{2})", txt)
    if m_dmy_hm2:
        d, mo, y, hh, mm = map(int, m_dmy_hm2.groups())
        res = _safe_date_str(y, mo, d, hh, mm)
        if res:
            return res

    m_dmy = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", txt)
    if m_dmy:
        d, mo, y = map(int, m_dmy.groups())
        res = _safe_date_str(y, mo, d, 0, 0)
        if res:
            return res

    m_dmy2 = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{2})\b", txt)
    if m_dmy2:
        d, mo, y2 = map(int, m_dmy2.groups())
        res = _safe_date_str(2000 + y2, mo, d, 0, 0)
        if res:
            return res

    return ""


def parse_phongtro123_detail(html_str: str, detail_url: str) -> Tuple[str, str, str, List[str], str]:
    """Trích xuất (tên người đăng, địa chỉ Đà Nẵng, mô tả ngắn, danh sách SĐT, thời gian đăng) từ PhongTro123."""
    soup = BeautifulSoup(html_str, "html.parser")
    name = ""
    address = ""
    desc = ""
    phones: List[str] = []
    published_at = ""

    # 1. Lấy từ JSON-LD schema (có đầy đủ telephone & streetAddress cho cả tin thường lẫn VIP)
    for sc in soup.select('script[type="application/ld+json"]'):
        try:
            obj = json.loads(sc.string or "{}")
        except Exception:
            continue
        items = obj if isinstance(obj, list) else [obj]
        for item in items:
            if not isinstance(item, dict):
                continue
            tel = str(item.get("telephone") or "").strip()
            digits = re.sub(r"\D+", "", tel)
            if digits and digits not in PT123_EXCLUDED_PHONES and tel not in phones:
                phones.append(tel)
            addr_obj = item.get("address")
            if isinstance(addr_obj, dict) and addr_obj.get("streetAddress") and not address:
                address = str(addr_obj["streetAddress"]).strip()

    # 2. Lấy thêm từ thẻ tel: của khung tác giả (tin VIP)
    for tel in soup.select('a[href^="tel:"]'):
        raw_p = tel.get("href", "")[4:].strip()
        if not raw_p:
            continue
        digits = re.sub(r"\D+", "", raw_p)
        if digits in PT123_EXCLUDED_PHONES:
            continue
        box = tel.find_parent("div")
        parent_txt = box.parent.get_text(" | ", strip=True) if (box and box.parent) else ""
        if "nhắn zalo" in parent_txt.lower() or "tin đăng" in parent_txt.lower() or "tham gia từ" in parent_txt.lower():
            if raw_p not in phones:
                phones.append(raw_p)
            if not name and parent_txt:
                txt_parts = [p.strip() for p in parent_txt.split("|")]
                for cand in txt_parts[:3]:
                    c_low = cand.lower()
                    if (
                        cand
                        and not re.search(r"^(?:0|\+?84|\d)", cand)
                        and len(cand) <= 45
                        and not any(bad in c_low for bad in ("tham gia", "tin đăng", "đang hoạt động", "nhắn zalo", "xem số"))
                    ):
                        name = cand
                        break

    # 3. Lấy tên tác giả trên khung 'Tham gia từ' kể cả khi tin thường ẩn nút tel:
    if not name:
        for t_node in soup.find_all(string=re.compile(r"Tham gia từ")):
            box = t_node.find_parent("div")
            if box and box.parent:
                txt_parts = [p.strip() for p in box.parent.get_text(" | ", strip=True).split("|")]
                for cand in txt_parts[:3]:
                    c_low = cand.lower()
                    if (
                        cand
                        and not re.search(r"^(?:0|\+?84|\d)", cand)
                        and len(cand) <= 45
                        and not any(bad in c_low for bad in ("tham gia", "tin đăng", "đang hoạt động", "nhắn zalo", "xem số"))
                    ):
                        name = cand
                        break
                if name:
                    break

    for t_el in soup.find_all("time"):
        cand = (
            parse_phongtro123_datetime(t_el.get("datetime") or "")
            or parse_phongtro123_datetime(t_el.get("title") or "")
            or parse_phongtro123_datetime(t_el.get_text(" ", strip=True))
        )
        if cand:
            published_at = cand
            break

    posted_fallback = ""
    for tr in soup.select("tr"):
        tds = tr.find_all(["td", "th"])
        if len(tds) < 2:
            continue
        label = tds[0].get_text(strip=True).lower()
        val_txt = re.sub(r"\s+", " ", tds[1].get_text(" ", strip=True)).strip()
        if "địa chỉ" in label and not address:
            address = val_txt
        elif "cập nhật" in label and not published_at:
            published_at = parse_phongtro123_datetime(val_txt)
        elif "ngày đăng" in label and not posted_fallback:
            posted_fallback = parse_phongtro123_datetime(val_txt)

    if not published_at:
        published_at = posted_fallback

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    if not address:
        address = title
    address = re.sub(r"\s*Xem bản đồ lớn.*$", "", address, flags=re.IGNORECASE).strip(" ,.-")

    for h2 in soup.find_all(["h2", "h3"]):
        if "thông tin mô tả" in h2.get_text(strip=True).lower() and h2.parent:
            desc = h2.parent.get_text("\n", strip=True)[:800]
            break

    return (
        clean_unicode_text(name),
        clean_unicode_text(address),
        clean_unicode_text(f"{title}\n{desc}"),
        phones,
        published_at,
    )


def parse_tromoi_detail(html_str: str) -> Tuple[str, str, str, List[str], str]:
    soup = BeautifulSoup(html_str, "html.parser")
    name = ""
    address = ""
    phones: List[str] = []
    published_at = ""

    for tel in soup.select('a[href^="tel:"]'):
        raw_p = tel.get("href", "")[4:].strip()
        digits = re.sub(r"\D+", "", raw_p)
        if not digits or digits in TROMOI_EXCLUDED_PHONES:
            continue
        box = tel.find_parent(["div", "section"])
        ctx = (box.parent.get_text(" | ", strip=True) if (box and box.parent) else "").lower()
        if any(skip in ctx for skip in ("nhân viên hỗ trợ", "vp huế", "vp hcm", "hotline")):
            continue
        if raw_p not in phones:
            phones.append(raw_p)

    for el in soup.find_all(string=re.compile(r"Chủ trọ:")):
        p = el.find_parent(["div", "li", "p", "tr"])
        if p:
            txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
            cand = re.sub(r"^.*?Chủ trọ:\s*", "", txt, flags=re.I).strip()
            if cand and len(cand) <= 50:
                name = cand
                break

    for el in soup.find_all(string=re.compile(r"Ngày đăng:")):
        p = el.find_parent(["div", "li", "p", "tr"])
        if p:
            published_at = parse_phongtro123_datetime(p.get_text(" ", strip=True))
            if published_at:
                break

    for el in soup.find_all(string=re.compile(r"Đà Nẵng", re.I)):
        p = el.find_parent(["div", "p", "span", "li"])
        if p:
            t = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
            if 10 < len(t) <= 130 and any(w in t.lower() for w in ("đường", "phường", "quận")):
                address = t
                break

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    if not address:
        address = title
    return clean_unicode_text(name), clean_unicode_text(address), clean_unicode_text(title), phones, published_at


def parse_thuephongtro_detail(html_str: str) -> Tuple[str, str, str, List[str], str]:
    soup = BeautifulSoup(html_str, "html.parser")
    phones: List[str] = []
    address = ""
    published_at = ""

    for tel in soup.select('a[href^="tel:"]'):
        raw_p = tel.get("href", "")[4:].strip()
        digits = re.sub(r"\D+", "", raw_p)
        if not digits or digits in THUEPHONGTRO_EXCLUDED_PHONES:
            continue
        if raw_p not in phones:
            phones.append(raw_p)

    addr_el = soup.select_one(".post-address")
    if addr_el:
        address = re.sub(r"^Địa chỉ:\s*", "", addr_el.get_text(" ", strip=True), flags=re.I)
        address = re.sub(r"\s*Xem bản đồ.*$", "", address, flags=re.I).strip()

    for t_el in soup.find_all(["time", "span", "div"]):
        txt = t_el.get_text(" ", strip=True)
        if len(txt) < 60 and re.search(r"(?:ngày|cập nhật|\d{1,2}/\d{1,2}/\d{4}|\d+\s*(?:giờ|ngày)\s*trước)", txt, re.I):
            cand = parse_phongtro123_datetime(t_el.get("datetime") or txt)
            if cand:
                published_at = cand
                break

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    desc_el = soup.select_one(".post-main-content, .content, #post-content")
    desc = desc_el.get_text("\n", strip=True)[:700] if desc_el else ""
    return "", clean_unicode_text(address or title), clean_unicode_text(f"{title}\n{desc}"), phones, published_at


def parse_alonhadat_detail(html_str: str) -> Tuple[str, str, str, List[str], str]:
    soup = BeautifulSoup(html_str, "html.parser")
    name = ""
    address = ""
    phones: List[str] = []
    published_at = ""

    cbox = soup.select_one(".contact-info")
    if cbox:
        name_el = cbox.select_one(".name")
        if name_el:
            name = name_el.get_text(" ", strip=True)
        for tel in cbox.select('a[href^="tel:"]'):
            raw_p = tel.get("href", "")[4:].strip()
            digits = re.sub(r"\D+", "", raw_p)
            if digits and digits not in ALONHADAT_EXCLUDED_PHONES and raw_p not in phones:
                phones.append(raw_p)
        if not phones:
            for m in PHONE_RE.findall(cbox.get_text(" ", strip=True)):
                digits = re.sub(r"\D+", "", m)
                if digits and digits not in ALONHADAT_EXCLUDED_PHONES and m not in phones:
                    phones.append(m)

    addr_el = soup.select_one(".address .value, .address")
    if addr_el:
        address = re.sub(r"^Địa chỉ(?:\s*tài\s*sản)?\s*[:\-]?\s*", "", addr_el.get_text(" ", strip=True), flags=re.I).strip()

    date_el = soup.select_one(".date, .post-date")
    if date_el:
        published_at = parse_phongtro123_datetime(date_el.get_text(" ", strip=True))

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    desc_el = soup.select_one(".detail, .text-content")
    desc = desc_el.get_text("\n", strip=True)[:600] if desc_el else ""
    return clean_unicode_text(name), clean_unicode_text(address or title), clean_unicode_text(f"{title}\n{desc}"), phones, published_at


def parse_rongbay_detail(html_str: str) -> Tuple[str, str, str, List[str], str]:
    soup = BeautifulSoup(html_str, "html.parser")
    name = ""
    address = ""
    phones: List[str] = []
    published_at = ""

    # 1. Lấy chính xác từ biến dữ liệu tin đăng trên trang (ổn định kể cả khi HTML có thẻ lỗi)
    m_city = re.search(r"var\s+city_name\s*=\s*['\"]([^'\"]+)['\"]", html_str)
    city_name = clean_unicode_text(m_city.group(1)).strip() if m_city else ""
    if city_name and "đà nẵng" not in city_name.lower():
        return "", "", "", [], ""

    for pat in (
        r"var\s+(?:row_ad_username|ad_username)\s*=\s*['\"]([^'\"]{1,60})['\"]",
        r'class="[^"]*chat_shop[^"]*"[^>]*data-name="([^"]{1,60})"',
    ):
        m_name = re.search(pat, html_str)
        if m_name:
            name = re.sub(r"\s+", " ", m_name.group(1)).strip()[:50]
            break

    if not name:
        name_el = soup.select_one(".name_store, .name_user, .user_name, .name_contact")
        if name_el:
            name = re.sub(r"\s+", " ", name_el.get_text(" ", strip=True))[:50]

    seen_digits = set()
    for pat in (
        r"var\s+(?:ad_mobile|ad_user_mobile|row_ad_mobile)\s*=\s*['\"]([^'\"]+)['\"]",
    ):
        for raw_m in re.findall(pat, html_str):
            for m in PHONE_RE.findall(raw_m):
                digits = re.sub(r"\D+", "", m)
                if digits and digits not in RONGBAY_EXCLUDED_PHONES and digits not in seen_digits:
                    seen_digits.add(digits)
                    phones.append(m)

    for sel in ("#mobile_show", ".call_user", ".show_mobile", ".phone_contact"):
        for el in soup.select(sel):
            for m in PHONE_RE.findall(el.get_text(" ", strip=True)):
                digits = re.sub(r"\D+", "", m)
                if digits and digits not in RONGBAY_EXCLUDED_PHONES and digits not in seen_digits:
                    seen_digits.add(digits)
                    phones.append(m)

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    title = re.sub(r"\s*\|\s*Rongbay.*$", "", title, flags=re.I).strip()

    desc_el = soup.select_one(".info_text, .content_detail, #content_detail")
    desc = desc_el.get_text("\n", strip=True)[:700] if desc_el else ""

    if not phones and desc:
        for m in PHONE_RE.findall(desc):
            digits = re.sub(r"\D+", "", m)
            if digits and digits not in RONGBAY_EXCLUDED_PHONES and digits not in seen_digits:
                seen_digits.add(digits)
                phones.append(m)

    date_el = soup.select_one(".date, .time_up, .note_time")
    if date_el:
        published_at = parse_phongtro123_datetime(date_el.get_text(" ", strip=True))

    dist = detect_district(f"{title}\n{desc}")
    address = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else title[:95]
    return clean_unicode_text(name), clean_unicode_text(address), clean_unicode_text(f"{title}\n{desc}"), phones, published_at


def parse_oto_detail(html_str: str) -> Tuple[str, str, str, List[str], str]:
    soup = BeautifulSoup(html_str, "html.parser")
    name = ""
    address = ""
    phones: List[str] = []
    published_at = ""

    box = soup.select_one(".box-info-salon")
    if box:
        name_el = box.select_one("h3.name, a.name")
        if name_el:
            name = re.sub(r"\s+", " ", name_el.get_text(" ", strip=True))[:50]
        loc_el = box.select_one(".location")
        if loc_el:
            address = re.sub(r"\s+", " ", loc_el.get_text(" ", strip=True)).strip(" ,.-")

    seen_digits = set()
    for pat in (
        r'data-phone=["\'](0\d{9})["\'][^>]{0,120}viewMobile',
        r'onclick=["\']viewMobile[^"\']*["\'][^>]{0,120}data-phone=["\'](0\d{9})["\']',
        r'href=["\']https?://zalo\.me/(0\d{9})["\']',
        r'Thông tin chi tiết vui lòng liên hệ:.*?SĐT:\s*(0[\d\.\-\s]{8,11})',
    ):
        for raw_m in re.findall(pat, html_str, flags=re.IGNORECASE | re.DOTALL):
            for m in PHONE_RE.findall(raw_m):
                digits = re.sub(r"\D+", "", m)
                if digits and digits not in OTO_EXCLUDED_PHONES and digits not in seen_digits:
                    seen_digits.add(digits)
                    phones.append(m)
        if phones:
            break

    if not phones:
        for el in soup.select(".box-contact [data-phone], .box-info-salon [data-phone]"):
            raw_p = (el.get("data-phone") or "").strip()
            digits = re.sub(r"\D+", "", raw_p)
            if digits and digits not in OTO_EXCLUDED_PHONES and digits not in seen_digits:
                seen_digits.add(digits)
                phones.append(raw_p)

    if not phones:
        contact_box = soup.select_one(".box-contact")
        if contact_box:
            for m in PHONE_RE.findall(contact_box.get_text(" ", strip=True)):
                digits = re.sub(r"\D+", "", m)
                if digits and digits not in OTO_EXCLUDED_PHONES and digits not in seen_digits:
                    seen_digits.add(digits)
                    phones.append(m)

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    title = re.sub(r"\s*\|\s*Oto\.com\.vn.*$", "", title, flags=re.I).strip()
    info_el = soup.select_one(".box-info-detail")
    info_txt = re.sub(r"\s+", " ", info_el.get_text(" ", strip=True))[:350] if info_el else ""
    return (
        clean_unicode_text(name),
        clean_unicode_text(address or "Đà Nẵng"),
        clean_unicode_text(f"{title}\n{info_txt}"),
        phones,
        published_at,
    )


class WebAndOSMPhoneCrawler:
    def __init__(self):
        self._tls = threading.local()
        self._seen_lock = threading.Lock()
        self._domain_sem_lock = threading.Lock()
        self._domain_sems: Dict[str, threading.Semaphore] = {}
        self._root_yield: Dict[str, int] = {}
        self._root_page_cursor = self._load_cursors()

    @property
    def client(self):
        cli = getattr(self._tls, "http_client", None)
        if cli is None:
            cli = create_http_client(timeout=15, cookie_store=False)
            self._tls.http_client = cli
        return cli

    @property
    def api_session(self) -> requests.Session:
        sess = getattr(self._tls, "api_session", None)
        if sess is None:
            sess = requests.Session()
            self._tls.api_session = sess
        return sess

    def _get_domain_sem(self, url: str) -> threading.Semaphore:
        host = (urllib.parse.urlparse(url).netloc or "default").lower()
        with self._domain_sem_lock:
            sem = self._domain_sems.get(host)
            if sem is None:
                limit = 1 if "alonhadat.com.vn" in host else MAX_PER_DOMAIN_WORKERS
                sem = threading.Semaphore(limit)
                self._domain_sems[host] = sem
            return sem

    def _load_cursors(self) -> dict:
        merged: dict = {}
        if os.path.exists(config.WEB_CURSORS_FILE):
            try:
                with open(config.WEB_CURSORS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for k, v in data.items():
                        try:
                            merged[k] = max(1, int(v))
                        except Exception:
                            pass
            except Exception:
                pass
        try:
            db_cursors = database.get_web_cursors()
            for k, v in db_cursors.items():
                merged[k] = max(int(merged.get(k, 1)), int(v))
        except Exception:
            pass
        return merged

    def _save_cursors(self) -> None:
        try:
            with open(config.WEB_CURSORS_FILE, "w", encoding="utf-8") as f:
                json.dump(self._root_page_cursor, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _get_cursor(self, root: str) -> int:
        with config.db_lock:
            return max(1, int(self._root_page_cursor.get(root, 1)))

    def _set_cursor(self, root: str, page: int) -> None:
        safe_page = max(1, int(page))
        database.set_web_cursor(root, safe_page)
        with config.db_lock:
            self._root_page_cursor[root] = safe_page
            self._save_cursors()

    def gui_bai_viet_ve_backend(
        self,
        text: str,
        nguon: str,
        source_ref: str,
        post_url: str,
        author: str,
        thoi_gian_tao: str = "",
    ) -> dict:
        payload = {
            "noi_dung_tho": text,
            "nguon": nguon,
            "source_ref": source_ref,
            "post_url": post_url,
            "author": author,
            "thoi_gian_tao": thoi_gian_tao or FALLBACK_OLD_TS,
            "only_danang": True,
        }
        try:
            r = self.api_session.post(
                BACKEND_API_URL,
                json=payload,
                headers={"X-Crawler-Token": config.get_internal_crawler_token()},
                timeout=15,
            )
            if r.status_code == 200:
                return r.json()
            print(f"⚠️ Backend Web trả HTTP {r.status_code} ({BACKEND_API_URL}): {r.text[:160]}")
            return {"added_phones": 0}
        except Exception as e:
            print(f"⚠️ Lỗi gửi dữ liệu Web về Backend: {e}")
            return {"added_phones": 0}

    def _submit_web_contact(
        self,
        text_blob: str,
        addr: str,
        durl: str,
        name: str,
        published_at: str,
        source_label: str,
        label: str,
    ) -> int:
        clean_name = clean_author_candidate(name)
        phones = extract_danang_phones_from_text(
            text=text_blob,
            source_label=source_label,
            source_url=durl,
            author=clean_name,
            context_hint=addr,
            only_danang=True,
            only_personal=True,
        )
        if not phones:
            return 0
        res = self.gui_bai_viet_ve_backend(
            text=text_blob,
            nguon="web",
            source_ref=addr,
            post_url=durl,
            author=clean_name,
            thoi_gian_tao=published_at or FALLBACK_OLD_TS,
        )
        added = int(res.get("added_phones", 0))
        if added > 0:
            nums = ", ".join(x["phone"] for x in phones)
            print(f"  ✅ {label} +{added} SĐT ({nums}) | {phones[0]['author']} | {addr[:55]}")
        return added

    def _process_phongtro123_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_phongtro123_detail(resp.text, durl)
        if has_other_city_signal(f"{addr}\n{name}\n{desc[:400]}"):
            return 0
        clean_desc = desc.replace("0909316890", "").replace("0909 316 890", "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(raw_phones) if raw_phones else ""
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Cá nhân (Phòng trọ ĐN)", label)

    def _process_bds123_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_phongtro123_detail(resp.text, durl)
        if not self._is_verified_danang_listing(durl, "", desc, name, addr):
            return 0
        filtered_phones = [p for p in raw_phones if re.sub(r"\D+", "", p) not in BDS123_EXCLUDED_PHONES]
        clean_desc = desc
        for ex in BDS123_EXCLUDED_PHONES:
            clean_desc = clean_desc.replace(ex, "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(filtered_phones) if filtered_phones else ""
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "BĐS Đà Nẵng (BDS123)", label)

    def _process_alonhadat_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_alonhadat_detail(resp.text)
        if not raw_phones or not self._is_verified_danang_listing(durl, "", desc, name, addr):
            return 0
        clean_desc = desc
        for ex in ALONHADAT_EXCLUDED_PHONES:
            clean_desc = clean_desc.replace(ex, "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(raw_phones)
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "BĐS Đà Nẵng (Alonhadat)", label)

    def _process_rongbay_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_rongbay_detail(resp.text)
        if not raw_phones or is_dental_contact(desc, desc, name, durl):
            return 0
        # Loại bỏ các tin rao tỉnh khác đăng chéo mục Đà Nẵng (vd: Điện Bàn, Quảng Nam, TP.HCM, Hà Nội...)
        if has_other_city_signal(f"{addr}\n{name}\n{desc[:500]}"):
            return 0
        clean_desc = desc
        for ex in RONGBAY_EXCLUDED_PHONES:
            clean_desc = clean_desc.replace(ex, "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(raw_phones)
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Rao vặt cá nhân (RongBay ĐN)", label)

    def _process_oto_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_oto_detail(resp.text)
        if not raw_phones:
            return 0
        if has_other_city_signal(f"{addr}\n{name}\n{desc[:400]}"):
            return 0
        clean_desc = desc
        for ex in OTO_EXCLUDED_PHONES:
            clean_desc = clean_desc.replace(ex, "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(raw_phones)
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Xe cá nhân ĐN (Oto.com.vn)", label)

    def _process_tromoi_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, title, raw_phones, published_at = parse_tromoi_detail(resp.text)
        if not raw_phones or has_other_city_signal(f"{addr}\n{name}\n{title}"):
            return 0
        text_blob = f"Đà Nẵng\n{title}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Cá nhân (Trọ Mới ĐN)", label)

    def _process_thuephongtro_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_thuephongtro_detail(resp.text)
        if has_other_city_signal(f"{addr}\n{name}\n{desc[:400]}"):
            return 0
        clean_desc = desc.replace("0938346879", "").replace("0909316890", "")
        phone_line = f"\nLiên hệ: " + " / ".join(raw_phones) if raw_phones else ""
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Cá nhân (Thuê Phòng Trọ ĐN)", label)

    def _is_verified_danang_listing(self, durl: str, title: str, desc: str, name: str, page_addr: str = "") -> bool:
        url_low = (durl or "").lower()
        if any(bad in url_low for bad in ("nha-xuong", "kho-xuong", "van-phong", "bat-dong-san-khac", "nha-kho")):
            return False
        check_scope = f"{durl}\n{title}\n{page_addr}\n{name}"
        if has_other_city_signal(check_scope) or has_other_city_signal(desc[:400]):
            return False
        return bool(has_danang_signal(f"{durl} {title} {page_addr} {desc}"))

    def _process_cafeland_detail_url(self, durl: str, label: str = "") -> int:
        if "/moi-gioi/" in durl:
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        name_el = soup.select_one(".profile-name, .contact-name, .author-name")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        addr_el = soup.select_one(".infor-data, .location, .breadcrumb, .reals-location")
        page_addr = clean_unicode_text(addr_el.get_text(" ", strip=True)[:250]) if addr_el else ""
        desc_el = soup.select_one(".reals-description, .description, .detail-content, article")
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:800]) if desc_el else clean_unicode_text(title)
        if not self._is_verified_danang_listing(durl, title, desc, name, page_addr):
            return 0
        raw_sources = re.findall(r"zalo\.me/(0\d{9})", resp.text)
        raw_sources.extend(PHONE_RE.findall(desc))
        seen = set()
        raw_phones = []
        for m in raw_sources:
            d = re.sub(r"\D+", "", m)
            if d.startswith("84") and len(d) == 11:
                d = "0" + d[2:]
            if d and len(d) == 10 and d not in CAFELAND_EXCLUDED_PHONES and d not in seen:
                seen.add(d)
                raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{title}\n{page_addr}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, FALLBACK_OLD_TS, "BĐS Đà Nẵng (CafeLand)", label)

    def _process_batdongsanvn_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        name_el = soup.select_one(".name, .author-name, .contact-name")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        addr_el = soup.select_one(".breadcrumb, .location, .address")
        page_addr = clean_unicode_text(addr_el.get_text(" ", strip=True)[:250]) if addr_el else ""
        desc_el = soup.select_one(".body, .content, .description, article")
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:800]) if desc_el else clean_unicode_text(title)
        if not self._is_verified_danang_listing(durl, title, desc, name, page_addr):
            return 0
        raw_sources = re.findall(r'data-show=["\']([^"\']+)["\']', resp.text)
        raw_sources.extend(PHONE_RE.findall(desc))
        seen = set()
        raw_phones = []
        for chunk in raw_sources:
            for m in PHONE_RE.findall(chunk):
                d = re.sub(r"\D+", "", m)
                if d.startswith("84") and len(d) == 11:
                    d = "0" + d[2:]
                if d and len(d) == 10 and d not in BATDONGSANVN_EXCLUDED_PHONES and d not in seen:
                    seen.add(d)
                    raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{title}\n{page_addr}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, FALLBACK_OLD_TS, "BĐS Đà Nẵng (Batdongsan.vn)", label)

    def _process_homedy_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        name_el = soup.select_one(".agency .name, .contact .name, .agency-info .name")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        addr_el = soup.select_one(".address, .breadcrumb, .product-detail-address")
        page_addr = clean_unicode_text(addr_el.get_text(" ", strip=True)[:250]) if addr_el else ""
        desc_el = soup.select_one(".description, .product-detail-description, .content, article")
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:800]) if desc_el else clean_unicode_text(title)
        if not self._is_verified_danang_listing(durl, title, desc, name, page_addr):
            return 0
        raw_sources = re.findall(r'data-mobile=["\']([^"\']+)["\']', resp.text)
        raw_sources.extend(PHONE_RE.findall(desc))
        seen = set()
        raw_phones = []
        for chunk in raw_sources:
            for m in PHONE_RE.findall(chunk):
                d = re.sub(r"\D+", "", m)
                if d.startswith("84") and len(d) == 11:
                    d = "0" + d[2:]
                if d and len(d) == 10 and d not in HOMEDY_EXCLUDED_PHONES and d not in seen:
                    seen.add(d)
                    raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{title}\n{page_addr}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, FALLBACK_OLD_TS, "BĐS Đà Nẵng (Homedy)", label)

    def _process_mogi_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        h1 = soup.select_one("h1.title, .title h1, h1")
        h1_txt = clean_unicode_text(h1.get_text(" ", strip=True)) if h1 else ""
        title_tag = soup.title.string.strip() if soup.title and soup.title.string else ""
        title = h1_txt or title_tag
        name_el = soup.select_one(".agent-name a, .agent-name, .agent-info .name")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        addr_el = soup.select_one(".address, .property-address, .breadcrumb")
        page_addr = clean_unicode_text(addr_el.get_text(" ", strip=True)[:250]) if addr_el else ""
        desc_el = soup.select_one(".info-content-body, .property-info, .info-content")
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:800]) if desc_el else clean_unicode_text(title)
        if not self._is_verified_danang_listing(durl, f"{title} {title_tag}", desc, name, page_addr):
            return 0
        published_at = ""
        for attr_box in soup.select(".info-attr"):
            txt_a = attr_box.get_text(" ", strip=True)
            if "ngày đăng" in txt_a.lower():
                published_at = parse_phongtro123_datetime(txt_a)
                if published_at:
                    break
        raw_sources = re.findall(r"PhoneFormat\(\s*['\"](\d{9,11})['\"]\s*\)", resp.text)
        for a in soup.select('.agent-contact a[href^="tel:"], .agent-info a[href^="tel:"], .agent-widget a[href^="tel:"]'):
            raw_sources.append(a.get("href", ""))
        raw_sources.extend(PHONE_RE.findall(desc))
        if not raw_sources:
            raw_sources.extend(re.findall(r'href=["\']tel:(\+?\d[\d\s.\-]{8,14})["\']', resp.text))
        seen = set()
        raw_phones = []
        for chunk in raw_sources:
            for m in PHONE_RE.findall(chunk) or [chunk]:
                d = re.sub(r"\D+", "", m)
                if d.startswith("84") and len(d) == 11:
                    d = "0" + d[2:]
                if d and len(d) == 10 and d.startswith("0") and d not in MOGI_EXCLUDED_PHONES and d not in seen:
                    seen.add(d)
                    raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{durl.replace('-', ' ')}\n{title}\n{page_addr}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, published_at or FALLBACK_OLD_TS, "BĐS Đà Nẵng (Mogi)", label)

    def _process_ibds_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        h1 = soup.select_one("h1")
        h1_txt = clean_unicode_text(h1.get_text(" ", strip=True)) if h1 else ""
        title_tag = soup.title.string.strip() if soup.title and soup.title.string else ""
        title = h1_txt or title_tag
        name_el = soup.select_one(".contact-info .name, .contact .name, .author-name")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        addr_el = soup.select_one(".address, .detail-info, .breadcrumb")
        page_addr = clean_unicode_text(addr_el.get_text(" ", strip=True)[:250]) if addr_el else ""
        desc_el = soup.select_one(".detail.text-content, .text-content, .detail-content, .content")
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:800]) if desc_el else clean_unicode_text(title)
        if not self._is_verified_danang_listing(durl, f"{title} {title_tag}", desc, name, page_addr):
            return 0
        published_at = ""
        date_el = soup.select_one(".date, .time, .detail-info")
        if date_el:
            published_at = parse_phongtro123_datetime(date_el.get_text(" ", strip=True))
        raw_sources: List[str] = []
        for a in soup.select('.contact-info a[href^="tel:"]'):
            raw_sources.append(a.get("href", "") + " " + a.get_text(" ", strip=True))
        contact_box = soup.select_one(".contact-info")
        if contact_box:
            raw_sources.extend(PHONE_RE.findall(contact_box.get_text(" ", strip=True)))
        raw_sources.extend(PHONE_RE.findall(desc))
        seen = set()
        raw_phones = []
        for chunk in raw_sources:
            for m in PHONE_RE.findall(chunk) or [chunk]:
                d = re.sub(r"\D+", "", m)
                if d.startswith("84") and len(d) == 11:
                    d = "0" + d[2:]
                if d and len(d) == 10 and d.startswith("0") and d not in IBDS_EXCLUDED_PHONES and d not in seen:
                    seen.add(d)
                    raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{durl.replace('-', ' ')}\n{title}\n{page_addr}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, published_at or FALLBACK_OLD_TS, "BĐS Đà Nẵng (i-Batdongsan)", label)

    def _process_meeyland_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        unesc = html_lib.unescape(resp.text)
        name = ""
        raw_sources: List[str] = []
        m_pair = re.search(
            r'"fullName"\s*:\s*\[0,"([^"]+)"\]\s*,\s*"phones"\s*:\s*\[1,\[\[0,"([^"]+)"\]',
            unesc,
        )
        if m_pair:
            name = clean_author_candidate(m_pair.group(1))
            raw_sources.append(m_pair.group(2))
        else:
            m_name = re.search(r'"(?:fullName|contactName)"\s*:\s*\[0,"([^"]+)"\]', unesc)
            if m_name:
                name = clean_author_candidate(m_name.group(1))
            m_ph = re.search(r'"phones"\s*:\s*\[1,\[\[0,"([^"]+)"\]', unesc) or re.search(
                r'"phoneNumber"\s*:\s*\[0,"([^"]+)"\]', unesc
            )
            if m_ph:
                raw_sources.append(m_ph.group(1))

        soup = BeautifulSoup(resp.text, "html.parser")
        h1 = soup.select_one("h1")
        h1_txt = clean_unicode_text(h1.get_text(" ", strip=True)) if h1 else ""
        title_tag = soup.title.string.strip() if soup.title and soup.title.string else ""
        title = h1_txt or title_tag
        addr_el = soup.select_one('[class*="address"], .breadcrumb, nav[aria-label*="breadcrumb"]')
        page_addr = clean_unicode_text(addr_el.get_text(" ", strip=True)[:250]) if addr_el else ""
        desc_el = soup.select_one('[class*="description"], article')
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:800]) if desc_el else clean_unicode_text(title)
        if not self._is_verified_danang_listing(durl, f"{title} {title_tag}", desc, name, page_addr):
            return 0
        raw_sources.extend(PHONE_RE.findall(desc))
        seen = set()
        raw_phones = []
        for chunk in raw_sources:
            for m in PHONE_RE.findall(chunk) or [chunk]:
                d = re.sub(r"\D+", "", m)
                if d.startswith("84") and len(d) == 11:
                    d = "0" + d[2:]
                if d and len(d) == 10 and d.startswith("0") and d not in MEEYLAND_EXCLUDED_PHONES and d not in seen:
                    seen.add(d)
                    raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{durl.replace('-', ' ')}\n{title}\n{page_addr}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, FALLBACK_OLD_TS, "BĐS Đà Nẵng (Meeyland)", label)

    def _process_nhadat247_detail_url(self, durl: str, label: str = "") -> int:
        if has_other_city_signal(durl):
            return 0
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        name_el = soup.select_one(".contact-name, .user-name, .name, .author")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        addr_el = soup.select_one(".breadcrumb, .address, .location")
        page_addr = clean_unicode_text(addr_el.get_text(" ", strip=True)[:250]) if addr_el else ""
        desc_el = soup.select_one(".detail-content, .description, .content-detail, article")
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:800]) if desc_el else clean_unicode_text(title)
        if not self._is_verified_danang_listing(durl, title, desc, name, page_addr):
            return 0
        raw_sources = re.findall(r'"Số điện thoại"\s*,\s*"value"\s*:\s*"([^"]+)"', resp.text)
        for a in soup.select('a[href^="tel:"]'):
            raw_sources.append(a.get("href", "") + " " + a.get_text(" ", strip=True))
        raw_sources.extend(PHONE_RE.findall(desc))
        seen = set()
        raw_phones = []
        for chunk in raw_sources:
            for m in PHONE_RE.findall(chunk):
                d = re.sub(r"\D+", "", m)
                if d.startswith("84") and len(d) == 11:
                    d = "0" + d[2:]
                if d and len(d) == 10 and d not in NHADAT247_EXCLUDED_PHONES and d not in seen:
                    seen.add(d)
                    raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{title}\n{page_addr}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, FALLBACK_OLD_TS, "BĐS Đà Nẵng (Nhadat247)", label)

    def _process_raovat321_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        h1 = soup.select_one("h1")
        title = clean_unicode_text(h1.get_text(" ", strip=True)) if h1 else (soup.title.string.strip() if soup.title and soup.title.string else "")
        for tag in soup.select("script, style, nav, header, footer"):
            tag.decompose()
        body_text = clean_unicode_text(soup.get_text("\n", strip=True)[:1500])
        name_el = soup.select_one(".author, .user-name, .contact-name")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        seen = set()
        raw_phones = []
        for m in PHONE_RE.findall(body_text):
            d = re.sub(r"\D+", "", m)
            if d.startswith("84") and len(d) == 11:
                d = "0" + d[2:]
            if d and len(d) == 10 and d not in RAOVAT321_EXCLUDED_PHONES and d not in seen:
                seen.add(d)
                raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{title}\n{body_text}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{body_text[:700]}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, FALLBACK_OLD_TS, "Rao vặt Đà Nẵng (Raovat321)", label)

    def _process_bonbanh_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        name_el = soup.select_one(".cname, .contact-txt .cname")
        name = clean_author_candidate(name_el.get_text(" ", strip=True)) if name_el else ""
        desc_el = soup.select_one(".des_txt, .car_des, .box_car_detail")
        desc = clean_unicode_text(desc_el.get_text("\n", strip=True)[:700]) if desc_el else clean_unicode_text(title)
        raw_sources = re.findall(r'data-idx\d+=["\']([^"\']+)["\']', resp.text)
        raw_sources.extend(PHONE_RE.findall(desc))
        seen = set()
        raw_phones = []
        for chunk in raw_sources:
            for m in PHONE_RE.findall(chunk):
                d = re.sub(r"\D+", "", m)
                if d.startswith("84") and len(d) == 11:
                    d = "0" + d[2:]
                if d and len(d) == 10 and d not in seen:
                    seen.add(d)
                    raw_phones.append(d)
        if not raw_phones:
            return 0
        dist = detect_district(f"{title}\n{desc}")
        addr = f"Quận {dist}, Đà Nẵng" if dist != "Đà Nẵng (Chung)" else "Đà Nẵng"
        text_blob = f"Đà Nẵng\n{title}\n{desc}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, FALLBACK_OLD_TS, "Xe cá nhân ĐN (Bonbanh)", label)

    def _extract_portal_roots(self, list_urls: List[str], domain: str, extra_defaults: List[str]) -> List[str]:
        roots: List[str] = []
        seen = set()
        tromoi_rewrite = {
            "https://tromoi.com/phong-tro/da-nang": "https://tromoi.com/phong-tro-tai-da-nang",
            "https://tromoi.com/nha-nguyen-can/da-nang": "https://tromoi.com/nha-nguyen-can-tai-da-nang",
            "https://tromoi.com/can-ho/da-nang": "https://tromoi.com/can-ho-tai-da-nang",
        }
        for raw in list(list_urls) + list(extra_defaults):
            if domain not in raw:
                continue
            base = re.sub(r"[?&]page=\d+", "", raw).rstrip("?&")
            if domain == "tromoi.com":
                for old_prefix, new_prefix in tromoi_rewrite.items():
                    if base.startswith(old_prefix):
                        base = base.replace(old_prefix, new_prefix, 1)
                        break
            if base not in seen:
                seen.add(base)
                roots.append(base)
        return roots

    def _page_url(self, root_url: str, page: int, page_mode: str = "query") -> str:
        if page <= 1:
            return root_url
        if page_mode == "cp":
            sep = "&" if "?" in root_url else "?"
            return f"{root_url}{sep}cp={page}"
        if page_mode == "trang_path":
            return f"{root_url.rstrip('/')}/trang-{page}"
        if page_mode == "p_path":
            return f"{root_url.rstrip('/')}/p{page}"
        if page_mode == "bonbanh_page":
            return f"{root_url.rstrip('/')}/page,{page}"
        if page_mode == "htm_p":
            if root_url.endswith(".htm"):
                return f"{root_url[:-4]}/p{page}.htm"
            return f"{root_url.rstrip('/')}/p{page}.htm"
        if page_mode == "rongbay_trang":
            if root_url.endswith(".html"):
                return f"{root_url[:-5]}-trang{page}.html"
            return f"{root_url.rstrip('/')}-trang{page}.html"
        sep = "&" if "?" in root_url else "?"
        return f"{root_url}{sep}page={page}"

    def _scan_portal_unlimited(
        self,
        roots: List[str],
        portal_tag: str,
        link_regex: str,
        process_fn,
        session_start: float,
        rel_prefix: str = "",
        max_fresh_per_root: int = 25,
        max_pages_per_root: int = 5,
        max_skip_pages: int = 15,
        page_mode: str = "query",
        seen_links: Optional[set] = None,
        worker_tag: str = "",
    ) -> int:
        with ThreadPoolExecutor(max_workers=WEB_DETAIL_WORKERS) as pool:
            return self._scan_portal_pages(
                roots, portal_tag, link_regex, process_fn, session_start, rel_prefix,
                max_fresh_per_root, max_pages_per_root, max_skip_pages, page_mode, pool,
                seen_links=seen_links, worker_tag=worker_tag,
            )

    def _scan_portal_pages(
        self, roots, portal_tag, link_regex, process_fn, session_start, rel_prefix,
        max_fresh_per_root, max_pages_per_root, max_skip_pages, page_mode, pool,
        seen_links: Optional[set] = None, worker_tag: str = "",
    ) -> int:
        added_total = 0
        if seen_links is None:
            seen_links = set()
        tag_prefix = f"{worker_tag}·{portal_tag}" if worker_tag else portal_tag
        ordered_roots = list(roots)
        if len(ordered_roots) > 1:
            random.shuffle(ordered_roots)

        for root in ordered_roots:
            if is_scan_budget_exhausted(session_start):
                break
            sem = self._get_domain_sem(root)
            with sem:
                if is_scan_budget_exhausted(session_start):
                    break
                is_single_page = (max_pages_per_root <= 1)
                is_newest_root = ("moi-nhat" in root or "newest" in root)
                cursor_page = 1 if is_single_page else self._get_cursor(root)
                pages_to_visit: List[int] = []
                if is_newest_root and cursor_page > 1:
                    pages_to_visit.append(1)

                empty_streak = 0
                fetched_for_root = 0
                active_pages_scanned = 0
                skipped_pages = 0
                next_page = cursor_page
                page_signatures = {}

                while not is_scan_budget_exhausted(session_start):
                    if pages_to_visit:
                        page = pages_to_visit.pop(0)
                        is_recheck_p1 = True
                    else:
                        if (
                            fetched_for_root >= max_fresh_per_root
                            or active_pages_scanned >= max_pages_per_root
                            or skipped_pages >= max_skip_pages
                        ):
                            self._set_cursor(root, 1 if is_single_page else next_page)
                            break
                        page = next_page
                        next_page += 1
                        is_recheck_p1 = False

                    page_url = self._page_url(root, page, page_mode=page_mode)
                    print(f"\n🌐 [{tag_prefix}] Trang {page}: {page_url}")
                    try:
                        resp = self.client.get(page_url)
                        if resp.status_code in (404, 410) or (resp.status_code == 403 and page >= 25):
                            if not is_recheck_p1:
                                print(f"  🔁 [{tag_prefix}] Hết trang/giới hạn (HTTP {resp.status_code} tại p{page}) — quay lại trang 1 ở vòng sau.")
                                self._set_cursor(root, 1)
                                break
                            continue
                        if resp.status_code != 200 or not resp.text:
                            print(f"  ⚠️ [{tag_prefix}] HTTP {resp.status_code} tại trang {page} — giữ nguyên vị trí trang, chuyển nguồn khác.")
                            if not is_recheck_p1:
                                self._set_cursor(root, 1 if is_single_page else page)
                                break
                            continue

                        raw_found = re.findall(link_regex, resp.text)
                        if not raw_found:
                            if is_recheck_p1:
                                continue
                            empty_streak += 1
                            if empty_streak >= 3:
                                print(f"  🔁 [{tag_prefix}] Hết tin ({empty_streak} trang trống liên tiếp) — quay lại trang 1.")
                                self._set_cursor(root, 1)
                                break
                            time.sleep(0.25)
                            continue

                        empty_streak = 0
                        if not is_recheck_p1:
                            signature = frozenset(raw_found)
                            previous_page = page_signatures.get(signature)
                            if previous_page is not None:
                                self._set_cursor(root, 1)
                                print(
                                    f"  [{tag_prefix}] Trang {page} lặp lại {len(signature)} liên kết "
                                    f"của trang {previous_page}. Dừng danh mục, vòng sau về trang 1."
                                )
                                break
                            page_signatures[signature] = page

                        new_on_page = []
                        with self._seen_lock:
                            for item in raw_found:
                                full = f"{rel_prefix.rstrip('/')}/{item.lstrip('/')}" if (rel_prefix and not item.startswith("http")) else item
                                if full not in seen_links and not is_dental_contact("", "", "", full):
                                    seen_links.add(full)
                                    new_on_page.append(full)

                        if not new_on_page:
                            if is_single_page:
                                break
                            if not is_recheck_p1:
                                skipped_pages += 1
                                self._set_cursor(root, next_page)
                                print(f"  ⏩ [{tag_prefix}] Toàn bộ {len(raw_found)} link đã gặp trong phiên — sang trang {next_page}")
                                time.sleep(0.1)
                            continue

                        known_urls = database.get_known_urls(new_on_page)
                        is_newest_feed_p1 = (page == 1 and is_newest_root)
                        if is_newest_feed_p1:
                            fresh_links = list(new_on_page[:8]) + [
                                d for d in new_on_page[8:] if d[:512] not in known_urls
                            ]
                        else:
                            fresh_links = [d for d in new_on_page if d[:512] not in known_urls]

                        if not fresh_links:
                            if is_single_page:
                                break
                            if not is_recheck_p1:
                                skipped_pages += 1
                                self._set_cursor(root, next_page)
                                print(f"  ⏩ [{tag_prefix}] Đã có toàn bộ {len(new_on_page)} tin trong DB — sang trang {next_page}")
                                time.sleep(0.1)
                            continue

                        if not is_recheck_p1:
                            active_pages_scanned += 1
                        print(f"  📋 [{tag_prefix}] Tìm thấy {len(new_on_page)} tin ({len(fresh_links)} tin mới kiểm tra)")

                        added_before_page = added_total
                        futures = {
                            pool.submit(process_fn, durl, f"[{tag_prefix} p{page}:{idx}]"): durl
                            for idx, durl in enumerate(fresh_links, 1)
                        }
                        for fut in as_completed(futures):
                            durl = futures[fut]
                            try:
                                added_total += fut.result()
                                fetched_for_root += 1
                            except Exception as e:
                                print(f"  ⚠️ [{tag_prefix}] Lỗi tin {durl}: {e}")

                        print(f"  [{tag_prefix}] Trang {page} đã lưu thêm {added_total - added_before_page} SĐT.")
                        if not is_recheck_p1:
                            self._set_cursor(root, 1 if is_single_page else next_page)
                        if is_single_page:
                            break
                    except Exception as e:
                        print(f"  ⚠️ [{tag_prefix}] Lỗi tải {page_url}: {e}")
                        if not is_recheck_p1:
                            self._set_cursor(root, 1 if is_single_page else page)
                            break

        return added_total

    def quet_rongbay_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "rongbay.com",
            [
                "https://rongbay.com/Da-Nang/Mua-ban-nha-dat-c15.html",
                "https://rongbay.com/Da-Nang/Thue-va-cho-thue-nha-c272.html",
                "https://rongbay.com/Da-Nang/O-to-c19.html",
                "https://rongbay.com/Da-Nang/Xe-may-Xe-dap-c20.html",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="RONGBAY",
            link_regex=r"https://rongbay\.com/Da-Nang/[^\"'<> ]+-raovat-\d+\.html",
            process_fn=self._process_rongbay_detail_url,
            session_start=session_start,
            max_fresh_per_root=25,
            max_pages_per_root=5,
            max_skip_pages=30,
            page_mode="rongbay_trang",
        )

    def quet_oto_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "oto.com.vn",
            [
                "https://oto.com.vn/mua-ban-xe-da-nang",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="OTO-DN",
            link_regex=r'href=["\'](/mua-ban-xe-[^"\']+-da-nang/[^"\']+-aidxc\d+)["\']',
            process_fn=self._process_oto_detail_url,
            session_start=session_start,
            rel_prefix="https://oto.com.vn",
            max_fresh_per_root=20,
            max_pages_per_root=5,
            max_skip_pages=20,
            page_mode="p_path",
        )

    def quet_bds123_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "bds123.vn",
            [
                "https://bds123.vn/ban-nha-da-nang.html",
                "https://bds123.vn/ban-dat-da-nang.html",
                "https://bds123.vn/ban-can-ho-chung-cu-da-nang.html",
                "https://bds123.vn/cho-thue-nha-da-nang.html",
                "https://bds123.vn/cho-thue-mat-bang-da-nang.html",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="BDS123",
            link_regex=r'href=["\'](/[^"\']+-pr\d+\.html)["\']',
            process_fn=self._process_bds123_detail_url,
            session_start=session_start,
            rel_prefix="https://bds123.vn",
            max_fresh_per_root=20,
            max_pages_per_root=6,
            max_skip_pages=30,
        )

    def _scan_guland_root(self, root: str, session_start: float = 0.0, worker_tag: str = "") -> int:
        tag_prefix = f"{worker_tag}·GULAND" if worker_tag else "GULAND BĐS"
        added_total = 0
        with self._get_domain_sem(root):
            if is_scan_budget_exhausted(session_start):
                return 0
            page = self._get_cursor(root)
            active_pages = 0
            skipped_pages = 0
            empty_streak = 0
            while not is_scan_budget_exhausted(session_start) and active_pages < 8 and skipped_pages < 30:
                page_url = self._page_url(root, page)
                print(f"\n🌐 [{tag_prefix}] Trang {page}: {page_url}")
                try:
                    resp = self.client.get(page_url)
                    if resp.status_code in (404, 410) or (resp.status_code == 403 and page >= 25):
                        print(f"  🔁 [{tag_prefix}] Đụng giới hạn trang (HTTP {resp.status_code} tại p{page}) — quay lại trang 1.")
                        self._set_cursor(root, 1)
                        break
                    if resp.status_code != 200 or not resp.text:
                        print(f"  ⚠️ [{tag_prefix}] HTTP {resp.status_code} tại trang {page} — giữ nguyên vị trí trang.")
                        self._set_cursor(root, page)
                        break
                    soup = BeautifulSoup(resp.text, "html.parser")
                    cards = soup.select("a.call-post[data-phone]")
                    if not cards:
                        empty_streak += 1
                        if empty_streak >= 3:
                            self._set_cursor(root, 1)
                            break
                        page += 1
                        time.sleep(0.25)
                        continue

                    empty_streak = 0
                    seen_local = set()
                    candidates = []
                    for a in cards:
                        raw_phone = (a.get("data-phone") or "").strip()
                        digits = re.sub(r"\D+", "", raw_phone)
                        if not digits or digits in GULAND_EXCLUDED_PHONES or digits in seen_local:
                            continue
                        card_box = a.find_parent(["article", "li"]) or (a.parent.parent if a.parent and a.parent.parent else a.parent)
                        card_txt = clean_unicode_text(card_box.get_text(" ", strip=True)[:500]) if card_box else ""
                        if has_other_city_signal(card_txt):
                            continue
                        seen_local.add(digits)
                        post_id = (a.get("data-id") or "").strip()
                        raw_txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                        clean_name = re.sub(r"\s+\d+\s*(?:phút|giờ|ngày|tuần|tháng)\s*trước.*$", "", raw_txt, flags=re.I).strip()
                        clean_name = re.sub(r"\s*0\d+\*+.*$", "", clean_name).strip()[:50]
                        if has_other_city_signal(clean_name) or is_company_contact(card_txt, card_txt, clean_name, ""):
                            continue
                        durl = f"https://guland.vn/post/{post_id}" if post_id else f"{page_url}#p{digits}"
                        candidates.append((durl, clean_name, raw_phone))

                    known_urls = database.get_known_urls([c[0] for c in candidates])
                    fresh = [c for c in candidates if c[0][:512] not in known_urls]

                    if not fresh:
                        skipped_pages += 1
                        page += 1
                        self._set_cursor(root, page)
                        print(f"  ⏩ [{tag_prefix}] Đã có toàn bộ {len(candidates)} liên hệ trong DB — sang trang {page}")
                        time.sleep(0.12)
                        continue

                    active_pages += 1
                    print(f"  📋 [{tag_prefix}] Tìm thấy {len(candidates)} liên hệ BĐS ({len(fresh)} mới)")

                    for idx, (durl, name, raw_phone) in enumerate(fresh, 1):
                        if is_scan_budget_exhausted(session_start):
                            break
                        district = detect_district(root)
                        addr = f"Quận {district}, Đà Nẵng" if district != "Đà Nẵng (Chung)" else "Đà Nẵng"
                        text_blob = f"Đà Nẵng\nBất động sản {addr}\nLiên hệ {name}: {raw_phone}"
                        added_total += self._submit_web_contact(
                            text_blob=text_blob,
                            addr=addr,
                            durl=durl,
                            name=name,
                            published_at=FALLBACK_OLD_TS,
                            source_label="BĐS Đà Nẵng (Guland)",
                            label=f"[{tag_prefix} p{page}:{idx}]",
                        )

                    page += 1
                    self._set_cursor(root, page)
                    time.sleep(0.2)
                except Exception as e:
                    print(f"  ⚠️ [{tag_prefix}] Lỗi tải {page_url}: {e}")
                    self._set_cursor(root, page)
                    break
        return added_total

    def quet_guland_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "guland.vn",
            [
                "https://guland.vn/mua-ban-bat-dong-san-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-hai-chau-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-son-tra-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-thanh-khe-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-lien-chieu-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-ngu-hanh-son-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-cam-le-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-hai-chau-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-son-tra-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-thanh-khe-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-lien-chieu-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-ngu-hanh-son-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-cam-le-da-nang",
            ],
        )
        added_total = 0
        for root in roots:
            if is_scan_budget_exhausted(session_start):
                break
            added_total += self._scan_guland_root(root, session_start=session_start)
        return added_total

    def quet_alonhadat_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "alonhadat.com.vn",
            [
                "https://alonhadat.com.vn/can-ban-nha-dat/da-nang",
                "https://alonhadat.com.vn/cho-thue-nha-dat/da-nang",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="ALONHADAT",
            link_regex=r'href=["\'](/[^"\']+-\d+\.html)["\']',
            process_fn=self._process_alonhadat_detail_url,
            session_start=session_start,
            rel_prefix="https://alonhadat.com.vn",
            max_fresh_per_root=25,
            max_pages_per_root=6,
            max_skip_pages=30,
            page_mode="trang_path",
        )

    def quet_phongtro123_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        newest_roots = [
            "https://phongtro123.com/tinh-thanh/da-nang?orderby=moi-nhat",
            "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang?orderby=moi-nhat",
            "https://phongtro123.com/tim-nguoi-o-ghep-da-nang?orderby=moi-nhat",
        ]
        base_roots = self._extract_portal_roots(
            list_urls,
            "phongtro123.com",
            [
                "https://phongtro123.com/tinh-thanh/da-nang",
                "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang",
                "https://phongtro123.com/tim-nguoi-o-ghep-da-nang",
            ],
        )
        roots = list(dict.fromkeys(newest_roots + base_roots))
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="PHONGTRO123",
            link_regex=r"""(?:(?:https://phongtro123\.com)|(?<=["']))(/(?!/)[^"'<>\s]+-pr\d+\.html)(?=["'?#\s<]|$)""",
            rel_prefix="https://phongtro123.com",
            process_fn=self._process_phongtro123_detail_url,
            session_start=session_start,
            max_fresh_per_root=20,
            max_pages_per_root=6,
            max_skip_pages=30,
        )

    def quet_tromoi_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        newest_roots = [
            "https://tromoi.com/phong-tro-tai-da-nang?sort=newest",
            "https://tromoi.com/nha-nguyen-can-tai-da-nang?sort=newest",
        ]
        base_roots = self._extract_portal_roots(
            list_urls,
            "tromoi.com",
            [
                "https://tromoi.com/phong-tro-tai-da-nang",
                "https://tromoi.com/nha-nguyen-can-tai-da-nang",
                "https://tromoi.com/can-ho-tai-da-nang",
            ],
        )
        roots = list(dict.fromkeys(newest_roots + base_roots))
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="TROMOI",
            link_regex=r"https://tromoi\.com/(?:phong-tro|nha-nguyen-can|can-ho|o-ghep)/[^\"'<> ]+-\d+",
            process_fn=self._process_tromoi_detail_url,
            session_start=session_start,
            max_fresh_per_root=20,
            max_pages_per_root=6,
            max_skip_pages=30,
        )

    def quet_thuephongtro_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "thuephongtro.com",
            [
                "https://thuephongtro.com/cho-thue-phong-tro-da-nang",
                "https://thuephongtro.com/cho-thue-nha-nguyen-can-da-nang",
                "https://thuephongtro.com/tim-nguoi-o-ghep-da-nang",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="THUEPHONGTRO",
            link_regex=r'href=["\'](/[^"\']+-\d+\.html)["\']',
            process_fn=self._process_thuephongtro_detail_url,
            session_start=session_start,
            rel_prefix="https://thuephongtro.com",
            max_fresh_per_root=20,
            max_pages_per_root=6,
            max_skip_pages=30,
        )

    def quet_cafeland_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "nhadat.cafeland.vn",
            [
                "https://nhadat.cafeland.vn/nha-dat-ban-tai-da-nang/",
                "https://nhadat.cafeland.vn/cho-thue-tai-da-nang/",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="CAFELAND",
            link_regex=r"https://nhadat\.cafeland\.vn/[^\"'<> ]+-\d{5,}\.html",
            process_fn=self._process_cafeland_detail_url,
            session_start=session_start,
            max_fresh_per_root=25,
            max_pages_per_root=5,
            max_skip_pages=15,
        )

    def quet_batdongsanvn_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "batdongsan.vn",
            [
                "https://batdongsan.vn/ban-nha-da-nang",
                "https://batdongsan.vn/ban-nha-rieng-da-nang",
                "https://batdongsan.vn/ban-dat-da-nang",
                "https://batdongsan.vn/ban-can-ho-chung-cu-da-nang",
                "https://batdongsan.vn/cho-thue-nha-rieng-da-nang",
                "https://batdongsan.vn/cho-thue-can-ho-chung-cu-da-nang",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="BATDONGSAN.VN",
            link_regex=r"https://batdongsan\.vn/[^\"'<> ]+-r\d+",
            process_fn=self._process_batdongsanvn_detail_url,
            session_start=session_start,
            max_fresh_per_root=25,
            max_pages_per_root=5,
            max_skip_pages=15,
        )

    def quet_homedy_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "homedy.com",
            [
                "https://homedy.com/ban-nha-dat-da-nang",
                "https://homedy.com/ban-nha-rieng-da-nang",
                "https://homedy.com/ban-dat-da-nang",
                "https://homedy.com/ban-can-ho-da-nang",
                "https://homedy.com/cho-thue-nha-dat-da-nang",
                "https://homedy.com/cho-thue-nha-tro-phong-tro-da-nang",
                "https://homedy.com/cho-thue-nha-rieng-da-nang",
                "https://homedy.com/cho-thue-can-ho-da-nang",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="HOMEDY",
            link_regex=r'href=["\'](/[^"\']+-es\d+)["\']',
            process_fn=self._process_homedy_detail_url,
            session_start=session_start,
            rel_prefix="https://homedy.com",
            max_fresh_per_root=25,
            max_pages_per_root=5,
            max_skip_pages=15,
            page_mode="p_path",
        )

    def quet_nhadat247_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "nhadat247.com.vn",
            [
                "https://nhadat247.com.vn/ban-nha-dat-da-nang.htm",
                "https://nhadat247.com.vn/cho-thue-nha-dat-da-nang.htm",
            ],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="NHADAT247",
            link_regex=r'href=["\'](/[^"\']+-pid\d+\.html)["\']',
            process_fn=self._process_nhadat247_detail_url,
            session_start=session_start,
            rel_prefix="https://nhadat247.com.vn",
            max_fresh_per_root=25,
            max_pages_per_root=5,
            max_skip_pages=15,
            page_mode="htm_p",
        )

    def quet_raovat321_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "raovat321.com",
            ["https://raovat321.com/da-nang"],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="RAOVAT321",
            link_regex=r'href=["\'](/(?:bat-dong-san|do-dung|xe-co|dich-vu|dien-tu|thoi-trang)/[a-z0-9-]{18,})["\']',
            process_fn=self._process_raovat321_detail_url,
            session_start=session_start,
            rel_prefix="https://raovat321.com",
            max_fresh_per_root=25,
            max_pages_per_root=5,
            max_skip_pages=10,
        )

    def quet_bonbanh_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "bonbanh.com",
            ["https://bonbanh.com/oto-da-nang"],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="BONBANH",
            link_regex=r'href=["\'](xe-[a-z0-9-]+-\d+)["\']',
            process_fn=self._process_bonbanh_detail_url,
            session_start=session_start,
            rel_prefix="https://bonbanh.com/",
            max_fresh_per_root=25,
            max_pages_per_root=5,
            max_skip_pages=10,
            page_mode="bonbanh_page",
        )

    def quet_osm_danang(self) -> int:
        return 0

    def _build_extended_web_dorks(self, base_dorks: List[str]) -> List[str]:
        demand_phrases = [
            "cần tìm xe ghép", "tìm xe ghép", "cần xe tiện chuyến", "cần 1 ghế", "cần 2 ghế",
            "cần làm nail", "xin review nail", "tìm chỗ làm nail",
            "xin review spa", "cần tìm spa", "xin review thẩm mỹ", "tìm chỗ nối mi", "tìm chỗ gội đầu",
            "chính chủ bán nhà", "chính chủ bán đất", "cần mua nhà", "cần mua đất", "cho thuê chính chủ",
            "thanh lý", "pass lại", "bán xe chính chủ", "tìm phòng trọ", "ở ghép",
        ]
        prefixes = [
            "0905", "0935", "090", "091", "093", "096", "097", "098",
            "089", "088", "086", "070", "076", "077", "079", "035", "038", "039",
        ]
        out = list(base_dorks)
        seen = set(out)
        for phrase in demand_phrases:
            for p in random.sample(prefixes, min(2, len(prefixes))):
                q = f'"Đà Nẵng" "{phrase}" "{p}" -nha-khoa'
                if q not in seen:
                    seen.add(q)
                    out.append(q)
        random.shuffle(out)
        return out

    def quet_web_dorks(self, dorks: List[str], session_start: float = 0.0, max_dorks_per_pass: int = 6) -> int:
        if not HAS_DDGS or not dorks:
            return 0
        added_total = 0
        seen_urls = set()
        ddgs_empty_streak = 0
        for dork in self._build_extended_web_dorks(dorks)[:max_dorks_per_pass]:
            if is_scan_budget_exhausted(session_start) or ddgs_empty_streak >= 2:
                break
            print(f"\n🔍 [TÌM NHU CẦU CÁ NHÂN ĐN] {dork}")
            try:
                with DDGS(timeout=4, verify=False) as ddgs:
                    for backend in ("google", "bing"):
                        if is_scan_budget_exhausted(session_start) or ddgs_empty_streak >= 2:
                            break
                        try:
                            hits = list(ddgs.text(dork, backend=backend, region="vn-vi", max_results=20))
                        except Exception:
                            hits = []
                        if not hits:
                            ddgs_empty_streak += 1
                            if ddgs_empty_streak >= 2:
                                print("  ⏸️ Search engine đang bị giới hạn/timeout — tạm bỏ qua DDGS vòng này để quay lại cào web trực tiếp.")
                                break
                            continue
                        ddgs_empty_streak = 0
                        for r in hits:
                            if is_scan_budget_exhausted(session_start):
                                break
                            href = (r.get("href") or "").strip()
                            if not href or href in seen_urls or is_company_contact(r.get("title", ""), r.get("body", ""), "", href):
                                continue
                            seen_urls.add(href)
                            if re.search(r"mogi\.vn/.*-id\d+", href):
                                try:
                                    added_total += self._process_mogi_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"i-batdongsan\.com/.*-\d+\.html", href):
                                try:
                                    added_total += self._process_ibds_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"meeyland\.com/.*da-nang.*/\d{6,}", href):
                                try:
                                    added_total += self._process_meeyland_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"rongbay\.com/Da-Nang/.*-raovat-\d+\.html", href):
                                try:
                                    added_total += self._process_rongbay_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"oto\.com\.vn/mua-ban-xe-.*-da-nang/.*-aidxc\d+", href):
                                try:
                                    added_total += self._process_oto_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"bds123\.vn/.*-pr\d+\.html", href):
                                try:
                                    added_total += self._process_bds123_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"alonhadat\.com\.vn/.*-\d+\.html", href):
                                try:
                                    added_total += self._process_alonhadat_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"phongtro123\.com/.*-pr\d+\.html", href):
                                try:
                                    added_total += self._process_phongtro123_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"tromoi\.com/(?:phong-tro|nha-nguyen-can|can-ho|o-ghep)/.*-\d+", href):
                                try:
                                    added_total += self._process_tromoi_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            if re.search(r"thuephongtro\.com/.*-\d+\.html", href):
                                try:
                                    added_total += self._process_thuephongtro_detail_url(href, "[DDGS]")
                                except Exception:
                                    pass
                                continue
                            combined = f"{r.get('title', '')}\n{r.get('body', '')}"
                            phones = extract_danang_phones_from_text(
                                text=combined,
                                source_label="Web Cá nhân",
                                source_url=href,
                                context_hint=r.get("title", ""),
                                only_danang=True,
                                only_personal=True,
                            )
                            if not phones:
                                continue
                            res = self.gui_bai_viet_ve_backend(
                                text=combined,
                                nguon="web",
                                source_ref=dork,
                                post_url=href,
                                author="",
                                thoi_gian_tao=FALLBACK_OLD_TS,
                            )
                            added = int(res.get("added_phones", 0))
                            added_total += added
                            if added > 0:
                                nums = ", ".join(x["phone"] for x in phones)
                                print(f"  ✅ +{added} SĐT ({nums}) | {href[:65]}")
                time.sleep(0.5)
            except Exception as e:
                ddgs_empty_streak += 1
                print(f"  ⚠️ Lỗi search '{dork}': {e}")
        return added_total

    def _build_root_jobs(self, web_urls: List[str]) -> List[dict]:
        """Gom toàn bộ các chuyên mục/quận Đà Nẵng của các sàn sạch thành từng job độc lập và ưu tiên các nguồn sinh số tốt."""
        jobs: List[dict] = []

        portal_specs = [
            (
                "mogi.vn",
                [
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
                ],
                dict(
                    portal_tag="MOGI",
                    link_regex=r'href=["\'](https://mogi\.vn/[^"\']+-id\d+)["\']',
                    process_fn=self._process_mogi_detail_url,
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=30,
                    page_mode="cp",
                ),
            ),
            (
                "i-batdongsan.com",
                [
                    "https://i-batdongsan.com/can-ban-nha-dat/da-nang-t3.htm",
                    "https://i-batdongsan.com/can-ban-nha-ngo-hem/da-nang-t3.htm",
                    "https://i-batdongsan.com/can-ban-dat/da-nang-t3.htm",
                    "https://i-batdongsan.com/cho-thue-nha-ngo-hem/da-nang-t3.htm",
                    "https://i-batdongsan.com/cho-thue-can-ho-chung-cu/da-nang-t3.htm",
                    "https://i-batdongsan.com/cho-thue-phong-tro-nha-tro/da-nang-t3.htm",
                ],
                dict(
                    portal_tag="I-BDS",
                    link_regex=r'href=["\'](/[^"\']+-\d+\.html)["\']',
                    process_fn=self._process_ibds_detail_url,
                    rel_prefix="https://i-batdongsan.com",
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=30,
                    page_mode="htm_p",
                ),
            ),
            (
                "meeyland.com",
                [
                    "https://meeyland.com/mua-ban-nha-dat-da-nang",
                    "https://meeyland.com/cho-thue-nha-dat-da-nang",
                    "https://meeyland.com/ban-nha-rieng-da-nang",
                    "https://meeyland.com/ban-dat-da-nang",
                    "https://meeyland.com/ban-can-ho-chung-cu-da-nang",
                    "https://meeyland.com/cho-thue-nha-rieng-da-nang",
                    "https://meeyland.com/cho-thue-can-ho-chung-cu-da-nang",
                    "https://meeyland.com/cho-thue-phong-tro-nha-tro-da-nang",
                ],
                dict(
                    portal_tag="MEEYLAND",
                    link_regex=r'href=["\'](/[^"\']*da-nang[^"\']*/\d{6,})["\']',
                    process_fn=self._process_meeyland_detail_url,
                    rel_prefix="https://meeyland.com",
                    max_fresh_per_root=45,
                    max_pages_per_root=1,
                    max_skip_pages=2,
                ),
            ),
            (
                "homedy.com",
                [
                    "https://homedy.com/ban-nha-dat-da-nang",
                    "https://homedy.com/ban-nha-rieng-da-nang",
                    "https://homedy.com/ban-dat-da-nang",
                    "https://homedy.com/ban-can-ho-da-nang",
                    "https://homedy.com/cho-thue-nha-dat-da-nang",
                    "https://homedy.com/cho-thue-nha-tro-phong-tro-da-nang",
                    "https://homedy.com/cho-thue-nha-rieng-da-nang",
                    "https://homedy.com/cho-thue-can-ho-da-nang",
                ],
                dict(
                    portal_tag="HOMEDY",
                    link_regex=r'href=["\'](/[^"\']+-es\d+)["\']',
                    process_fn=self._process_homedy_detail_url,
                    rel_prefix="https://homedy.com",
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=35,
                    page_mode="p_path",
                ),
            ),
            (
                "nhadat.cafeland.vn",
                [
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
                ],
                dict(
                    portal_tag="CAFELAND",
                    link_regex=r"https://nhadat\.cafeland\.vn/[^\"'<> ]+-\d{5,}\.html",
                    process_fn=self._process_cafeland_detail_url,
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=35,
                ),
            ),
            (
                "batdongsan.vn",
                [
                    "https://batdongsan.vn/ban-nha-da-nang",
                    "https://batdongsan.vn/ban-nha-rieng-da-nang",
                    "https://batdongsan.vn/ban-dat-da-nang",
                    "https://batdongsan.vn/ban-can-ho-chung-cu-da-nang",
                    "https://batdongsan.vn/cho-thue-nha-rieng-da-nang",
                    "https://batdongsan.vn/cho-thue-can-ho-chung-cu-da-nang",
                ],
                dict(
                    portal_tag="BATDONGSAN.VN",
                    link_regex=r"https://batdongsan\.vn/[^\"'<> ]+-r\d+",
                    process_fn=self._process_batdongsanvn_detail_url,
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=35,
                ),
            ),
            (
                "phongtro123.com",
                [
                    "https://phongtro123.com/tinh-thanh/da-nang?orderby=moi-nhat",
                    "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang?orderby=moi-nhat",
                    "https://phongtro123.com/tim-nguoi-o-ghep-da-nang?orderby=moi-nhat",
                    "https://phongtro123.com/tinh-thanh/da-nang",
                    "https://phongtro123.com/cho-thue-nha-nguyen-can-da-nang",
                    "https://phongtro123.com/tim-nguoi-o-ghep-da-nang",
                ],
                dict(
                    portal_tag="PHONGTRO123",
                    link_regex=r"""(?:(?:https://phongtro123\.com)|(?<=["']))(/(?!/)[^"'<>\s]+-pr\d+\.html)(?=["'?#\s<]|$)""",
                    rel_prefix="https://phongtro123.com",
                    process_fn=self._process_phongtro123_detail_url,
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=35,
                ),
            ),
            (
                "tromoi.com",
                [
                    "https://tromoi.com/phong-tro-tai-da-nang?sort=newest",
                    "https://tromoi.com/nha-nguyen-can-tai-da-nang?sort=newest",
                    "https://tromoi.com/phong-tro-tai-da-nang",
                    "https://tromoi.com/nha-nguyen-can-tai-da-nang",
                    "https://tromoi.com/can-ho-tai-da-nang",
                ],
                dict(
                    portal_tag="TROMOI",
                    link_regex=r"https://tromoi\.com/(?:phong-tro|nha-nguyen-can|can-ho|o-ghep)/[^\"'<> ]+-\d+",
                    process_fn=self._process_tromoi_detail_url,
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=35,
                ),
            ),
            (
                "thuephongtro.com",
                [
                    "https://thuephongtro.com/cho-thue-phong-tro-da-nang",
                    "https://thuephongtro.com/cho-thue-nha-nguyen-can-da-nang",
                    "https://thuephongtro.com/tim-nguoi-o-ghep-da-nang",
                ],
                dict(
                    portal_tag="THUEPHONGTRO",
                    link_regex=r'href=["\'](/[^"\']+-\d+\.html)["\']',
                    process_fn=self._process_thuephongtro_detail_url,
                    rel_prefix="https://thuephongtro.com",
                    max_fresh_per_root=30,
                    max_pages_per_root=8,
                    max_skip_pages=30,
                ),
            ),
            (
                "bds123.vn",
                [
                    "https://bds123.vn/ban-nha-da-nang.html",
                    "https://bds123.vn/ban-dat-da-nang.html",
                    "https://bds123.vn/ban-can-ho-chung-cu-da-nang.html",
                    "https://bds123.vn/cho-thue-nha-da-nang.html",
                    "https://bds123.vn/cho-thue-mat-bang-da-nang.html",
                ],
                dict(
                    portal_tag="BDS123",
                    link_regex=r'href=["\'](/[^"\']+-pr\d+\.html)["\']',
                    process_fn=self._process_bds123_detail_url,
                    rel_prefix="https://bds123.vn",
                    max_fresh_per_root=45,
                    max_pages_per_root=10,
                    max_skip_pages=35,
                ),
            ),
            (
                "alonhadat.com.vn",
                [
                    "https://alonhadat.com.vn/can-ban-nha-dat/da-nang",
                    "https://alonhadat.com.vn/cho-thue-nha-dat/da-nang",
                ],
                dict(
                    portal_tag="ALONHADAT",
                    link_regex=r'href=["\'](/[^"\']+-\d+\.html)["\']',
                    process_fn=self._process_alonhadat_detail_url,
                    rel_prefix="https://alonhadat.com.vn",
                    max_fresh_per_root=30,
                    max_pages_per_root=8,
                    max_skip_pages=30,
                    page_mode="trang_path",
                ),
            ),
            (
                "rongbay.com",
                [
                    "https://rongbay.com/Da-Nang/Mua-ban-nha-dat-c15.html",
                    "https://rongbay.com/Da-Nang/Thue-va-cho-thue-nha-c272.html",
                    "https://rongbay.com/Da-Nang/O-to-c19.html",
                    "https://rongbay.com/Da-Nang/Xe-may-Xe-dap-c20.html",
                ],
                dict(
                    portal_tag="RONGBAY",
                    link_regex=r"https://rongbay\.com/Da-Nang/[^\"'<> ]+-raovat-\d+\.html",
                    process_fn=self._process_rongbay_detail_url,
                    max_fresh_per_root=25,
                    max_pages_per_root=5,
                    max_skip_pages=30,
                    page_mode="rongbay_trang",
                ),
            ),
        ]

        for domain, extra_defaults, kwargs in portal_specs:
            roots = self._extract_portal_roots(web_urls, domain, extra_defaults)
            for root in roots:
                jobs.append({"kind": "portal", "root": root, "kwargs": kwargs})

        guland_roots = self._extract_portal_roots(
            web_urls,
            "guland.vn",
            [
                "https://guland.vn/mua-ban-bat-dong-san-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-hai-chau-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-son-tra-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-thanh-khe-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-lien-chieu-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-ngu-hanh-son-da-nang",
                "https://guland.vn/mua-ban-bat-dong-san-quan-cam-le-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-hai-chau-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-son-tra-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-thanh-khe-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-lien-chieu-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-ngu-hanh-son-da-nang",
                "https://guland.vn/cho-thue-bat-dong-san-quan-cam-le-da-nang",
            ],
        )
        for root in guland_roots:
            jobs.append({"kind": "guland", "root": root})

        if config.NODE_TOTAL > 1:
            jobs.sort(key=lambda j: j["root"])
            jobs = jobs[config.NODE_INDEX::config.NODE_TOTAL]

        # Ưu tiên chuyên mục sinh số tốt ở vòng trước + các nguồn mới hiệu suất cao lên đầu
        hot_domains = ("mogi.vn", "i-batdongsan.com", "meeyland.com", "nhadat.cafeland.vn", "homedy.com")
        priority_jobs: List[dict] = []
        normal_jobs: List[dict] = []
        cold_jobs: List[dict] = []
        with self._seen_lock:
            yield_snap = dict(self._root_yield)
        for j in jobs:
            root = j["root"]
            prev_yield = yield_snap.get(root)
            if prev_yield is not None and prev_yield > 0:
                priority_jobs.append(j)
            elif prev_yield is None and any(hd in root for hd in hot_domains):
                priority_jobs.append(j)
            elif prev_yield == 0:
                cold_jobs.append(j)
            else:
                normal_jobs.append(j)
        random.shuffle(priority_jobs)
        random.shuffle(normal_jobs)
        random.shuffle(cold_jobs)
        return priority_jobs + normal_jobs + cold_jobs

    def _run_root_shard(
        self,
        worker_idx: int,
        shard_jobs: List[dict],
        session_start: float,
        seen_links: set,
    ) -> int:
        worker_tag = f"W{worker_idx}"
        added_total = 0
        with ThreadPoolExecutor(max_workers=WEB_DETAIL_WORKERS) as detail_pool:
            for job in shard_jobs:
                if is_scan_budget_exhausted(session_start):
                    break
                got = 0
                try:
                    if job["kind"] == "guland":
                        got = self._scan_guland_root(
                            job["root"], session_start=session_start, worker_tag=worker_tag
                        )
                    else:
                        kw = job["kwargs"]
                        got = self._scan_portal_pages(
                            roots=[job["root"]],
                            portal_tag=kw["portal_tag"],
                            link_regex=kw["link_regex"],
                            process_fn=kw["process_fn"],
                            session_start=session_start,
                            rel_prefix=kw.get("rel_prefix", ""),
                            max_fresh_per_root=kw.get("max_fresh_per_root", 25),
                            max_pages_per_root=kw.get("max_pages_per_root", 5),
                            max_skip_pages=kw.get("max_skip_pages", 15),
                            page_mode=kw.get("page_mode", "query"),
                            pool=detail_pool,
                            seen_links=seen_links,
                            worker_tag=worker_tag,
                        )
                    added_total += got
                    with self._seen_lock:
                        self._root_yield[job["root"]] = got
                except Exception as e:
                    print(f"  ⚠️ [{worker_tag}] Lỗi chuyên mục {job['root']}: {e}")
        return added_total

    def chay(self):
        print("=" * 65)
        print(
            f"🚀 KHỞI ĐỘNG BOT WEB ĐA LUỒNG ({WEB_SHARD_WORKERS} WORKER CHIA CHUYÊN MỤC × {WEB_DETAIL_WORKERS} LUỒNG CHI TIẾT)"
        )
        print(f"📡 Backend Endpoint: {BACKEND_API_URL}")
        print("=" * 65)

        session_start = time.time()
        pass_idx = 0
        while not is_scan_budget_exhausted(session_start):
            pass_idx += 1
            sources = config.load_crawler_sources()
            web_urls = sources.get("web_urls") or config.DEFAULT_WEB_URLS
            web_dorks = sources.get("web_dorks") or config.DEFAULT_WEB_DORKS

            all_jobs = self._build_root_jobs(web_urls)
            num_workers = min(WEB_SHARD_WORKERS, max(1, len(all_jobs)))
            shards = [all_jobs[i::num_workers] for i in range(num_workers)]
            seen_links: set = set()

            print(
                f"\n⚡ [WEB ĐA LUỒNG] Vòng #{pass_idx}: chia {len(all_jobs)} chuyên mục/quận Đà Nẵng cho {num_workers} worker song song."
            )

            tong_moi = 0
            with ThreadPoolExecutor(max_workers=num_workers) as pool:
                futures = [
                    pool.submit(self._run_root_shard, idx + 1, shard, session_start, seen_links)
                    for idx, shard in enumerate(shards)
                    if shard
                ]
                for fut in as_completed(futures):
                    try:
                        tong_moi += int(fut.result() or 0)
                    except Exception as e:
                        print(f"  ⚠️ Lỗi worker Web: {e}")

            # Tìm kiếm bài nhu cầu cá nhân (có cầu dao ngắt nhanh nếu search engine bị giới hạn)
            if sources.get("enable_ddgs_search", True) and not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_web_dorks(web_dorks, session_start=session_start, max_dorks_per_pass=6)

            print(f"\n🔄 Xong vòng Web cá nhân #{pass_idx} (+{tong_moi} SĐT mới). Kiểm tra thời gian quét còn lại...")
            if is_scan_budget_exhausted(session_start):
                break
            time.sleep(5)

        print("\n⏱️ Đã hết thời gian quét cấu hình — Bot Web dừng phiên.")
        while is_scan_budget_exhausted(session_start):
            time.sleep(3)


if __name__ == "__main__":
    WebAndOSMPhoneCrawler().chay()
