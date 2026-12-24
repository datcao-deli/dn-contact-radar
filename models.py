from typing import List, Optional, Union
from pydantic import BaseModel


class CrawlerPostIn(BaseModel):
    noi_dung_tho: str
    nguon: str = "facebook"
    source_ref: str = ""
    post_url: str = ""
    author: str = ""
    thoi_gian_tao: Optional[str] = None
    only_danang: bool = True


class ScrapeUrlIn(BaseModel):
    urls: Union[str, List[str]]
    follow_links: bool = False
    max_pages: int = 10
    only_danang: bool = True
    delay_ms: int = 400


class ScrapeOsmIn(BaseModel):
    category: str = "all"
    only_mobile: bool = True


class ImportLinesIn(BaseModel):
    lines: List[str]
    require_dn: bool = True
    require_active: bool = True


class CrawlerSourcesIn(BaseModel):
    fb_groups: Optional[List[str]] = None
    fb_cookie: Optional[str] = None
    fb_dorks: Optional[List[str]] = None
    threads_queries: Optional[List[str]] = None
    web_urls: Optional[List[str]] = None
    web_dorks: Optional[List[str]] = None
    enable_ddgs_search: Optional[bool] = None
    enable_osm: Optional[bool] = None
    crawl_interval_seconds: Optional[int] = None


class MarkExportedIn(BaseModel):
    phones: List[str] = []


class ExportSheetItemIn(BaseModel):
    seq_id: Optional[int] = None
    author: str = ""
    phone: str


class ExportSheetGroupIn(BaseModel):
    label: str = "Danh sách SĐT Đà Nẵng"
    items: List[ExportSheetItemIn] = []


class ExportXlsxIn(BaseModel):
    groups: List[ExportSheetGroupIn] = []
