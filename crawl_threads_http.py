import json
import os
import random
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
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
DEFAULT_THREADS_WORKERS = max(1, int(os.getenv("THREADS_WORKERS", "2" if IS_RENDER else "4")))
BACKEND_API_URL = os.getenv(
    "BACKEND_API_URL",
    f"http://127.0.0.1:{config.PORT}/api/crawler/posts",
)


def extract_threads_posts(html_str: str) -> List[Dict[str, str]]:
    soup = BeautifulSoup(html_str, "html.parser")
    extracted: List[Dict[str, str]] = []
    seen_codes = set()

    for s in soup.find_all("script", {"type": "application/json"}):
        txt = s.string or ""
        if "thread_items" not in txt:
            continue
        try:
            data = json.loads(txt)
        except Exception:
            continue

        def walk(obj):
            if isinstance(obj, dict):
                if "thread_items" in obj and isinstance(obj["thread_items"], list):
                    for item in obj["thread_items"]:
                        post = item.get("post") or {}
                        caption = (post.get("caption") or {}).get("text", "")
                        user = (post.get("user") or {}).get("username", "")
                        code = post.get("code", "")
                        taken_at = post.get("taken_at", 0)
                        if caption and user and code and code not in seen_codes:
                            seen_codes.add(code)
                            pub_time = ""
                            if taken_at:
                                try:
                                    pub_time = datetime.fromtimestamp(int(taken_at)).strftime("%Y-%m-%d %H:%M:%S")
                                except Exception:
                                    pub_time = ""
                            extracted.append(
                                {
                                    "username": user,
                                    "text": caption,
                                    "url": f"https://www.threads.com/@{user}/post/{code}",
                                    "time": pub_time,
                                }
                            )
                for v in obj.values():
                    if isinstance(v, (dict, list)):
                        walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    if isinstance(v, (dict, list)):
                        walk(v)

        walk(data)
    extracted.sort(key=lambda item: item.get("time") or "", reverse=True)
    return extracted


class ThreadsPublicPhoneCrawler:
    def __init__(self):
        self._tls = threading.local()
        self._lock = threading.Lock()
        self._scanned_reply_urls: set = set()

    @property
    def client(self):
        cli = getattr(self._tls, "http_client", None)
        if cli is None:
            cli = create_http_client(timeout=15, cookie_store=True)
            self._tls.http_client = cli
        return cli

    @property
    def api_session(self) -> requests.Session:
        sess = getattr(self._tls, "api_session", None)
        if sess is None:
            sess = requests.Session()
            self._tls.api_session = sess
        return sess

    def gui_bai_viet_ve_backend(self, text: str, query_ref: str, post_url: str, author: str, created_time: str) -> dict:
        payload = {
            "noi_dung_tho": text,
            "nguon": "threads",
            "source_ref": query_ref,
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
            print(f"⚠️ Backend Threads trả HTTP {r.status_code} ({BACKEND_API_URL}): {r.text[:160]}")
            return {"added_phones": 0}
        except Exception as e:
            print(f"⚠️ Lỗi gửi dữ liệu Threads về Backend: {e}")
            return {"added_phones": 0}

    def quet_binh_luan_threads(
        self, post_url: str, parent_text: str, query_ref: str, worker_tag: str = "TH"
    ) -> Tuple[int, int]:
        if not post_url or "/post/" not in post_url:
            return 0, 0
        with self._lock:
            if post_url in self._scanned_reply_urls:
                return 0, 0
            if len(self._scanned_reply_urls) >= 800:
                self._scanned_reply_urls.clear()
            self._scanned_reply_urls.add(post_url)

        added_total = 0
        matched_total = 0
        dn_prefix = "Đà Nẵng " if (has_danang_signal(f"{query_ref} {parent_text}") and not has_other_city_signal(parent_text)) else ""
        try:
            resp = self.client.get(post_url)
            if resp.status_code != 200 or not resp.text:
                return 0, 0
            replies = extract_threads_posts(resp.text)
            for rep in replies:
                if rep["url"] == post_url or is_dental_contact(rep["text"], rep["text"], rep["username"], rep["url"]):
                    continue
                phones = extract_danang_phones_from_text(
                    text=rep["text"],
                    source_label="Threads Comment",
                    source_url=rep["url"],
                    author=f"@{rep['username']}",
                    context_hint=f"{dn_prefix}{query_ref} {parent_text[:160]}".strip(),
                    only_danang=True,
                )
                if not phones:
                    continue
                matched_total += 1
                res = self.gui_bai_viet_ve_backend(
                    text=f"{dn_prefix}[Bình luận Threads]\n{rep['text']}".strip(),
                    query_ref=f"{query_ref} (bình luận)",
                    post_url=rep["url"],
                    author=f"@{rep['username']}",
                    created_time=rep["time"] or "2000-01-01 00:00:00",
                )
                added = int(res.get("added_phones", 0))
                added_total += added
                if added > 0:
                    nums = ", ".join(x["phone"] for x in phones)
                    print(f"  [{worker_tag}] 💬 ✅ +{added} SĐT từ bình luận Threads ({nums}) | @{rep['username']}")
        except Exception:
            pass
        return added_total, matched_total

    def _build_extended_queries(self, base_queries: List[str]) -> List[str]:
        demand_phrases = [
            "cần tìm xe ghép", "tìm xe ghép", "cần 1 ghế", "cần làm nail",
            "xin review nail",
            "chính chủ bán nhà", "chính chủ bán đất", "cần mua nhà", "cần mua đất",
            "pass phòng", "pass lại", "thanh lý", "bán xe chính chủ", "ở ghép",
        ]
        prefixes = [
            "0905", "0935", "090", "091", "093", "096", "097", "098",
            "089", "088", "086", "070", "076", "077", "079", "035", "038", "039",
        ]
        out = [q for q in base_queries if q and not is_dental_contact(q)]
        seen = set(out)
        for phrase in demand_phrases:
            q = f"đà nẵng {phrase}"
            if q not in seen:
                seen.add(q)
                out.append(q)
        for p in prefixes:
            q = f"đà nẵng {p}"
            if q not in seen:
                seen.add(q)
                out.append(q)
        if config.NODE_TOTAL > 1:
            out.sort()
            out = out[config.NODE_INDEX::config.NODE_TOTAL]
        random.shuffle(out)
        return out

    def _run_query_shard(
        self,
        worker_idx: int,
        shard_queries: List[str],
        seen_urls: set,
        session_start: float,
    ) -> Tuple[int, int]:
        worker_tag = f"TH-W{worker_idx}"
        added_total = 0
        matched_total = 0
        ddgs_empty_streak = 0

        for q in shard_queries:
            if is_scan_budget_exhausted(session_start):
                break
            q_clean = (q or "").strip()
            if not q_clean or is_dental_contact(q_clean):
                continue
            print(f"\n🔍 [{worker_tag}] Đang quét từ khóa: '{q_clean}'")
            urls = [
                f"https://www.threads.com/search?q={urllib.parse.quote(q_clean)}&serp_type=recent",
                f"https://www.threads.com/search?q={urllib.parse.quote(q_clean)}",
            ]
            for u in urls:
                if is_scan_budget_exhausted(session_start):
                    break
                try:
                    resp = self.client.get(u)
                    if resp.status_code != 200 or not resp.text:
                        continue
                    posts = extract_threads_posts(resp.text)
                    for p in posts:
                        if is_scan_budget_exhausted(session_start):
                            break
                        if is_dental_contact(p["text"], p["text"], p["username"], p["url"]):
                            continue
                        with self._lock:
                            if p["url"] in seen_urls:
                                continue
                            seen_urls.add(p["url"])

                        phones = extract_danang_phones_from_text(
                            text=p["text"],
                            source_label="Threads",
                            source_url=p["url"],
                            author=f"@{p['username']}",
                            context_hint=q_clean,
                            only_danang=True,
                        )
                        if phones:
                            matched_total += 1
                            res = self.gui_bai_viet_ve_backend(
                                text=p["text"],
                                query_ref=q_clean,
                                post_url=p["url"],
                                author=f"@{p['username']}",
                                created_time=p["time"] or "2000-01-01 00:00:00",
                            )
                            added = int(res.get("added_phones", 0))
                            added_total += added
                            if added > 0:
                                nums = ", ".join(x["phone"] for x in phones)
                                print(f"  [{worker_tag}] ✅ +{added} SĐT mới ({nums}) | @{p['username']}")

                        # Quét bình luận ngay khi đọc bài viết Đà Nẵng (không giới hạn số bài)
                        if has_danang_signal(f"{q_clean} {p['text']}") and not has_other_city_signal(p["text"]):
                            r_added, r_matched = self.quet_binh_luan_threads(
                                p["url"], p["text"], q_clean, worker_tag=worker_tag
                            )
                            added_total += r_added
                            matched_total += r_matched
                    time.sleep(0.7)
                except Exception as e:
                    print(f"  ⚠️ [{worker_tag}] Lỗi Threads '{q_clean}': {e}")

            if worker_idx == 1 and HAS_DDGS and ddgs_empty_streak < 3 and not is_scan_budget_exhausted(session_start):
                try:
                    with DDGS(timeout=6, verify=False) as ddgs:
                        for backend in ("google", "bing"):
                            if is_scan_budget_exhausted(session_start) or ddgs_empty_streak >= 3:
                                break
                            try:
                                hits = list(ddgs.text(f'site:threads.com "{q_clean}" -nha-khoa -tham-my', backend=backend, region="vn-vi", max_results=20))
                            except Exception:
                                hits = []
                            if not hits:
                                ddgs_empty_streak += 1
                                if ddgs_empty_streak >= 3:
                                    print(f"  ⏸️ [{worker_tag}] Search engine đang bị giới hạn — tạm tắt DDGS vòng này.")
                                    break
                                continue
                            ddgs_empty_streak = 0
                            for r in hits:
                                if is_scan_budget_exhausted(session_start):
                                    break
                                href = (r.get("href") or "").strip()
                                if not href or "threads." not in href.lower():
                                    continue
                                with self._lock:
                                    if href in seen_urls:
                                        continue
                                    seen_urls.add(href)
                                combined = f"{r.get('title', '')}\n{r.get('body', '')}"
                                if is_dental_contact(combined, combined, "", href):
                                    continue
                                phones = extract_danang_phones_from_text(
                                    text=combined,
                                    source_label="Threads",
                                    source_url=href,
                                    context_hint=q_clean,
                                    only_danang=True,
                                )
                                if phones:
                                    matched_total += 1
                                    res = self.gui_bai_viet_ve_backend(combined, q_clean, href, "Threads Search", "2000-01-01 00:00:00")
                                    added = int(res.get("added_phones", 0))
                                    added_total += added
                                    if added > 0:
                                        nums = ", ".join(x["phone"] for x in phones)
                                        print(f"  [{worker_tag}] ✅ +{added} SĐT mới ({nums}) | {href}")
                                if "/post/" in href and has_danang_signal(combined) and not has_other_city_signal(combined):
                                    r_added, r_matched = self.quet_binh_luan_threads(href, combined, q_clean, worker_tag=worker_tag)
                                    added_total += r_added
                                    matched_total += r_matched
                except Exception:
                    ddgs_empty_streak += 1

        return added_total, matched_total

    def chay(self):
        print("=" * 65)
        print(f"🚀 KHỞI ĐỘNG BOT THREADS ĐA LUỒNG ({DEFAULT_THREADS_WORKERS} WORKER CHIA TỪ KHÓA + QUÉT BÌNH LUẬN NGAY)")
        print(f"📡 Backend Endpoint: {BACKEND_API_URL}")
        print("=" * 65)

        session_start = time.time()
        pass_idx = 0
        while not is_scan_budget_exhausted(session_start):
            pass_idx += 1
            sources = config.load_crawler_sources()
            queries = sources.get("threads_queries") or config.DEFAULT_THREADS_QUERIES
            all_queries = self._build_extended_queries(queries)
            num_workers = min(DEFAULT_THREADS_WORKERS, max(1, len(all_queries)))
            shards = [all_queries[i::num_workers] for i in range(num_workers)]

            print(
                f"\n⚡ [THREADS ĐA LUỒNG] Vòng #{pass_idx}: chia {len(all_queries)} từ khóa cho {num_workers} worker song song."
            )

            tong_sdt_moi = 0
            tong_bai_match = 0
            seen_urls: set = set()

            with ThreadPoolExecutor(max_workers=num_workers) as pool:
                futures = [
                    pool.submit(self._run_query_shard, idx + 1, shard, seen_urls, session_start)
                    for idx, shard in enumerate(shards)
                    if shard
                ]
                for fut in as_completed(futures):
                    try:
                        a, m = fut.result()
                        tong_sdt_moi += a
                        tong_bai_match += m
                    except Exception as e:
                        print(f"  ⚠️ Lỗi worker Threads: {e}")

            print(f"\n🔄 Xong vòng Threads #{pass_idx} ({tong_sdt_moi} SĐT mới / {tong_bai_match} bài & bình luận).")
            if is_scan_budget_exhausted(session_start):
                break
            time.sleep(8)

        print("\n⏱️ Đã hết thời gian quét cấu hình — Bot Threads dừng phiên.")
        while is_scan_budget_exhausted(session_start):
            time.sleep(3)


if __name__ == "__main__":
    ThreadsPublicPhoneCrawler().chay()
