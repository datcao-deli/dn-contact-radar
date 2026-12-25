import os
import threading
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
import uvicorn

import config
import database
from crawler_service import giam_sat_va_tu_phuc_hoi_crawler, keep_alive_render_anti_sleep
from routers.auth_routes import auth_middleware, router as auth_router
from routers.crawler_routes import router as crawler_router
from routers.posts_routes import router as posts_router
from utils import get_all_crawlers_status

app = FastAPI(
    title="Da Nang Contact Radar API",
    description="Hệ thống Bot cào SĐT cá nhân công khai Đà Nẵng (Facebook / Threads / Web)",
    version="2.0.0",
)

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

database.init_db()

app.middleware("http")(auth_middleware)
app.include_router(auth_router)
app.include_router(crawler_router)
app.include_router(posts_router)

scheduler = BackgroundScheduler()


def _deferred_boot_tasks():
    removed = database.cleanup_unexported_directory_noise()
    if removed:
        print(f"🧹 Đã dọn {removed} SĐT doanh nghiệp/nhà xe chưa xuất từ nguồn danh bạ cũ.", flush=True)
    fixed_authors = database.cleanup_invalid_phone_authors()
    if fixed_authors:
        print(f"🧹 Đã chuẩn hóa {fixed_authors} tên liên hệ bị ghi nhầm thành SĐT/email.", flush=True)
    removed_other = database.cleanup_out_of_province_phones()
    if removed_other:
        print(f"🧹 Đã dọn {removed_other} SĐT ngoài tỉnh khỏi danh sách Đà Nẵng.", flush=True)
    if len(config.get_mysql_targets()) >= 2:
        database.sync_peer_tidb_clusters()
    giam_sat_va_tu_phuc_hoi_crawler()


@app.on_event("startup")
def start_scheduler():
    scheduler.add_job(
        giam_sat_va_tu_phuc_hoi_crawler,
        "interval",
        minutes=2,
        id="giam_sat_crawler",
        coalesce=True,
        misfire_grace_time=3600,
    )
    if len(config.get_mysql_targets()) >= 2:
        scheduler.add_job(
            database.sync_peer_tidb_clusters,
            "interval",
            minutes=15,
            id="sync_peer_tidb",
            coalesce=True,
            misfire_grace_time=1800,
        )
    if os.getenv("ENABLE_KEEP_ALIVE") == "1":
        scheduler.add_job(
            keep_alive_render_anti_sleep,
            "interval",
            minutes=4,
            id="keep_alive_render",
            coalesce=True,
            misfire_grace_time=600,
        )
    scheduler.start()
    t = threading.Timer(3.0, _deferred_boot_tasks)
    t.daemon = True
    t.start()


@app.on_event("shutdown")
def stop_scheduler():
    scheduler.shutdown(wait=False)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "node": {"index": config.NODE_INDEX, "total": config.NODE_TOTAL},
        "db_cluster": database.get_active_db_info(),
        "crawlers": get_all_crawlers_status(),
        "db_stats": database.get_db_stats(),
    }


@app.get("/")
def serve_index():
    return FileResponse(os.path.join(config.BACKEND_DIR, "index.html"))


if __name__ == "__main__":
    uvicorn.run("main:app", host=config.HOST, port=config.PORT, log_level="info")
