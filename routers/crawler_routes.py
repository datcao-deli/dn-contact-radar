import os
from fastapi import APIRouter, HTTPException, Depends

import config
import database
from models import CrawlerSourcesIn
from utils import _tien_trinh_dang_chay, get_all_crawlers_status
from crawler_service import (
    get_crawler_desired_state,
    get_scan_timer_info,
    reset_scan_timer,
    reserve_cloud_window,
    set_crawler_desired_state,
    _start_facebook_crawler,
    _start_threads_crawler,
    _start_web_crawler,
    _stop_crawler_process,
)

router = APIRouter(tags=["Crawler"])


@router.get("/api/crawler/status")
def crawler_status(compact: bool = False):
    status = get_all_crawlers_status()
    desired = get_crawler_desired_state()
    if compact:
        return {**status, "timer": get_scan_timer_info(), "db_stats": database.phone_counts()}
    stats = database.get_db_stats()
    timer = get_scan_timer_info()
    return {
        **status,
        "desired": desired,
        "timer": timer,
        "db_stats": stats,
    }


async def check_window():
    try:
        reserve_cloud_window()
    except TimeoutError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.post("/api/crawler/start", dependencies=[Depends(check_window)])
async def start_crawler():
    try:
        set_crawler_desired_state("facebook", True)
        if _tien_trinh_dang_chay("crawl_facebook_http.py"):
            return {"message": "Bot Facebook đang chạy."}
        _start_facebook_crawler()
        return {"message": "🚀 Đã bật Bot Facebook."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi khởi động Bot Facebook: {e}")


@router.post("/api/crawler/stop")
async def stop_crawler():
    try:
        _stop_crawler_process("facebook", config.FACEBOOK_SUPERVISOR_PID, ["crawl_facebook_http.py"])
        return {"message": "🛑 Đã dừng Bot Facebook."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi dừng Bot Facebook: {e}")


@router.post("/api/crawler/threads/start", dependencies=[Depends(check_window)])
async def start_threads():
    try:
        set_crawler_desired_state("threads", True)
        if _tien_trinh_dang_chay("crawl_threads_http.py"):
            return {"message": "Bot Threads đang chạy."}
        _start_threads_crawler()
        return {"message": "🚀 Đã bật Bot Threads."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi khởi động Bot Threads: {e}")


@router.post("/api/crawler/threads/stop")
async def stop_threads():
    try:
        _stop_crawler_process("threads", config.THREADS_SUPERVISOR_PID, ["crawl_threads_http.py"])
        return {"message": "🛑 Đã dừng Bot Threads."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi dừng Bot Threads: {e}")


@router.post("/api/crawler/web/start", dependencies=[Depends(check_window)])
async def start_web():
    try:
        set_crawler_desired_state("web", True)
        if _tien_trinh_dang_chay("crawl_web_http.py"):
            return {"message": "Bot Web/OSM đang chạy."}
        _start_web_crawler()
        return {"message": "🚀 Đã bật Bot Web/OSM Đà Nẵng."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi khởi động Bot Web/OSM: {e}")


@router.post("/api/crawler/web/stop")
async def stop_web():
    try:
        _stop_crawler_process("web", config.WEB_SUPERVISOR_PID, ["crawl_web_http.py"])
        return {"message": "🛑 Đã dừng Bot Web/OSM."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi dừng Bot Web/OSM: {e}")


@router.post("/api/crawler/start-all", dependencies=[Depends(check_window)])
async def start_all_crawlers():
    reset_scan_timer()
    await start_crawler()
    await start_threads()
    await start_web()
    return {
        "message": "🚀 Đã bật toàn bộ Bot (Facebook, Threads, Web/OSM Đà Nẵng)!",
        "status": get_all_crawlers_status(),
        "timer": get_scan_timer_info(),
    }


@router.post("/api/crawler/stop-all")
async def stop_all_crawlers():
    await stop_crawler()
    await stop_threads()
    await stop_web()
    return {
        "message": "🛑 Đã dừng toàn bộ Bot.",
        "status": get_all_crawlers_status(),
    }


@router.get("/api/crawler/logs")
async def get_crawler_logs(name: str = "web", lines: int = 80):
    log_map = {
        "facebook": config.FACEBOOK_CRAWLER_LOG,
        "threads": config.THREADS_CRAWLER_LOG,
        "web": config.WEB_CRAWLER_LOG,
    }
    file_path = log_map.get(name)
    if not file_path or not os.path.exists(file_path):
        return {"name": name, "logs": "(Chưa có nhật ký — bấm ▶ Bật Bot Quét để chạy)"}
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            all_lines = f.readlines()
        recent = all_lines[-lines:] if len(all_lines) > lines else all_lines
        return {"name": name, "logs": "".join(recent)}
    except Exception as e:
        return {"name": name, "error": str(e)}


@router.get("/api/crawler/sources")
async def get_sources():
    return config.load_crawler_sources()


@router.post("/api/crawler/sources")
async def update_sources(data: CrawlerSourcesIn):
    patch = {}
    if data.fb_groups is not None:
        patch["fb_groups"] = [x.strip() for x in data.fb_groups if x and x.strip()]
    if data.fb_cookie is not None:
        patch["fb_cookie"] = data.fb_cookie.strip()
    if data.fb_dorks is not None:
        patch["fb_dorks"] = [x.strip() for x in data.fb_dorks if x and x.strip()]
    if data.threads_queries is not None:
        patch["threads_queries"] = [x.strip() for x in data.threads_queries if x and x.strip()]
    if data.web_urls is not None:
        patch["web_urls"] = [x.strip() for x in data.web_urls if x and x.strip()]
    if data.web_dorks is not None:
        patch["web_dorks"] = [x.strip() for x in data.web_dorks if x and x.strip()]
    if data.enable_ddgs_search is not None:
        patch["enable_ddgs_search"] = bool(data.enable_ddgs_search)
    if data.enable_osm is not None:
        patch["enable_osm"] = bool(data.enable_osm)
    if data.crawl_interval_seconds is not None:
        patch["crawl_interval_seconds"] = max(60, int(data.crawl_interval_seconds))
        if get_scan_timer_info()["active"]:
            reset_scan_timer()
    updated = config.save_crawler_sources(patch)
    return {"message": "Đã lưu cấu hình nguồn quét.", "sources": updated}
