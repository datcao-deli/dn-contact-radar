import json
import os
import random
import re
import sys
import time
import urllib.parse
from datetime import datetime
from typing import Dict, List, Tuple

import requests
from bs4 import BeautifulSoup

try:
    from ddgs import DDGS
    HAS_DDGS = True
except ImportError:
    HAS_DDGS = False

import config
from crawler_service import is_scan_budget_exhausted
from utils import create_http_client, extract_danang_phones_from_text, is_dental_contact

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

BACKEND_API_URL = os.getenv(
    "BACKEND_API_URL",
    f"http://127.0.0.1:{config.PORT}/api/crawler/posts",
)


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
    Trích xuất bài viết từ HTML SSR công khai của nhóm Facebook (comet_sections).
    Không sử dụng cookie/đăng nhập; trả về (posts, is_login_gated).
    """
    if not html_str:
        return [], False

    soup = BeautifulSoup(html_str, "html.parser")
    group_title = soup.title.string.strip() if soup.title and soup.title.string else ""
    posts_by_id: Dict[str, Dict[str, str]] = {}

    for s in soup.find_all("script", {"type": "application/json"}):
        txt = s.string or ""
        if "post_id" not in txt or "message" not in txt:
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
                            b = o.get("body")
                            if isinstance(b, dict) and isinstance(b.get("text"), str) and b["text"].strip():
                                t = b["text"].strip()
                                if t not in msg_parts:
                                    msg_parts.append(t)
                            for v in o.values():
                                if isinstance(v, (dict, list)):
                                    find_msgs(v)
                        elif isinstance(o, list):
                            for v in o:
                                find_msgs(v)

                    find_msgs(cs)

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
                        }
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


class FacebookPublicPhoneCrawler:
    def __init__(self):
        self.client = create_http_client(timeout=15, cookie_store=False)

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
            r = requests.post(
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

    def quet_nhom_cong_khai(self, group_raw: str) -> Tuple[int, int]:
        slug = extract_group_slug(group_raw)
        if not slug:
            return 0, 0

        base_url = f"https://www.facebook.com/groups/{slug}/"
        print(f"\n🚀 [NHÓM FB CÔNG KHAI] Đang quét: {slug}")
        seen_urls = set()
        new_phones_total = 0
        matched_posts_total = 0

        for view_url in (f"{base_url}?sorting_setting=CHRONOLOGICAL",):
            try:
                resp = self.client.get(view_url)
                if resp.status_code != 200 or not resp.text:
                    continue

                posts, is_gated = extract_public_group_posts(resp.text, base_url)
                if is_gated and not posts:
                    if "CHRONOLOGICAL" in view_url:
                        print(f"  🔒 Nhóm '{slug}' yêu cầu đăng nhập hoặc riêng tư — bỏ qua (không vượt rào).")
                        return 0, 0
                    break

                posts.sort(key=lambda item: item.get("time") or "", reverse=True)

                for p in posts:
                    if p["url"] in seen_urls:
                        continue
                    seen_urls.add(p["url"])

                    phones = extract_danang_phones_from_text(
                        text=p["text"],
                        source_label="Facebook Group",
                        source_url=p["url"],
                        author=p["author"],
                        context_hint=f"{p.get('group_title', '')} {slug}",
                        only_danang=True,
                    )
                    if not phones:
                        continue

                    matched_posts_total += 1
                    res = self.gui_bai_viet_ve_backend(
                        text=f"[{p.get('group_title') or slug}]\n{p['text']}",
                        source_ref=slug,
                        post_url=p["url"],
                        author=p["author"],
                        created_time=p["time"] or "2000-01-01 00:00:00",
                    )
                    added = int(res.get("added_phones", 0))
                    new_phones_total += added
                    if added > 0:
                        nums = ", ".join(x["phone"] for x in phones)
                        print(f"  ✅ +{added} SĐT mới ({nums}) | {p['author']} | {p['url']}")
            except Exception as e:
                print(f"  ⚠️ Lỗi quét {slug}: {e}")

        if matched_posts_total == 0:
            print(f"  ℹ️ Không tìm thấy bài mới chứa SĐT Đà Nẵng tại {slug}.")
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
                d = f'site:facebook.com/groups "Đà Nẵng" "{phrase}" "{p}" -nha-khoa'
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

                            # Chỉ đọc snippet công khai từ công cụ tìm kiếm để tránh bị Meta rate-limit IP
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

    def chay(self):
        print("=" * 65)
        print("🚀 KHỞI ĐỘNG BOT FACEBOOK CÔNG KHAI (KHÔNG GIỚI HẠN BÀI)")
        print(f"📡 Backend Endpoint: {BACKEND_API_URL}")
        print("🔓 Chế độ: Chỉ quét nhóm công khai & kết quả index (không dùng cookie/không vượt rào)")
        print("=" * 65)

        session_start = time.time()
        pass_idx = 0
        while not is_scan_budget_exhausted(session_start):
            pass_idx += 1
            sources = config.load_crawler_sources()
            groups = sources.get("fb_groups") or config.DEFAULT_FB_GROUPS
            dorks = sources.get("fb_dorks") or config.DEFAULT_FB_DORKS
            enable_ddgs = bool(sources.get("enable_ddgs_search", True))

            tong_sdt_moi = 0
            tong_bai_match = 0
            scanned_slugs = set()

            for grp in groups:
                if is_scan_budget_exhausted(session_start):
                    break
                slug = extract_group_slug(grp)
                if not slug or slug in scanned_slugs:
                    continue
                scanned_slugs.add(slug)
                new_p, posts_cnt = self.quet_nhom_cong_khai(slug)
                tong_sdt_moi += new_p
                tong_bai_match += posts_cnt
                time.sleep(1.0)

            if enable_ddgs and not is_scan_budget_exhausted(session_start):
                new_p, posts_cnt = self.quet_search_cong_khai(
                    dorks, scanned_slugs, limit_per_dork=25, session_start=session_start
                )
                tong_sdt_moi += new_p
                tong_bai_match += posts_cnt

            print(
                f"\n🔄 Xong vòng Facebook #{pass_idx} ({tong_sdt_moi} SĐT mới / {tong_bai_match} bài)."
            )
            if is_scan_budget_exhausted(session_start):
                break
            time.sleep(10)

        print("\n⏱️ Đã hết thời gian quét cấu hình — Bot Facebook dừng phiên.")
        while is_scan_budget_exhausted(session_start):
            time.sleep(3)


if __name__ == "__main__":
    crawler = FacebookPublicPhoneCrawler()
    crawler.chay()
