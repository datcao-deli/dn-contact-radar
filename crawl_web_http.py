import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta
from typing import List, Tuple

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
    clean_unicode_text,
    create_http_client,
    detect_district,
    extract_danang_phones_from_text,
    is_dental_contact,
    scrape_osm_danang,
)

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

BACKEND_API_URL = os.getenv(
    "BACKEND_API_URL",
    f"http://127.0.0.1:{config.PORT}/api/crawler/posts",
)

FALLBACK_OLD_TS = "2000-01-01 00:00:00"
PT123_EXCLUDED_PHONES = {"0909316890"}
BDS123_EXCLUDED_PHONES = {"0839202123", "0903642123", "0909316890"}
TROMOI_EXCLUDED_PHONES = {"0332661579", "0385286189"}
THUEPHONGTRO_EXCLUDED_PHONES = {"0938346879", "0909316890"}
ALONHADAT_EXCLUDED_PHONES = {"0857001001", "0857002002", "0762003003", "02543890425"}
GULAND_EXCLUDED_PHONES = {"0985771133", "0937599768"}
VIECLAMDN_EXCLUDED_PHONES = {"0777519555", "0357989536"}


def _safe_date_str(y: int, mo: int, d: int, hh: int = 0, mm: int = 0) -> str:
    if mo > 12 and d <= 12:
        d, mo = mo, d
    try:
        return datetime(y, mo, d, hh, mm).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""


def parse_phongtro123_datetime(raw_text: str) -> str:
    """Chuẩn hóa chuỗi ngày đăng / cập nhật trên các trang phòng trọ thành YYYY-MM-DD HH:MM:SS."""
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
                if txt_parts:
                    cand = txt_parts[0]
                    if cand and not re.search(r"^(?:0|\+?84|\d)", cand) and len(cand) <= 45:
                        name = cand

    # 3. Lấy tên tác giả trên khung 'Tham gia từ' kể cả khi tin thường ẩn nút tel:
    if not name:
        for t_node in soup.find_all(string=re.compile(r"Tham gia từ")):
            box = t_node.find_parent("div")
            if box and box.parent:
                txt_parts = [p.strip() for p in box.parent.get_text(" | ", strip=True).split("|")]
                if txt_parts:
                    cand = txt_parts[0]
                    if cand and not re.search(r"^(?:0|\+?84|\d)", cand) and len(cand) <= 45 and "tin đăng" not in cand.lower():
                        name = cand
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


def parse_vieclamdanang_detail(html_str: str) -> Tuple[str, str, str, List[str], str]:
    soup = BeautifulSoup(html_str, "html.parser")
    name = ""
    address = ""
    phones: List[str] = []
    published_at = ""

    for sel in (".company-name", ".name-company", "h2.company", ".employer-name", ".title-company"):
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            name = el.get_text(" ", strip=True)[:60]
            break

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    body_text = soup.get_text("\n", strip=True)
    relevant_lines: List[str] = []

    for ln in body_text.splitlines():
        clean_ln = re.sub(r"\s+", " ", ln).strip()
        if not clean_ln:
            continue
        low = clean_ln.lower()
        if not address and ("địa chỉ" in low or "nơi làm việc" in low) and len(clean_ln) <= 160:
            address = re.sub(r"^(?:địa chỉ|nơi làm việc)\s*[:\-]?\s*", "", clean_ln, flags=re.I).strip()
        for m in PHONE_RE.findall(clean_ln):
            digits = re.sub(r"\D+", "", m)
            if not digits or digits in VIECLAMDN_EXCLUDED_PHONES:
                continue
            if digits not in {re.sub(r"\D+", "", p) for p in phones}:
                phones.append(m)
                relevant_lines.append(clean_ln)
                if not name:
                    m_person = re.search(r"(?:Ms|Mr|Anh|Chị|Mrs)\.?\s+[A-ZÀ-Ỹa-zà-ỹ]{1,16}(?:\s+[A-ZÀ-Ỹa-zà-ỹ]{1,16}){0,2}", clean_ln)
                    if m_person:
                        name = m_person.group(0).strip()

    if not name and title:
        name = re.split(r"\s*[|\-–]\s*", title)[0].strip()[:50]

    desc = "\n".join(relevant_lines[:8])
    return clean_unicode_text(name), clean_unicode_text(address or title), clean_unicode_text(f"{title}\n{desc}"), phones, published_at


GENERIC_WP_HEADINGS = {
    "thông tin liên hệ", "liên hệ", "thông tin chi tiết", "địa chỉ liên hệ",
    "lời kết", "kết luận", "tổng kết", "tổng hợp", "bảng giá", "giới thiệu",
}


def _clean_section_heading(raw_heading: str) -> str:
    s = clean_unicode_text(raw_heading or "").strip()
    s = re.sub(r"^(?:top\s*)?\d+(?:\.\d+)?\s*[.):\-–]\s*", "", s, flags=re.I).strip()
    if " – " in s and len(s) > 42:
        s = s.split(" – ", 1)[0].strip()
    elif " - " in s and len(s) > 42:
        s = s.split(" - ", 1)[0].strip()
    s = s[:55].strip(" .:-–|")
    if s.lower() in GENERIC_WP_HEADINGS:
        return ""
    return s


def _split_wp_sections(html_str: str) -> List[Tuple[str, str]]:
    """Tách bài viết danh bạ WordPress theo từng mục H2/H3 để giữ đúng tên cửa hàng/dịch vụ kèm SĐT."""
    soup = BeautifulSoup(html_str or "", "html.parser")
    sections: List[Tuple[str, str]] = []
    cur_heading = ""
    cur_parts: List[str] = []

    for el in soup.find_all(["h2", "h3", "p", "li", "tr", "blockquote"]):
        if el.name in ("h2", "h3"):
            if cur_parts:
                sections.append((cur_heading, "\n".join(cur_parts)))
                cur_parts = []
            cur_heading = _clean_section_heading(el.get_text(" ", strip=True))
        else:
            txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
            if txt and txt not in cur_parts[-2:]:
                cur_parts.append(txt)

    if cur_parts:
        sections.append((cur_heading, "\n".join(cur_parts)))
    return sections


class WebAndOSMPhoneCrawler:
    def __init__(self):
        self.client = create_http_client(timeout=15, cookie_store=False)
        self._root_page_cursor = self._load_cursors()

    def _load_cursors(self) -> dict:
        if os.path.exists(config.WEB_CURSORS_FILE):
            try:
                with open(config.WEB_CURSORS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def _save_cursors(self) -> None:
        try:
            with open(config.WEB_CURSORS_FILE, "w", encoding="utf-8") as f:
                json.dump(self._root_page_cursor, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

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
            r = requests.post(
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
        phones = extract_danang_phones_from_text(
            text=text_blob,
            source_label=source_label,
            source_url=durl,
            author=name,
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
            author=name,
            thoi_gian_tao=published_at or FALLBACK_OLD_TS,
        )
        added = int(res.get("added_phones", 0))
        if added > 0:
            nums = ", ".join(x["phone"] for x in phones)
            print(f"  ✅ {label} +{added} SĐT ({nums}) | {phones[0]['author']} | {addr[:55]}")
        return added

    def _process_phongtro123_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_phongtro123_detail(resp.text, durl)
        clean_desc = desc.replace("0909316890", "").replace("0909 316 890", "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(raw_phones) if raw_phones else ""
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Cá nhân (Phòng trọ ĐN)", label)

    def _process_bds123_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_phongtro123_detail(resp.text, durl)
        filtered_phones = [p for p in raw_phones if re.sub(r"\D+", "", p) not in BDS123_EXCLUDED_PHONES]
        clean_desc = desc
        for ex in BDS123_EXCLUDED_PHONES:
            clean_desc = clean_desc.replace(ex, "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(filtered_phones) if filtered_phones else ""
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "BĐS Đà Nẵng (BDS123)", label)

    def _process_alonhadat_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_alonhadat_detail(resp.text)
        if not raw_phones:
            return 0
        clean_desc = desc
        for ex in ALONHADAT_EXCLUDED_PHONES:
            clean_desc = clean_desc.replace(ex, "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(raw_phones)
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "BĐS Đà Nẵng (Alonhadat)", label)

    def _process_vieclamdanang_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_vieclamdanang_detail(resp.text)
        if not raw_phones or is_dental_contact(f"{name}\n{desc}", desc, name, durl):
            return 0
        clean_desc = desc
        for ex in VIECLAMDN_EXCLUDED_PHONES:
            clean_desc = clean_desc.replace(ex, "")
        phone_line = f"\nLiên hệ {name}: " + " / ".join(raw_phones)
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Đa ngành (Việc làm ĐN)", label)

    def _process_tromoi_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, title, raw_phones, published_at = parse_tromoi_detail(resp.text)
        if not raw_phones:
            return 0
        text_blob = f"Đà Nẵng\n{title}\nĐịa chỉ: {addr}\nLiên hệ {name}: " + " / ".join(raw_phones)
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Cá nhân (Trọ Mới ĐN)", label)

    def _process_thuephongtro_detail_url(self, durl: str, label: str = "") -> int:
        resp = self.client.get(durl)
        if resp.status_code != 200:
            return 0
        name, addr, desc, raw_phones, published_at = parse_thuephongtro_detail(resp.text)
        clean_desc = desc.replace("0938346879", "").replace("0909316890", "")
        phone_line = f"\nLiên hệ: " + " / ".join(raw_phones) if raw_phones else ""
        text_blob = f"Đà Nẵng\n{clean_desc}\nĐịa chỉ: {addr}{phone_line}"
        return self._submit_web_contact(text_blob, addr, durl, name, published_at, "Cá nhân (Thuê Phòng Trọ ĐN)", label)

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
        if page_mode == "trang_path":
            return f"{root_url.rstrip('/')}/trang-{page}"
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
        max_pages_per_root: int = 10,
        page_mode: str = "query",
    ) -> int:
        added_total = 0
        seen_links = set()

        for root in roots:
            if is_scan_budget_exhausted(session_start):
                break
            is_newest_root = ("moi-nhat" in root or "newest" in root)
            cursor_page = max(1, int(self._root_page_cursor.get(root, 1)))
            pages_to_visit: List[int] = []
            if is_newest_root and cursor_page > 1:
                pages_to_visit.append(1)

            empty_streak = 0
            fetched_for_root = 0
            pages_scanned = 0
            next_page = cursor_page

            while not is_scan_budget_exhausted(session_start):
                if pages_to_visit:
                    page = pages_to_visit.pop(0)
                    is_recheck_p1 = True
                else:
                    if fetched_for_root >= max_fresh_per_root or pages_scanned >= max_pages_per_root:
                        self._root_page_cursor[root] = next_page
                        self._save_cursors()
                        break
                    page = next_page
                    next_page += 1
                    pages_scanned += 1
                    is_recheck_p1 = False

                page_url = self._page_url(root, page, page_mode=page_mode)
                print(f"\n🌐 [{portal_tag}] Trang {page}: {page_url}")
                try:
                    resp = self.client.get(page_url)
                    if resp.status_code != 200 or not resp.text:
                        if not is_recheck_p1:
                            self._root_page_cursor[root] = 1
                            self._save_cursors()
                            break
                        continue
                    raw_found = re.findall(link_regex, resp.text)
                    new_on_page = []
                    for item in raw_found:
                        full = f"{rel_prefix}{item}" if rel_prefix and item.startswith("/") else item
                        if full not in seen_links and not is_dental_contact("", "", "", full):
                            seen_links.add(full)
                            new_on_page.append(full)

                    if not new_on_page:
                        if is_recheck_p1:
                            continue
                        empty_streak += 1
                        if empty_streak >= 2:
                            self._root_page_cursor[root] = 1
                            self._save_cursors()
                            break
                        time.sleep(0.35)
                        continue

                    empty_streak = 0
                    known_urls = database.get_known_urls(new_on_page)
                    is_newest_feed_p1 = (page == 1 and is_newest_root)
                    if is_newest_feed_p1:
                        fresh_links = list(new_on_page[:8]) + [
                            d for d in new_on_page[8:] if d[:512] not in known_urls
                        ]
                    else:
                        fresh_links = [d for d in new_on_page if d[:512] not in known_urls]
                    print(f"  📋 Tìm thấy {len(new_on_page)} tin ({len(fresh_links)} tin mới kiểm tra)")

                    for idx, durl in enumerate(fresh_links, 1):
                        if is_scan_budget_exhausted(session_start):
                            break
                        try:
                            added_total += process_fn(durl, f"[{portal_tag} p{page}:{idx}]")
                            fetched_for_root += 1
                            time.sleep(0.22)
                        except Exception as e:
                            print(f"  ⚠️ Lỗi tin {durl}: {e}")

                    self._root_page_cursor[root] = next_page
                    self._save_cursors()
                    time.sleep(0.3)
                except Exception as e:
                    print(f"  ⚠️ Lỗi tải {page_url}: {e}")
                    if not is_recheck_p1:
                        self._root_page_cursor[root] = page
                        self._save_cursors()
                        break

        return added_total

    def quet_danang_wp_directories(self, session_start: float = 0.0, pages_per_site: int = 2) -> int:
        """Quét danh bạ đa ngành Đà Nẵng (thẩm mỹ, nail, spa, xe ghép, nội thất, ẩm thực, khách sạn... trừ Nha khoa)."""
        wp_sites = [
            ("TOP10DN", "https://top10danang.com"),
            ("TOPLISTDN", "https://toplistdanang.com"),
            ("TOPDNAZ", "https://topdanangaz.com"),
        ]
        added_total = 0

        for tag, base in wp_sites:
            if is_scan_budget_exhausted(session_start):
                break
            cursor_key = f"wp:{base}"
            page = max(1, int(self._root_page_cursor.get(cursor_key, 1)))

            for _ in range(pages_per_site):
                if is_scan_budget_exhausted(session_start):
                    break
                api_url = f"{base}/wp-json/wp/v2/posts?per_page=12&page={page}"
                print(f"\n🌐 [{tag}] Danh bạ đa ngành trang {page}: {api_url}")
                try:
                    resp = self.client.get(api_url)
                    if resp.status_code != 200 or not resp.text or not resp.text.strip().startswith("["):
                        self._root_page_cursor[cursor_key] = 1
                        self._save_cursors()
                        break
                    posts = json.loads(resp.text)
                    if not posts:
                        self._root_page_cursor[cursor_key] = 1
                        self._save_cursors()
                        break

                    check_urls = []
                    for p in posts:
                        link = (p.get("link") or "").strip()
                        if link:
                            check_urls.append(link)
                            check_urls.append(f"{link}#s1")
                    known_urls = database.get_known_urls(check_urls)

                    for p in posts:
                        if is_scan_budget_exhausted(session_start):
                            break
                        link = (p.get("link") or "").strip()
                        if not link or link[:512] in known_urls or f"{link}#s1"[:512] in known_urls:
                            continue
                        raw_title = (p.get("title") or {}).get("rendered", "")
                        title = clean_unicode_text(BeautifulSoup(raw_title, "html.parser").get_text(" ", strip=True))
                        if is_dental_contact(title, "", "", link):
                            continue

                        content_html = (p.get("content") or {}).get("rendered", "")
                        if not content_html:
                            continue
                        pub_date = parse_phongtro123_datetime(p.get("date") or "")
                        sections = _split_wp_sections(content_html)
                        sec_submitted = 0
                        for sec_idx, (heading, sec_text) in enumerate(sections, 1):
                            if is_scan_budget_exhausted(session_start):
                                break
                            if not PHONE_RE.search(sec_text):
                                continue
                            if is_dental_contact(f"{title}\n{heading}\n{sec_text}", sec_text, heading, link):
                                continue
                            sec_url = f"{link}#s{sec_idx}"
                            contact_label = heading or _clean_section_heading(title) or title[:50]
                            text_blob = f"Đà Nẵng\n{title}\n{contact_label}\n{sec_text[:900]}"
                            added_total += self._submit_web_contact(
                                text_blob=text_blob,
                                addr=f"{contact_label} - Đà Nẵng" if contact_label else title[:95],
                                durl=sec_url,
                                name=contact_label,
                                published_at=pub_date or FALLBACK_OLD_TS,
                                source_label=f"Đa ngành ĐN ({tag})",
                                label=f"[{tag} p{page}]",
                            )
                            sec_submitted += 1
                            if sec_submitted >= 20:
                                break

                    page += 1
                    self._root_page_cursor[cursor_key] = page
                    self._save_cursors()
                    time.sleep(0.35)
                except Exception as e:
                    print(f"  ⚠️ Lỗi tải {api_url}: {e}")
                    break

        return added_total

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
        )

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
            ],
        )
        added_total = 0
        for root in roots:
            if is_scan_budget_exhausted(session_start):
                break
            page = max(1, int(self._root_page_cursor.get(root, 1)))
            for _ in range(3):
                if is_scan_budget_exhausted(session_start):
                    break
                page_url = self._page_url(root, page)
                print(f"\n🌐 [GULAND BĐS] Trang {page}: {page_url}")
                try:
                    resp = self.client.get(page_url)
                    if resp.status_code != 200 or not resp.text:
                        self._root_page_cursor[root] = 1
                        self._save_cursors()
                        break
                    soup = BeautifulSoup(resp.text, "html.parser")
                    cards = soup.select("a.call-post[data-phone]")
                    if not cards:
                        self._root_page_cursor[root] = 1
                        self._save_cursors()
                        break

                    seen_local = set()
                    candidates = []
                    for a in cards:
                        raw_phone = (a.get("data-phone") or "").strip()
                        digits = re.sub(r"\D+", "", raw_phone)
                        if not digits or digits in GULAND_EXCLUDED_PHONES or digits in seen_local:
                            continue
                        seen_local.add(digits)
                        post_id = (a.get("data-id") or "").strip()
                        raw_txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                        clean_name = re.sub(r"\s+\d+\s*(?:phút|giờ|ngày|tuần|tháng)\s*trước.*$", "", raw_txt, flags=re.I).strip()
                        clean_name = re.sub(r"\s*0\d+\*+.*$", "", clean_name).strip()[:50]
                        durl = f"https://guland.vn/post/{post_id}" if post_id else f"{page_url}#p{digits}"
                        candidates.append((durl, clean_name, raw_phone))

                    known_urls = database.get_known_urls([c[0] for c in candidates])
                    fresh = [c for c in candidates if c[0][:512] not in known_urls]
                    print(f"  📋 Tìm thấy {len(candidates)} liên hệ BĐS ({len(fresh)} mới)")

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
                            label=f"[GULAND p{page}:{idx}]",
                        )

                    page += 1
                    self._root_page_cursor[root] = page
                    self._save_cursors()
                    time.sleep(0.35)
                except Exception as e:
                    print(f"  ⚠️ Lỗi tải {page_url}: {e}")
                    break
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
            max_fresh_per_root=20,
            max_pages_per_root=6,
            page_mode="trang_path",
        )

    def quet_vieclamdanang_list(self, list_urls: List[str], session_start: float = 0.0) -> int:
        roots = self._extract_portal_roots(
            list_urls,
            "vieclamdanang.vn",
            ["https://vieclamdanang.vn/viec-lam"],
        )
        return self._scan_portal_unlimited(
            roots=roots,
            portal_tag="VIECLAMDN",
            link_regex=r"https://vieclamdanang\.vn/viec-lam/[^\"'<> ]+-\d+\.html",
            process_fn=self._process_vieclamdanang_detail_url,
            session_start=session_start,
            max_fresh_per_root=25,
            max_pages_per_root=6,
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
            link_regex=r"https://phongtro123\.com/[^\"'<> ]+-pr\d+\.html",
            process_fn=self._process_phongtro123_detail_url,
            session_start=session_start,
            max_fresh_per_root=20,
            max_pages_per_root=6,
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
        )

    def quet_osm_danang(self) -> int:
        return 0

    def _build_extended_web_dorks(self, base_dorks: List[str]) -> List[str]:
        industries = [
            "bất động sản", "nhà đất", "xe ghép", "thuê xe", "thẩm mỹ", "nail",
            "nối mi", "phun xăm", "spa", "salon tóc", "nội thất", "điện lạnh",
            "chuyển nhà", "xây dựng", "khách sạn", "homestay", "nhà hàng", "cafe",
            "hoa tươi", "cưới hỏi", "chụp ảnh", "thú cưng", "sửa xe", "rèm cửa",
            "nhôm kính", "chống thấm", "camera", "in ấn", "tuyển dụng", "thanh lý",
        ]
        prefixes = [
            "0905", "0935", "090", "091", "093", "096", "097", "098",
            "089", "088", "086", "070", "076", "077", "079", "035", "038", "039",
        ]
        out = list(base_dorks)
        seen = set(out)
        for ind in industries:
            for p in random.sample(prefixes, min(3, len(prefixes))):
                q = f'"Đà Nẵng" "{ind}" "{p}" -nha-khoa'
                if q not in seen:
                    seen.add(q)
                    out.append(q)
        random.shuffle(out)
        return out

    def quet_web_dorks(self, dorks: List[str], session_start: float = 0.0, max_dorks_per_pass: int = 20) -> int:
        if not HAS_DDGS or not dorks:
            return 0
        added_total = 0
        seen_urls = set()
        for dork in self._build_extended_web_dorks(dorks)[:max_dorks_per_pass]:
            if is_scan_budget_exhausted(session_start):
                break
            print(f"\n🔍 [TÌM ĐA NGÀNH ĐN] {dork}")
            try:
                with DDGS(timeout=10, verify=False) as ddgs:
                    for backend in ("google", "yandex", "bing"):
                        if is_scan_budget_exhausted(session_start):
                            break
                        try:
                            hits = list(ddgs.text(dork, backend=backend, region="vn-vi", max_results=20))
                        except Exception:
                            hits = []
                        for r in hits:
                            if is_scan_budget_exhausted(session_start):
                                break
                            href = (r.get("href") or "").strip()
                            if not href or href in seen_urls or is_dental_contact(r.get("title", ""), r.get("body", ""), "", href):
                                continue
                            seen_urls.add(href)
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
                            if re.search(r"vieclamdanang\.vn/viec-lam/.*-\d+\.html", href):
                                try:
                                    added_total += self._process_vieclamdanang_detail_url(href, "[DDGS]")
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
                                source_label="Web Đa ngành",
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
                time.sleep(0.8)
            except Exception as e:
                print(f"  ⚠️ Lỗi search '{dork}': {e}")
        return added_total

    def chay(self):
        print("=" * 65)
        print("🚀 KHỞI ĐỘNG BOT ĐA NGÀNH ĐÀ NẴNG (TRỪ NHA KHOA)")
        print(f"📡 Backend Endpoint: {BACKEND_API_URL}")
        print("=" * 65)

        session_start = time.time()
        pass_idx = 0
        while not is_scan_budget_exhausted(session_start):
            pass_idx += 1
            sources = config.load_crawler_sources()
            web_urls = sources.get("web_urls") or config.DEFAULT_WEB_URLS
            web_dorks = sources.get("web_dorks") or config.DEFAULT_WEB_DORKS

            tong_moi = 0
            # 1. Danh bạ đa ngành Đà Nẵng (thẩm mỹ, nail, spa, xe ghép, nhà hàng, khách sạn, nội thất...)
            tong_moi += self.quet_danang_wp_directories(session_start=session_start, pages_per_site=2)
            # 2. Bất động sản Đà Nẵng (BDS123, Guland, Alonhadat)
            if not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_guland_list(web_urls, session_start=session_start)
            if not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_bds123_list(web_urls, session_start=session_start)
            if not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_alonhadat_list(web_urls, session_start=session_start)
            # 3. Việc làm & doanh nghiệp đa ngành Đà Nẵng
            if not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_vieclamdanang_list(web_urls, session_start=session_start)
            # 4. Phòng trọ & nhà thuê Đà Nẵng
            if not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_tromoi_list(web_urls, session_start=session_start)
            if not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_thuephongtro_list(web_urls, session_start=session_start)
            if not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_phongtro123_list(web_urls, session_start=session_start)
            # 5. Tìm kiếm đa ngành trên công cụ tìm kiếm (xoay vòng)
            if sources.get("enable_ddgs_search", True) and not is_scan_budget_exhausted(session_start):
                tong_moi += self.quet_web_dorks(web_dorks, session_start=session_start, max_dorks_per_pass=20)

            print(f"\n🔄 Xong vòng Web đa ngành #{pass_idx} (+{tong_moi} SĐT mới). Kiểm tra thời gian quét còn lại...")
            if is_scan_budget_exhausted(session_start):
                break
            time.sleep(8)

        print("\n⏱️ Đã hết thời gian quét cấu hình — Bot Web dừng phiên.")
        while is_scan_budget_exhausted(session_start):
            time.sleep(3)


if __name__ == "__main__":
    WebAndOSMPhoneCrawler().chay()
