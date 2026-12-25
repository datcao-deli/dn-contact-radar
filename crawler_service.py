import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from typing import List

import config
import database
from utils import _is_worker_argv, _tien_trinh_dang_chay, invalidate_crawler_status_cache


def get_crawler_desired_state() -> dict:
    default_state = {"facebook": False, "threads": False, "web": False, "scan_started_at": 0.0}
    if os.path.exists(config.CRAWLER_DESIRED_STATE_FILE):
        try:
            with open(config.CRAWLER_DESIRED_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {**default_state, **data}
        except Exception:
            pass
    return default_state


def _write_desired_state(state: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=config.LOGS_DIR, encoding="utf-8", delete=False) as f:
        try:
            json.dump(state, f)
            f.flush()
            os.replace(f.name, config.CRAWLER_DESIRED_STATE_FILE)
        except Exception:
            os.unlink(f.name)
            raise


def set_crawler_desired_state(key: str, state: bool) -> None:
    current = get_crawler_desired_state()
    was_any_active = any(bool(current.get(k)) for k in ("facebook", "threads", "web"))
    current[key] = state
    is_any_active = any(bool(current.get(k)) for k in ("facebook", "threads", "web"))
    if state and not was_any_active:
        current["scan_started_at"] = time.time()
    elif not is_any_active:
        current["scan_started_at"] = 0.0
    _write_desired_state(current)


def reserve_cloud_window() -> None:
    if not os.getenv("RENDER"):
        return
    minutes = max(1, min(1440, int(os.getenv("RENDER_WINDOW_MINUTES", "240"))))
    deadline = database.cloud_scan_deadline(datetime.now(database.VN_TZ), minutes)
    if deadline <= time.time():
        raise TimeoutError("Đã hết khung giờ quét Render hôm nay. Thử lại ngày mai theo giờ Việt Nam.")
    current = get_crawler_desired_state()
    current["cloud_deadline"] = deadline
    _write_desired_state(current)


def reset_scan_timer() -> float:
    current = get_crawler_desired_state()
    now_ts = time.time()
    current["scan_started_at"] = now_ts
    _write_desired_state(current)
    return now_ts


def get_scan_timer_info() -> dict:
    desired = get_crawler_desired_state()
    sources = config.load_crawler_sources()
    duration_sec = max(60, int(sources.get("crawl_interval_seconds", 1800)))
    active = any(bool(desired.get(k)) for k in ("facebook", "threads", "web"))
    started_at = float(desired.get("scan_started_at") or 0.0)
    if active and started_at <= 0:
        started_at = reset_scan_timer()
    deadline = started_at + duration_sec
    if os.getenv("RENDER"):
        deadline = min(deadline, float(desired.get("cloud_deadline", 0)))
    remaining_sec = max(0, int(deadline - time.time())) if active else 0
    return {
        "active": active,
        "duration_seconds": duration_sec,
        "scan_started_at": started_at,
        "remaining_seconds": remaining_sec,
    }


def is_scan_budget_exhausted(fallback_start_ts: float = 0.0) -> bool:
    info = get_scan_timer_info()
    if info["active"]:
        return info["remaining_seconds"] <= 0
    if os.getenv("RENDER"):
        return True
    if fallback_start_ts > 0:
        return (time.time() - fallback_start_ts) >= info["duration_seconds"]
    return False


def _supervisor_dang_chay(pid_file: str) -> bool:
    if not os.path.exists(pid_file):
        return False
    try:
        with open(pid_file, "r", encoding="utf-8") as f:
            pid = int(f.read().strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except (ValueError, ProcessLookupError, OSError):
        return False


def _start_crawler_process(script_name: str, pid_file: str, log_file: str, label: str) -> bool:
    if _tien_trinh_dang_chay(script_name) or _supervisor_dang_chay(pid_file):
        return True

    supervisor = (
        f"echo $$ > '{pid_file}'; "
        f"trap 'rm -f \"{pid_file}\"; exit 0' TERM INT EXIT; "
        f"while true; do \"{sys.executable}\" -u {script_name} >> '{log_file}' 2>&1; "
        f"code=$?; echo \"[$(date '+%Y-%m-%d %H:%M:%S')] {label} crawler stopped ($code), restarting...\" >> '"
        f"{log_file}'; sleep 10; done"
    )
    subprocess.Popen(
        ["/bin/sh", "-c", supervisor],
        cwd=config.BACKEND_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )
    invalidate_crawler_status_cache()
    return True


def _stop_crawler_process(platform_key: str, pid_file: str, script_patterns: List[str]) -> None:
    set_crawler_desired_state(platform_key, False)
    if os.path.exists(pid_file):
        try:
            with open(pid_file, "r", encoding="utf-8") as f:
                supervisor_pid = int(f.read().strip())
            try:
                os.killpg(supervisor_pid, 15)
            except (ProcessLookupError, PermissionError, OSError):
                os.kill(supervisor_pid, 15)
        except (ValueError, ProcessLookupError, OSError):
            pass
        try:
            os.remove(pid_file)
        except OSError:
            pass

    for pattern in script_patterns:
        if os.path.isdir("/proc"):
            my_pid = os.getpid()
            for entry in os.listdir("/proc"):
                if not entry.isdigit() or int(entry) == my_pid:
                    continue
                try:
                    with open(f"/proc/{entry}/cmdline", "rb") as f:
                        raw = f.read()
                    if not raw:
                        continue
                    argv = [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]
                    joined = " ".join(argv)
                    is_supervisor = ("while true; do" in joined and pattern in joined)
                    if _is_worker_argv(argv, pattern) or is_supervisor:
                        os.kill(int(entry), 15)
                except Exception:
                    continue
        else:
            try:
                subprocess.run(["pkill", "-f", pattern], check=False)
            except FileNotFoundError:
                pass
    invalidate_crawler_status_cache()


def _start_facebook_crawler() -> bool:
    return _start_crawler_process(
        "crawl_facebook_http.py",
        config.FACEBOOK_SUPERVISOR_PID,
        config.FACEBOOK_CRAWLER_LOG,
        "Facebook",
    )


def _start_threads_crawler() -> bool:
    return _start_crawler_process(
        "crawl_threads_http.py",
        config.THREADS_SUPERVISOR_PID,
        config.THREADS_CRAWLER_LOG,
        "Threads",
    )


def _start_web_crawler() -> bool:
    return _start_crawler_process(
        "crawl_web_http.py",
        config.WEB_SUPERVISOR_PID,
        config.WEB_CRAWLER_LOG,
        "Web/OSM",
    )


def tu_dong_don_dep_log_files(max_bytes: int = 3 * 1024 * 1024, keep_lines: int = 1500) -> None:
    for log_path in (config.FACEBOOK_CRAWLER_LOG, config.THREADS_CRAWLER_LOG, config.WEB_CRAWLER_LOG):
        if os.path.exists(log_path):
            try:
                if os.path.getsize(log_path) > max_bytes:
                    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                        lines = f.readlines()
                    with open(log_path, "w", encoding="utf-8") as f:
                        f.writelines(lines[-keep_lines:])
            except Exception:
                pass


def giam_sat_va_tu_phuc_hoi_crawler() -> None:
    tu_dong_don_dep_log_files()
    desired = get_crawler_desired_state()
    timer = get_scan_timer_info()
    if timer["active"] and timer["remaining_seconds"] <= 0:
        mins = round(timer["duration_seconds"] / 60)
        print(f"[{datetime.now().isoformat(timespec='seconds')}] ⏱️ Hết {mins} phút quét — tự động dừng các Bot.", flush=True)
        _stop_crawler_process("facebook", config.FACEBOOK_SUPERVISOR_PID, ["crawl_facebook_http.py"])
        _stop_crawler_process("threads", config.THREADS_SUPERVISOR_PID, ["crawl_threads_http.py"])
        _stop_crawler_process("web", config.WEB_SUPERVISOR_PID, ["crawl_web_http.py"])
        return

    if bool(desired.get("facebook", False)) and not _tien_trinh_dang_chay("crawl_facebook_http.py") and not _supervisor_dang_chay(config.FACEBOOK_SUPERVISOR_PID):
        print(f"[{datetime.now().isoformat(timespec='seconds')}] 🔄 Watchdog: Bật lại Bot Facebook...", flush=True)
        _start_facebook_crawler()
    if bool(desired.get("threads", False)) and not _tien_trinh_dang_chay("crawl_threads_http.py") and not _supervisor_dang_chay(config.THREADS_SUPERVISOR_PID):
        print(f"[{datetime.now().isoformat(timespec='seconds')}] 🔄 Watchdog: Bật lại Bot Threads...", flush=True)
        _start_threads_crawler()
    if bool(desired.get("web", False)) and not _tien_trinh_dang_chay("crawl_web_http.py") and not _supervisor_dang_chay(config.WEB_SUPERVISOR_PID):
        print(f"[{datetime.now().isoformat(timespec='seconds')}] 🔄 Watchdog: Bật lại Bot Web/OSM...", flush=True)
        _start_web_crawler()


def keep_alive_render_anti_sleep() -> None:
    raw_urls = ",".join(
        part for part in (
            os.getenv("PING_URL", ""),
            os.getenv("PEER_PING_URL", ""),
            os.getenv("RENDER_EXTERNAL_URL", ""),
        )
        if part and part.strip()
    )
    targets = []
    seen = set()
    for item in raw_urls.split(","):
        u = item.strip()
        if not u or not u.startswith("http"):
            continue
        target_url = u if u.endswith("/api/health") else u.rstrip("/") + "/api/health"
        if target_url not in seen:
            seen.add(target_url)
            targets.append(target_url)
    if not targets:
        return
    import urllib.request
    for target_url in targets:
        try:
            req = urllib.request.Request(target_url, headers={"User-Agent": "DNContactRadar-AntiSleep/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                print(f"[{datetime.now().isoformat(timespec='seconds')}] 💓 Anti-Sleep Ping -> {target_url} (HTTP {resp.status})", flush=True)
        except Exception as e:
            print(f"[{datetime.now().isoformat(timespec='seconds')}] ⚠️ Anti-Sleep Ping lỗi ({target_url}): {e}", flush=True)
