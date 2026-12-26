import json
import os
import random
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

try:
    from ddgs import DDGS
    HAS_DDGS = True
except ImportError:
    HAS_DDGS = False

import config
from crawler_service import is_scan_budget_exhausted
from utils import (
    create_http_client,
    extract_danang_phones_from_text,
    has_danang_signal,
    has_other_city_signal,
    is_dental_contact,
)

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

IS_RENDER = bool(os.getenv("RENDER"))
BACKEND_API_URL = os.getenv(
    "BACKEND_API_URL",
    f"http://127.0.0.1:{config.PORT}/api/crawler/posts",
)


def parse_fb_cookies(raw: str) -> List[str]:
    """Hỗ trợ 1 hoặc nhiều cookie Facebook (mỗi dòng 1 cookie acc phụ) để chia cho từng luồng worker."""
    if not raw:
        return []
    cookies: List[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if s and "=" in s and s not in cookies:
            cookies.append(s)
    return cookies


def extract_group_slug(raw_item: str) -> str:
    s = (raw_item or "").strip()
    if not s:
        return ""
    m = re.search(r"facebook\.com/groups/([^/?#]+)", s, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip()
    if s.lower().startswith("http://") or s.lower().startswith("https://") or "/" in s or "." in s:
        return ""
    return s.strip("/ ")


def extract_public_group_posts(html_str: str, base_group_url: str) -> Tuple[List[Dict[str, str]], bool]:
    """
    Trích xuất bài viết và bình luận đính kèm từ HTML SSR của Facebook (comet_sections).
    Trả về (items, is_login_gated).
    """
    if not html_str:
        return [], False

    soup = BeautifulSoup(html_str, "html.parser")
    group_title = soup.title.string.strip() if soup.title and soup.title.string else ""
    posts_by_id: Dict[str, Dict[str, str]] = {}

    for s in soup.find_all("script", {"type": "application/json"}):
        txt = s.string or ""
        if "post_id" not in txt and "comment_rendering_instance" not in txt and "display_comments" not in txt:
            continue
        if "message" not in txt and "\"body\"" not in txt:
            continue
        try:
            data = json.loads(txt)
        except Exception:
            continue

        def walk(obj):
            if isinstance(obj, dict):
                if "post_id" in obj and isinstance(obj.get("comet_sections"), dict):
                    pid = str(obj.get("post_id"))
                    cs = obj["comet_sections"]
                    msg_parts: List[str] = []

                    def find_msgs(o):
                        if isinstance(o, dict):
                            m = o.get("message")
                            if isinstance(m, dict) and isinstance(m.get("text"), str) and m["text"].strip():
                                t = m["text"].strip()
                                if t not in msg_parts:
                                    msg_parts.append(t)
                            for v in o.values():
                                if isinstance(v, (dict, list)):
                                    find_msgs(v)
                        elif isinstance(o, list):
                            for v in o:
                                find_msgs(v)

                    find_msgs(cs.get("content") or cs)

                    actor = ""

                    def find_actor(o):
                        nonlocal actor
                        if actor:
                            return
                        if isinstance(o, dict):
                            actors = o.get("actors")
                            if isinstance(actors, list) and actors:
                                a0 = actors[0]
                                if isinstance(a0, dict) and a0.get("name"):
                                    actor = a0["name"]
                                    return
                            for v in o.values():
                                if isinstance(v, (dict, list)):
                                    find_actor(v)
                        elif isinstance(o, list):
                            for v in o:
                                find_actor(v)

                    find_actor(cs)

                    ctime = 0

                    def find_time(o):
                        nonlocal ctime
                        if ctime:
                            return
                        if isinstance(o, dict):
                            if isinstance(o.get("creation_time"), int):
                                ctime = o["creation_time"]
                                return
                            for v in o.values():
                                if isinstance(v, (dict, list)):
                                    find_time(v)
                        elif isinstance(o, list):
                            for v in o:
                                find_time(v)

                    find_time(cs)

                    plink = (
                        obj.get("permalink_url")
                        or obj.get("url")
                        or f"{base_group_url.rstrip('/')}/posts/{pid}/"
                    )
                    plink = plink.replace("web.facebook.com", "www.facebook.com")

                    combined_msg = "\n".join(msg_parts).strip()
                    if combined_msg and pid and pid not in posts_by_id:
                        pub_time = ""
                        if ctime:
                            try:
                                pub_time = datetime.fromtimestamp(ctime).strftime("%Y-%m-%d %H:%M:%S")
                            except Exception:
                                pub_time = ""
                        posts_by_id[pid] = {
                            "post_id": pid,
                            "group_title": group_title,
                            "author": actor or "Thành viên Facebook",
                            "text": combined_msg,
                            "url": plink,
                            "time": pub_time,
                            "is_comment": False,
                            "parent_text": "",
                        }

                    # Trích xuất bình luận đính kèm trong comet_sections.feedback (giữ đúng tên người bình luận)
                    def find_comments(o):
                        if isinstance(o, dict):
                            body = o.get("body")
                            auth = o.get("author")
                            if (
                                isinstance(body, dict)
                                and isinstance(body.get("text"), str)
                                and body["text"].strip()
                                and isinstance(auth, dict)
                                and isinstance(auth.get("name"), str)
                                and auth["name"].strip()
                            ):
                                c_txt = body["text"].strip()
                                c_auth = auth["name"].strip()
                                cid = str(o.get("legacy_fbid") or o.get("id") or abs(hash((pid, c_auth, c_txt))))
                                key = f"{pid}#c_{cid}"
                                if key not in posts_by_id:
                                    c_ts = o.get("created_time")
                                    c_time_str = ""
                                    if isinstance(c_ts, int):
                                        try:
                                            c_time_str = datetime.fromtimestamp(c_ts).strftime("%Y-%m-%d %H:%M:%S")
                                        except Exception:
                                            c_time_str = ""
                                    sep = "&" if "?" in plink else "?"
                                    c_url = f"{plink}{sep}comment_id={cid}" if cid.isdigit() else plink
                                    posts_by_id[key] = {
                                        "post_id": key,
                                        "group_title": group_title,
                                        "author": c_auth,
                                        "text": c_txt,
                                        "url": c_url,
                                        "time": c_time_str,
                                        "is_comment": True,
                                        "parent_text": combined_msg[:260],
                                    }
                            for v in o.values():
                                if isinstance(v, (dict, list)):
                                    find_comments(v)
                        elif isinstance(o, list):
                            for v in o:
                                find_comments(v)

                    find_comments(cs.get("feedback") or cs)

                for v in obj.values():
                    if isinstance(v, (dict, list)):
                        walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        walk(data)

    if posts_by_id:
        return list(posts_by_id.values()), False

    low_title = group_title.lower()
    low_head = html_str[:8000].lower()
    is_gated = (
        "log in" in low_title
        or "đăng nhập" in low_title
        or ("login" in low_head and "comet_sections" not in html_str)
    )
    return [], is_gated


def extract_mbasic_group_posts(html_str: str, base_group_url: str) -> List[Dict[str, str]]:
    """Trích xuất bài viết từ HTML mbasic.facebook.com khi chạy kèm cookie acc phụ."""
    if not html_str:
        return []
    soup = BeautifulSoup(html_str, "html.parser")
    group_title = soup.title.string.strip() if soup.title and soup.title.string else ""
    posts: List[Dict[str, str]] = []
    seen_urls = set()
    for art in soup.select("article, div[role='article']"):
        txt = art.get_text("\n", strip=True)
        if not txt or len(txt) < 15:
            continue
        author_el = art.select_one("h3 a, strong a, h3, strong")
        author = author_el.get_text(" ", strip=True)[:60] if author_el else "Thành viên Facebook"
        plink = base_group_url
        for a in art.select("a[href]"):
            href = a.get("href") or ""
            if "/permalink/" in href or "story_fbid=" in href or "/posts/" in href:
                plink = urllib.parse.urljoin("https://www.facebook.com", href.split("&")[0])
                break
        if plink in seen_urls:
            continue
        seen_urls.add(plink)
        posts.append({
            "post_id": plink,
            "group_title": group_title,
            "author": author,
            "text": txt[:2000],
            "url": plink,
            "time": "",
            "is_comment": False,
            "parent_text": "",
        })
    return posts


def extract_mbasic_post_comments(
    html_str: str,
    post_url: str,
    group_title: str = "",
    parent_text: str = "",
) -> Tuple[List[Dict[str, str]], Optional[str]]:
    """Trích xuất danh sách bình luận + link trang bình luận kế tiếp từ trang bài viết mbasic.facebook.com."""
    if not html_str:
        return [], None
    soup = BeautifulSoup(html_str, "html.parser")
    comments: List[Dict[str, str]] = []
    seen = set()

    # Mỗi bình luận trên mbasic nằm trong div có id dạng số (comment_id) kèm thẻ h3 chứa tên người bình luận
    for div in soup.find_all("div", id=re.compile(r"^\d{6,}$")):
        cid = div.get("id", "")
        h3 = div.find("h3")
        if not h3:
            continue
        author = h3.get_text(" ", strip=True)[:60]
        if not author:
            continue
        parts: List[str] = []
        for child in div.find_all("div", recursive=False):
            t = child.get_text(" ", strip=True)
            if not t or t == author:
                continue
            # Bỏ thanh hành động (Thích · Trả lời · Báo cáo)
            if re.fullmatch(r"(?:Thích|Like|Trả lời|Reply|Báo cáo|Report|Thêm|More|·|\d+\s*(?:giờ|phút|ngày|tuần|h|m|d)|\s)+", t, flags=re.I):
                continue
            parts.append(t)
        c_txt = "\n".join(parts).strip()
        if not c_txt:
            full = div.get_text("\n", strip=True)
            c_txt = full.replace(author, "", 1).strip()
        if not c_txt or len(c_txt) < 4:
            continue
        sig = (cid, author, c_txt[:80])
        if sig in seen:
            continue
        seen.add(sig)
        sep = "&" if "?" in post_url else "?"
        c_url = f"{post_url}{sep}comment_id={cid}"
        comments.append({
            "post_id": f"{post_url}#c_{cid}",
            "group_title": group_title,
            "author": author,
            "text": c_txt[:1500],
            "url": c_url,
            "time": "",
            "is_comment": True,
            "parent_text": parent_text[:260],
        })

    next_url: Optional[str] = None
    for a in soup.find_all("a", href=True):
        label = a.get_text(" ", strip=True).lower()
        if any(k in label for k in ("xem thêm bình luận", "view more comments", "bình luận trước", "previous comments")):
            next_url = urllib.parse.urljoin("https://mbasic.facebook.com", a["href"])
            break
    return comments, next_url


def _to_mbasic_url(url: str) -> str:
    return re.sub(r"^https?://(?:www|web|m)\.facebook\.com", "https://mbasic.facebook.com", url, flags=re.I)


class FacebookPublicPhoneCrawler:
    def __init__(self):
        self._tls = threading.local()
        self._state_lock = threading.Lock()
        self._scanned_comment_urls: set = set()
        self._checkpoint_cookies: Dict[str, float] = {}
        self._mbasic_broken: bool = False

    def _cookie_uid(self, fb_cookie: str) -> str:
        m = re.search(r"c_user=(\d+)", fb_cookie or "")
        return m.group(1) if m else "cookie"

    def _is_cookie_on_cooldown(self, fb_cookie: str) -> bool:
        if not fb_cookie:
            return False
        with self._state_lock:
            return time.time() < self._checkpoint_cookies.get(fb_cookie, 0.0)

    def _mark_cookie_checkpoint(self, fb_cookie: str, worker_tag: str) -> None:
        if not fb_cookie:
            return
        now = time.time()
        with self._state_lock:
            already = now < self._checkpoint_cookies.get(fb_cookie, 0.0)
            self._checkpoint_cookies[fb_cookie] = now + 1800.0
        if not already:
            uid = self._cookie_uid(fb_cookie)
            print(
                f"  🚨 [{worker_tag}] Cookie acc phụ (c_user={uid}) đang bị Facebook CHECKPOINT — "
                f"tạm nghỉ cookie này 30 phút (vào trình duyệt mở khóa hoặc dán cookie acc phụ khác trong Nguồn & Nhật ký)!",
                flush=True,
            )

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

    def gui_bai_viet_ve_backend(
        self,
        text: str,
        source_ref: str = "",
        post_url: str = "",
        author: str = "",
        created_time: str = "",
    ) -> dict:
        payload = {
            "noi_dung_tho": text,
            "nguon": "facebook",
            "source_ref": source_ref,
            "post_url": post_url,
            "author": author,
            "thoi_gian_tao": created_time or "2000-01-01 00:00:00",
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
            print(f"⚠️ Backend trả HTTP {r.status_code} ({BACKEND_API_URL}): {r.text[:160]}")
            return {"status": "err", "added_phones": 0}
        except Exception as e:
            print(f"⚠️ Lỗi gửi dữ liệu về Backend ({BACKEND_API_URL}): {e}")
            return {"status": "err", "added_phones": 0}

    def _submit_fb_item(
        self, item: Dict[str, str], slug: str, worker_tag: str = "FB"
    ) -> Tuple[int, int]:
        is_comment = bool(item.get("is_comment"))
        parent_text = item.get("parent_text") or ""
        gtitle = item.get("group_title") or slug
        parent_ctx = f"{gtitle} {slug} {parent_text}"
        dn_prefix = "Đà Nẵng " if (has_danang_signal(parent_ctx) and not has_other_city_signal(parent_text)) else ""
        ctx_hint = f"{dn_prefix}{gtitle} {slug} {parent_text[:160]}".strip()

        phones = extract_danang_phones_from_text(
            text=item["text"],
            source_label="Facebook Comment" if is_comment else "Facebook Group",
            source_url=item["url"],
            author=item["author"],
            context_hint=ctx_hint,
            only_danang=True,
        )
        if not phones:
            return 0, 0

        tag = f"[{gtitle} · Bình luận]" if is_comment else f"[{gtitle}]"
        body_to_save = f"{dn_prefix}{tag}\n{item['text']}".strip()
        res = self.gui_bai_viet_ve_backend(
            text=body_to_save,
            source_ref=f"{slug} (bình luận)" if is_comment else slug,
            post_url=item["url"],
            author=item["author"],
            created_time=item.get("time") or "2000-01-01 00:00:00",
        )
        added = int(res.get("added_phones", 0))
        if added > 0:
            nums = ", ".join(x["phone"] for x in phones)
            icon = "💬 ✅" if is_comment else "✅"
            kind = "từ bình luận" if is_comment else "mới"
            print(f"  [{worker_tag}] {icon} +{added} SĐT {kind} ({nums}) | {item['author']} | {item['url']}")
        return added, 1

    def quet_binh_luan_bai_viet(
        self,
        post: Dict[str, str],
        slug: str,
        fb_cookie: str = "",
        max_pages: int = 5,
        worker_tag: str = "FB",
    ) -> Tuple[int, int]:
        post_url = (post.get("url") or "").strip()
        if not post_url:
            return 0, 0
        if not any(seg in post_url for seg in ("/posts/", "/permalink/", "story_fbid=")):
            return 0, 0
        with self._state_lock:
            if post_url in self._scanned_comment_urls:
                return 0, 0
            if len(self._scanned_comment_urls) >= 1200:
                self._scanned_comment_urls.clear()
            self._scanned_comment_urls.add(post_url)

        req_headers = {"Cookie": fb_cookie} if fb_cookie else None
        added_total = 0
        matched_total = 0
        gtitle = post.get("group_title") or slug
        parent_text = post.get("text") or ""
        found_any_comment = False

        # 1. Nếu có cookie và mbasic chưa bị FB tắt -> đọc các trang bình luận trên mbasic
        if fb_cookie and not self._mbasic_broken:
            cur_url: Optional[str] = _to_mbasic_url(post_url)
            for _ in range(max_pages):
                if not cur_url:
                    break
                try:
                    resp = self.client.get(cur_url, headers=req_headers)
                    if resp.status_code != 200 or not resp.text:
                        break
                    if len(resp.text) < 12000 and ("<title>lỗi</title>" in resp.text.lower() or "<title>error</title>" in resp.text.lower()):
                        self._mbasic_broken = True
                        break
                    comments, next_url = extract_mbasic_post_comments(resp.text, post_url, gtitle, parent_text)
                    if comments:
                        found_any_comment = True
                    for c_item in comments:
                        a, m = self._submit_fb_item(c_item, slug, worker_tag=worker_tag)
                        added_total += a
                        matched_total += m
                    cur_url = next_url if next_url != cur_url else None
                    if cur_url:
                        time.sleep(0.35)
                except Exception:
                    break

        # 2. Mở trang bài viết www.facebook.com đọc bình luận SSR nhúng
        if not fb_cookie or not found_any_comment:
            try:
                resp = self.client.get(post_url, headers=req_headers) if req_headers else self.client.get(post_url)
                if resp.status_code == 200 and resp.text:
                    items, _ = extract_public_group_posts(resp.text, f"https://www.facebook.com/groups/{slug}/")
                    for c_item in items:
                        if not c_item.get("is_comment"):
                            continue
                        if not c_item.get("parent_text"):
                            c_item["parent_text"] = parent_text[:260]
                        a, m = self._submit_fb_item(c_item, slug, worker_tag=worker_tag)
                        added_total += a
                        matched_total += m
            except Exception:
                pass
        return added_total, matched_total

    def quet_nhom_cong_khai(
        self,
        group_raw: str,
        fb_cookie: str = "",
        worker_tag: str = "FB",
        session_start: float = 0.0,
    ) -> Tuple[int, int]:
        slug = extract_group_slug(group_raw)
        if not slug:
            return 0, 0
        if fb_cookie and self._is_cookie_on_cooldown(fb_cookie):
            return 0, 0

        base_url = f"https://www.facebook.com/groups/{slug}/"
        mode_tag = f"{worker_tag}·COOKIE" if fb_cookie else f"{worker_tag}·CÔNG KHAI"
        print(f"\n🚀 [{mode_tag}] Quét bài + bình luận ngay: {slug}")
        seen_urls = set()
        new_phones_total = 0
        matched_posts_total = 0
        req_headers = {"Cookie": fb_cookie} if fb_cookie else None
        urls_to_try = [f"{base_url}?sorting_setting=CHRONOLOGICAL"]
        if fb_cookie and not self._mbasic_broken:
            urls_to_try.append(f"https://mbasic.facebook.com/groups/{slug}")

        mbasic_pages_left = 2 if (fb_cookie and not self._mbasic_broken) else 0

        while urls_to_try:
            if session_start and is_scan_budget_exhausted(session_start):
                break
            view_url = urls_to_try.pop(0)
            try:
                resp = self.client.get(view_url, headers=req_headers) if req_headers else self.client.get(view_url)
                if resp.status_code != 200 or not resp.text:
                    continue

                if "mbasic.facebook.com" in view_url:
                    if len(resp.text) < 12000 and ("<title>lỗi</title>" in resp.text.lower() or "<title>error</title>" in resp.text.lower()):
                        self._mbasic_broken = True
                        continue
                    posts = extract_mbasic_group_posts(resp.text, base_url)
                    is_gated = not posts and ("login" in resp.text[:4000].lower())
                    if posts and mbasic_pages_left > 1:
                        mbasic_pages_left -= 1
                        soup_pg = BeautifulSoup(resp.text, "html.parser")
                        for a_more in soup_pg.find_all("a", href=True):
                            lbl = a_more.get_text(" ", strip=True).lower()
                            if any(k in lbl for k in ("xem thêm bài viết", "see more posts")):
                                nxt = urllib.parse.urljoin("https://mbasic.facebook.com", a_more["href"])
                                if nxt != view_url:
                                    urls_to_try.append(nxt)
                                break
                else:
                    posts, is_gated = extract_public_group_posts(resp.text, base_url)
                    if fb_cookie and not posts and ("checkpoint" in resp.text.lower() or "/checkpoint/" in str(getattr(resp, "url", "")).lower()):
                        self._mark_cookie_checkpoint(fb_cookie, worker_tag)
                        return 0, 0

                if is_gated and not posts:
                    if not fb_cookie:
                        print(f"  [{worker_tag}] 🔒 Nhóm '{slug}' khóa đăng nhập — cần dán FB Cookie trong Nguồn & Nhật ký.")
                        return 0, 0
                    continue

                posts.sort(key=lambda item: item.get("time") or "", reverse=True)

                for p in posts:
                    if session_start and is_scan_budget_exhausted(session_start):
                        break
                    if p["url"] in seen_urls:
                        continue
                    seen_urls.add(p["url"])

                    added, matched = self._submit_fb_item(p, slug, worker_tag=worker_tag)
                    new_phones_total += added
                    matched_posts_total += matched

                    if not p.get("is_comment"):
                        c_added, c_matched = self.quet_binh_luan_bai_viet(
                            p,
                            slug,
                            fb_cookie=fb_cookie,
                            max_pages=5 if fb_cookie else 1,
                            worker_tag=worker_tag,
                        )
                        new_phones_total += c_added
                        matched_posts_total += c_matched
            except Exception as e:
                print(f"  ⚠️ [{worker_tag}] Lỗi quét {slug}: {e}")

        if matched_posts_total == 0:
            print(f"  [{worker_tag}] ℹ️ Không có bài/bình luận mới chứa SĐT Đà Nẵng tại {slug}.")
        return new_phones_total, matched_posts_total

    def fetch_public_post_text(self, url: str) -> Tuple[str, str]:
        try:
            resp = self.client.get(url)
            if resp.status_code != 200 or not resp.text:
                return "", ""
            soup = BeautifulSoup(resp.text, "html.parser")
            title = soup.title.string.strip() if soup.title and soup.title.string else ""
            og_desc = soup.find("meta", {"property": "og:description"})
            desc = og_desc.get("content", "").strip() if og_desc else ""
            msgs = re.findall(r'"message":\{"text":"((?:[^"\\]|\\.)*)"', resp.text)
            extra = []
            for m_raw in msgs[:6]:
                try:
                    decoded = json.loads(f'"{m_raw}"')
                    if decoded and decoded not in extra:
                        extra.append(decoded)
                except Exception:
                    pass
            ctime_str = ""
            m_time = re.search(r'"(?:creation_time|publish_time)":(\d{9,11})', resp.text)
            if m_time:
                try:
                    ctime_str = datetime.fromtimestamp(int(m_time.group(1))).strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    ctime_str = ""
            return "\n".join(x for x in [title, desc, "\n".join(extra)] if x).strip(), ctime_str
        except Exception:
            return "", ""

    def _build_extended_fb_dorks(self, base_dorks: List[str]) -> List[str]:
        demand_phrases = [
            "cần tìm xe ghép", "tìm xe ghép", "cần xe tiện chuyến", "cần 1 ghế", "cần 2 ghế", "ai có xe",
            "cần làm nail", "xin review nail", "tìm chỗ làm nail", "tìm chỗ nối mi", "tìm chỗ gội đầu",
            "chính chủ bán nhà", "chính chủ bán đất", "cần mua nhà", "cần mua đất", "cho thuê chính chủ",
            "thanh lý", "pass lại", "bán xe chính chủ", "tìm phòng trọ", "ở ghép",
        ]
        prefixes = [
            "0905", "0935", "090", "091", "093", "096", "097", "098",
            "089", "088", "086", "070", "076", "077", "079", "035", "038", "039",
        ]
        out = [d for d in base_dorks if d and not is_dental_contact(d)]
        seen = set(out)
        for phrase in demand_phrases:
            for p in random.sample(prefixes, min(2, len(prefixes))):
                d = f'site:facebook.com/groups "Đà Nẵng" "{phrase}" "{p}" -nha-khoa -tham-my'
                if d not in seen:
                    seen.add(d)
                    out.append(d)
        random.shuffle(out)
        return out

    def quet_search_cong_khai(
        self,
        dorks: List[str],
        already_scanned_slugs: set,
        limit_per_dork: int = 25,
        session_start: float = 0.0,
        max_dorks_per_pass: int = 8,
    ) -> Tuple[int, int]:
        if not HAS_DDGS or not dorks:
            return 0, 0
        new_phones_total = 0
        matched_posts = 0
        seen_urls = set()
        ddgs_empty_streak = 0

        for dork in self._build_extended_fb_dorks(dorks)[:max_dorks_per_pass]:
            if is_scan_budget_exhausted(session_start) or ddgs_empty_streak >= 3:
                break
            print(f"\n🔍 [SEARCH FB NHU CẦU CÁ NHÂN] {dork}")
            try:
                with DDGS(timeout=6, verify=False) as ddgs:
                    for backend in ("google", "bing", "yandex"):
                        if is_scan_budget_exhausted(session_start) or ddgs_empty_streak >= 3:
                            break
                        try:
                            results = list(ddgs.text(dork, backend=backend, region="vn-vi", max_results=limit_per_dork))
                        except Exception:
                            results = []
                        if not results:
                            ddgs_empty_streak += 1
                            if ddgs_empty_streak >= 3:
                                print("  ⏸️ Search engine đang bị giới hạn/timeout — tạm bỏ qua DDGS vòng này.")
                                break
                            continue
                        ddgs_empty_streak = 0
                        for r in results:
                            if is_scan_budget_exhausted(session_start):
                                break
                            href = (r.get("href") or "").strip()
                            if not href or "facebook.com" not in href.lower() or href in seen_urls:
                                continue
                            seen_urls.add(href)

                            title = r.get("title", "")
                            snippet = r.get("body", "")
                            if is_dental_contact(title, snippet, "", href):
                                continue
                            resolved_time = ""
                            combined = f"{title}\n{snippet}"
                            phones = extract_danang_phones_from_text(
                                text=combined,
                                source_label="Facebook Search",
                                source_url=href,
                                context_hint=title,
                                only_danang=True,
                            )
                            if not phones:
                                continue
                            matched_posts += 1
                            res = self.gui_bai_viet_ve_backend(
                                text=combined,
                                source_ref=dork,
                                post_url=href,
                                author="Facebook Public Search",
                                created_time=resolved_time or "2000-01-01 00:00:00",
                            )
                            added = int(res.get("added_phones", 0))
                            new_phones_total += added
                            if added > 0:
                                nums = ", ".join(x["phone"] for x in phones)
                                print(f"  ✅ +{added} SĐT mới ({nums}) | {href}")
                time.sleep(0.8)
            except Exception as e:
                ddgs_empty_streak += 1
                print(f"  ⚠️ Lỗi search '{dork}': {e}")

        return new_phones_total, matched_posts

    def _run_group_shard(
        self,
        worker_idx: int,
        shard_slugs: List[str],
        fb_cookie: str,
        session_start: float,
        scanned_slugs: set,
        productive_slugs: List[str],
    ) -> Tuple[int, int]:
        worker_tag = f"FB-W{worker_idx}"
        added_total = 0
        matched_total = 0
        for slug in shard_slugs:
            if is_scan_budget_exhausted(session_start):
                break
            if fb_cookie and self._is_cookie_on_cooldown(fb_cookie):
                break
            with self._state_lock:
                if slug in scanned_slugs:
                    continue
                scanned_slugs.add(slug)
            new_p, posts_cnt = self.quet_nhom_cong_khai(
                slug, fb_cookie=fb_cookie, worker_tag=worker_tag, session_start=session_start
            )
            added_total += new_p
            matched_total += posts_cnt
            if new_p > 0 or posts_cnt > 0:
                with self._state_lock:
                    if slug not in productive_slugs:
                        productive_slugs.append(slug)
                        if len(productive_slugs) > 30:
                            productive_slugs.pop(0)
            time.sleep((2.5 + random.uniform(0.0, 1.5)) if fb_cookie else 0.4)
        return added_total, matched_total

    def chay(self):
        print("=" * 65)
        print("🚀 KHỞI ĐỘNG BOT FACEBOOK ĐA LUỒNG (CHIA NHÓM + QUÉT BÌNH LUẬN NGAY TỪNG BÀI)")
        print(f"📡 Backend Endpoint: {BACKEND_API_URL}")
        print("🔓 Chế độ: Tự động chia nhóm cho nhiều worker song song (1 cookie chạy êm chống checkpoint; nhiều cookie chạy đa luồng)")
        print("=" * 65)

        session_start = time.time()
        pass_idx = 0
        productive_slugs: List[str] = []
        while not is_scan_budget_exhausted(session_start):
            pass_idx += 1
            sources = config.load_crawler_sources()
            groups = sources.get("fb_groups") or config.DEFAULT_FB_GROUPS
            raw_cookie = (sources.get("fb_cookie") or os.getenv("FB_COOKIE") or "").strip()
            cookies = parse_fb_cookies(raw_cookie)
            dorks = sources.get("fb_dorks") or config.DEFAULT_FB_DORKS
            enable_ddgs = bool(sources.get("enable_ddgs_search", True))

            raw_slugs: List[str] = []
            seen_init = set()
            for grp in groups:
                sl = extract_group_slug(grp)
                if sl and sl not in seen_init:
                    seen_init.add(sl)
                    raw_slugs.append(sl)

            if config.NODE_TOTAL > 1:
                raw_slugs.sort()
                raw_slugs = raw_slugs[config.NODE_INDEX::config.NODE_TOTAL]

            if pass_idx % 2 == 0:
                raw_slugs.reverse()
            if raw_slugs:
                offset = ((pass_idx - 1) * 11) % len(raw_slugs)
                raw_slugs = raw_slugs[offset:] + raw_slugs[:offset]
            random.shuffle(raw_slugs)

            hot = [s for s in productive_slugs if s in seen_init]
            random.shuffle(hot)
            ordered_slugs: List[str] = []
            rest = [s for s in raw_slugs if s not in set(hot[:5])]
            for idx_r, s in enumerate(rest):
                if idx_r < len(hot[:5]):
                    ordered_slugs.append(hot[idx_r])
                ordered_slugs.append(s)
            for s in hot[:5]:
                if s not in ordered_slugs:
                    ordered_slugs.append(s)

            active_cookies = [c for c in cookies if not self._is_cookie_on_cooldown(c)]
            if cookies and not active_cookies:
                print(
                    f"\n⏸️ [FB] Tất cả {len(cookies)} cookie đang nghỉ do CHECKPOINT — "
                    f"thử lại sau hoặc dán cookie acc phụ mới trong Nguồn & Nhật ký.",
                    flush=True,
                )
                if enable_ddgs and not is_scan_budget_exhausted(session_start):
                    self.quet_search_cong_khai(dorks, set(), limit_per_dork=25, session_start=session_start)
                time.sleep(120)
                continue

            env_workers = int(os.getenv("FB_WORKERS", "0") or 0)
            if env_workers > 0:
                num_workers = env_workers
            elif len(active_cookies) >= 2:
                num_workers = min(len(active_cookies), 3 if IS_RENDER else 6)
            elif len(active_cookies) == 1:
                # 1 cookie chỉ chạy 1 luồng kèm delay 2.5-4s để tránh Facebook khóa checkpoint
                num_workers = 1
            else:
                num_workers = 2 if IS_RENDER else 5
            num_workers = min(max(1, num_workers), max(1, len(ordered_slugs)))

            shards = [ordered_slugs[i::num_workers] for i in range(num_workers)]
            cookie_info = f"{len(active_cookies)}/{len(cookies)} cookie" if cookies else "chế độ công khai"
            print(
                f"\n⚡ [FB ĐA LUỒNG] Vòng #{pass_idx}: chia {len(ordered_slugs)} nhóm cho {num_workers} worker "
                f"({cookie_info}, quét bình luận ngay từng bài)..."
            )

            tong_sdt_moi = 0
            tong_bai_match = 0
            scanned_slugs: set = set()

            with ThreadPoolExecutor(max_workers=num_workers) as pool:
                futures = [
                    pool.submit(
                        self._run_group_shard,
                        idx + 1,
                        shard,
                        active_cookies[idx % len(active_cookies)] if active_cookies else "",
                        session_start,
                        scanned_slugs,
                        productive_slugs,
                    )
                    for idx, shard in enumerate(shards)
                    if shard
                ]
                for fut in as_completed(futures):
                    try:
                        a, m = fut.result()
                        tong_sdt_moi += a
                        tong_bai_match += m
                    except Exception as e:
                        print(f"  ⚠️ Lỗi worker Facebook: {e}")

            if enable_ddgs and not is_scan_budget_exhausted(session_start):
                new_p, posts_cnt = self.quet_search_cong_khai(
                    dorks, scanned_slugs, limit_per_dork=25, session_start=session_start
                )
                tong_sdt_moi += new_p
                tong_bai_match += posts_cnt

            print(
                f"\n🔄 Xong vòng Facebook #{pass_idx} ({tong_sdt_moi} SĐT mới / {tong_bai_match} bài & bình luận)."
            )
            if is_scan_budget_exhausted(session_start):
                break
            time.sleep(8)

        print("\n⏱️ Đã hết thời gian quét cấu hình — Bot Facebook dừng phiên.")
        while is_scan_budget_exhausted(session_start):
            time.sleep(3)


if __name__ == "__main__":
    crawler = FacebookPublicPhoneCrawler()
    crawler.chay()
