from fastapi import APIRouter, HTTPException, Response

import database
from models import CrawlerPostIn, ExportXlsxIn, ImportLinesIn, MarkExportedIn, ScrapeOsmIn, ScrapeUrlIn
from utils import build_xlsx_bytes, extract_danang_phones_from_text, is_company_contact, scrape_osm_danang, scrape_urls

router = APIRouter(tags=["Phones & Scraper"])


@router.post("/api/crawler/posts")
def receive_crawler_post(data: CrawlerPostIn):
    noi_dung = (data.noi_dung_tho or "").strip()
    if len(noi_dung) < 8:
        raise HTTPException(status_code=400, detail="Nội dung quá ngắn")

    if is_company_contact(f"{data.source_ref}\n{noi_dung}", noi_dung, data.author, data.post_url):
        return {"message": "Bỏ qua bài doanh nghiệp/quảng cáo/Nha khoa", "trung": False, "added_phones": 0}

    src_map = {
        "facebook": "Facebook Group",
        "threads": "Threads",
        "web": "Web URL",
        "osm": "OSM",
    }
    source_label = src_map.get(data.nguon.lower(), data.nguon)

    if database.is_duplicate_raw_post(noi_dung, data.post_url):
        pub_cand = (data.thoi_gian_tao or "").strip()
        if pub_cand.startswith("202"):
            records = extract_danang_phones_from_text(
                text=noi_dung,
                source_label=source_label,
                source_url=data.post_url or data.source_ref,
                author=data.author,
                context_hint=data.source_ref,
                only_danang=data.only_danang,
                status_label=f"Công khai ({source_label})",
            )
            if records:
                database.upsert_phones_batch(records, published_at=pub_cand)
        return {"message": "Bài viết đã tồn tại, đã đồng bộ giờ mới nhất nếu có", "trung": True, "added_phones": 0}

    records = extract_danang_phones_from_text(
        text=noi_dung,
        source_label=source_label,
        source_url=data.post_url or data.source_ref,
        author=data.author,
        context_hint=data.source_ref,
        only_danang=data.only_danang,
        status_label=f"Công khai ({source_label})",
    )

    post_id = database.insert_raw_post(
        nguon=data.nguon,
        noi_dung_tho=noi_dung,
        source_ref=data.source_ref,
        author=data.author,
        post_url=data.post_url,
        thoi_gian_tao=data.thoi_gian_tao or "",
        phones_extracted=len(records),
    )

    res = database.upsert_phones_batch(records, post_id=post_id, published_at=data.thoi_gian_tao or "")
    return {
        "message": "Đã tiếp nhận và tách SĐT",
        "post_id": post_id,
        "trung": False,
        "extracted_phones": len(records),
        "added_phones": res["added"],
        "duplicate_phones": res["duplicates"],
    }


@router.get("/api/phones")
def get_phones(compact: bool = False):
    records = database.list_all_phones()
    if compact:
        return {"records": records}
    stats = database.get_db_stats()
    return {"records": records, "stats": stats}


@router.post("/api/phones/import")
def import_phones(data: ImportLinesIn):
    joined = "\n".join(data.lines)
    records = extract_danang_phones_from_text(
        text=joined,
        source_label="File / Paste",
        only_danang=data.require_dn,
        status_label="Đã nạp",
    )
    res = database.upsert_phones_batch(records)
    return {
        "parsed": len(records),
        "added": res["added"],
        "duplicates": res["duplicates"],
        "records": records,
    }


@router.post("/api/phones/mark-exported")
def mark_exported(data: MarkExportedIn):
    return database.mark_phones_exported(data.phones)


@router.post("/api/phones/unmark-exported")
def unmark_exported(data: MarkExportedIn):
    unmarked = database.unmark_phones_exported(data.phones if data.phones else None)
    return {"unmarked": unmarked}


@router.post("/api/phones/export-xlsx")
def export_xlsx(data: ExportXlsxIn):
    payload_groups = [g.dict() if hasattr(g, "dict") else g.model_dump() for g in data.groups]
    xlsx_bytes = build_xlsx_bytes(payload_groups)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="SDT_CaNhan_DaNang.xlsx"'},
    )


@router.delete("/api/phones")
def clear_phones():
    database.clear_all_db()
    return {"message": "Đã xóa toàn bộ dữ liệu SĐT trong SQLite."}


@router.delete("/api/phones/{phone}")
def delete_phone(phone: str):
    deleted = database.delete_single_phone(phone)
    return {"deleted": deleted}


@router.post("/api/scrape-url")
def api_scrape_url(data: ScrapeUrlIn):
    urls = data.urls
    if isinstance(urls, str):
        urls = [u.strip() for u in urls.splitlines() if u.strip()]
    if not urls:
        raise HTTPException(status_code=400, detail="Vui lòng nhập ít nhất 1 URL hợp lệ")

    res = scrape_urls(
        seed_urls=urls,
        follow_links=data.follow_links,
        max_pages=data.max_pages,
        only_danang=data.only_danang,
        delay_ms=data.delay_ms,
    )
    db_res = database.upsert_phones_batch(res["records"])
    res["db_added"] = db_res["added"]
    res["db_duplicates"] = db_res["duplicates"]
    return res


@router.post("/api/scrape-osm")
def api_scrape_osm(data: ScrapeOsmIn):
    try:
        res = scrape_osm_danang(category=data.category, only_mobile=data.only_mobile)
        db_res = database.upsert_phones_batch(res["records"])
        res["db_added"] = db_res["added"]
        res["db_duplicates"] = db_res["duplicates"]
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
