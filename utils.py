import html
import json
import os
import re
import ssl
import subprocess
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List, Optional, Set, Tuple

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CARRIER_PREFIXES: Dict[str, str] = {
    "086": "Viettel", "096": "Viettel", "097": "Viettel", "098": "Viettel",
    "032": "Viettel", "033": "Viettel", "034": "Viettel", "035": "Viettel",
    "036": "Viettel", "037": "Viettel", "038": "Viettel", "039": "Viettel",
    "088": "Vinaphone", "091": "Vinaphone", "094": "Vinaphone",
    "081": "Vinaphone", "082": "Vinaphone", "083": "Vinaphone",
    "084": "Vinaphone", "085": "Vinaphone",
    "089": "Mobifone", "090": "Mobifone", "093": "Mobifone",
    "070": "Mobifone", "079": "Mobifone", "077": "Mobifone",
    "076": "Mobifone", "078": "Mobifone",
    "092": "Vietnamobile", "052": "Vietnamobile", "056": "Vietnamobile", "058": "Vietnamobile",
    "099": "Gmobile", "059": "Gmobile",
    "087": "Itelecom",
    "055": "Reddi",
}

DN_KEYWORDS = [
    "đà nẵng", "da nang", "danang", "tp.đn", "tp đn", "ở đn", "tại đn",
    "hải châu", "hai chau", "thanh khê", "thanh khe",
    "sơn trà", "son tra", "ngũ hành sơn", "ngu hanh son",
    "liên chiểu", "lien chieu", "cẩm lệ", "cam le",
    "hòa vang", "hoa vang", "hoàng sa", "hoang sa",
]

DISTRICT_RULES = [
    ("Hải Châu", ["hai chau", "hải châu", "hòa cường", "hoà cường", "thạch thang", "hải châu", "thuận phước", "nam dương", "phước ninh", "bình hiên", "bình thuận", "hòa thuận"]),
    ("Thanh Khê", ["thanh khe", "thanh khê", "xuân hà", "tam thuận", "thạc gián", "chính gián", "an khê", "hòa khê"]),
    ("Sơn Trà", ["son tra", "sơn trà", "an hải", "mân thái", "nại hiên đông", "phước mỹ", "thọ quang", "mỹ khê", "my khe"]),
    ("Ngũ Hành Sơn", ["ngu hanh son", "ngũ hành sơn", "mỹ an", "khuê mỹ", "hòa hải", "hòa quý", "non nước"]),
    ("Liên Chiểu", ["lien chieu", "liên chiểu", "hòa khánh", "hòa minh", "hòa hiệp"]),
    ("Cẩm Lệ", ["cam le", "cẩm lệ", "khuê trung", "hòa phát", "hòa an", "hòa thọ", "hòa xuân"]),
    ("Hòa Vang", ["hoa vang", "hòa vang", "hòa tiến", "hòa châu", "hòa phong", "hòa nhơn"]),
    ("Hoàng Sa", ["hoang sa", "hoàng sa"]),
]

OTHER_CITY_KEYWORDS = [
    "hà nội", "ha noi", "ha-noi", "hanoi", "tp.hcm", "tp hcm", "tp-hcm", "tphcm", "hồ chí minh", "ho chi minh", "ho-chi-minh",
    "sài gòn", "sai gon", "sai-gon", "saigon", "hải phòng", "hai phong", "hai-phong", "cần thơ", "can tho", "can-tho", "ninh kiều", "ninh-kieu",
    # Quận/huyện Hà Nội
    "hà đông", "ha dong", "ha-dong", "long biên", "long bien", "long-bien", "ba đình", "ba dinh", "ba-dinh",
    "hoàng mai", "hoang mai", "hoang-mai", "hai bà trưng", "hai ba trung", "hai-ba-trung",
    "cầu giấy", "cau giay", "cau-giay", "thanh xuân", "thanh xuan", "thanh-xuan",
    "đống đa", "dong da", "dong-da", "tây hồ", "tay ho", "tay-ho", "hoàn kiếm", "hoan kiem", "hoan-kiem",
    "nam từ liêm", "bắc từ liêm", "tu-liem", "gia lâm", "gia-lam", "đông anh", "dong-anh", "thanh trì", "thanh-tri", "hoài đức", "hoai-duc",
    "bát tràng", "bat trang", "bat-trang", "kim giang", "thụy khuê", "định công", "bạch mai",
    # Quận/huyện TP.HCM
    "thủ đức", "thu duc", "thu-duc", "bình thạnh", "binh thanh", "binh-thanh", "gò vấp", "go vap", "go-vap",
    "tân bình", "tan binh", "tan-binh", "tân phú", "tan phu", "tan-phu", "phú nhuận", "phu nhuan", "phu-nhuan",
    "bình tân", "binh tan", "binh-tan", "gia định", "gia dinh", "nhà bè", "nha-be", "hóc môn", "hoc-mon",
    "bình chánh", "binh-chanh", "củ chi", "cu-chi", "cityland",
    "quận 1", "quận 2", "quận 3", "quận 4", "quận 5", "quận 6", "quận 7", "quận 8", "quận 9", "quận 10", "quận 11", "quận 12",
    "quan-1", "quan-2", "quan-3", "quan-4", "quan-5", "quan-6", "quan-7", "quan-8", "quan-9", "quan-10", "quan-11", "quan-12",
    # Tỉnh/thành & thị xã lân cận khác (gồm cả slug URL)
    "bình dương", "binh duong", "binh-duong", "thủ dầu một", "thu-dau-mot", "dĩ an", "di-an", "thuận an", "thuan-an",
    "đồng nai", "dong nai", "dong-nai", "biên hòa", "bien hoa", "bien-hoa",
    "nha trang", "nha-trang", "khánh hòa", "khanh hoa", "khanh-hoa",
    "thừa thiên huế", "thua-thien-hue", "tp huế", "tp. huế", "tp-hue",
    "quảng nam", "quang nam", "quang-nam", "hội an", "hoi an", "hoi-an", "tam kỳ", "tam ky", "tam-ky",
    "điện bàn", "dien-ban", "đại lộc", "dai-loc", "duy xuyên", "duy-xuyen", "núi thành", "nui-thanh",
    "nam phước", "nam-phuoc", "xuyên đông", "thăng bình", "thang-binh", "quế sơn", "que-son", "hiệp đức", "hiep duc", "hiep-duc",
    "quy nhơn", "quy-nhon", "bình định", "binh-dinh", "vũng tàu", "vung-tau", "bà rịa", "ba-ria", "bàu lâm", "bình châu", "xuyên mộc",
    "đà lạt", "da-lat", "lâm đồng", "lam-dong", "bảo lộc", "bao-loc", "nghệ an", "nghe-an", "tp vinh", "thanh hóa", "thanh hoa", "thanh-hoa",
    "bắc ninh", "bac-ninh", "bắc giang", "bac-giang", "hưng yên", "hung-yen", "hải dương", "hai-duong",
    "thái nguyên", "thai-nguyen", "nam định", "nam-dinh", "ninh bình", "ninh-binh",
    "phú thọ", "phu-tho", "vĩnh phúc", "vinh-phuc", "quảng ninh", "quang-ninh", "hạ long", "ha-long",
    "hà nam", "ha-nam", "thái bình", "thai-binh", "lào cai", "lao-cai", "sơn la", "son-la",
    "quảng bình", "quang-binh", "đồng hới", "dong-hoi", "quảng trị", "quang-tri", "đông hà", "quảng ngãi", "quang-ngai", "phú yên", "phu-yen", "tuy hòa",
    "gia lai", "gia-lai", "pleiku", "đắk lắk", "dak-lak", "buôn ma thuột", "kon tum", "kon-tum", "đắk nông", "dak-nong",
    "ninh thuận", "ninh-thuan", "phan rang", "phan thiết", "phan-thiet", "bình thuận", "binh-thuan",
    "tây ninh", "tay-ninh", "long an", "long-an", "bến lức", "ben-luc", "tân an", "tan-an",
    "tiền giang", "tien-giang", "mỹ tho", "bến tre", "ben-tre", "vĩnh long", "vinh-long", "đồng tháp", "dong-thap", "cao lãnh",
    "an giang", "an-giang", "long xuyên", "kiên giang", "kien-giang", "rạch giá", "phú quốc", "phu-quoc",
    "cà mau", "ca-mau", "bạc liêu", "bac-lieu", "sóc trăng", "soc-trang", "hậu giang", "hau-giang", "trà vinh", "tra-vinh",
]

DN_LOCAL_STREET_RE = re.compile(
    r"\b(?:đường|duong|kiệt|kiet|hẻm|hem|ngõ|ngo|mặt\s*tiền|mt|phố|pho)\s+"
    r"(?:hải\s*phòng|hai\s*phong|hà\s*nội|ha\s*noi|điện\s*biên\s*phủ|dien\s*bien\s*phu)\b",
    flags=re.IGNORECASE,
)

ACTIVE_ALIASES = ["active", "1", "true", "hoat dong", "hoạt động", "2c", "online", "đang hoạt động", "công khai"]

# Strict 10-digit personal mobile regex (03x, 05x, 07x, 08x, 09x) + optional 0236 for landline checks
PHONE_RE = re.compile(
    r"(?<!\d)"
    r"(?:\+?84[\s.\-]?(?:\(0\)[\s.\-]?)?|0)"
    r"(?:"
    r"(?:3[2-9]|5[25689]|7[06-9]|8[1-9]|9[0-46-9])(?:[\s.\-]?\d){7}"
    r"|236(?:[\s.\-]?\d){7}"
    r")"
    r"(?!\d)"
)

OVERPASS_ENDPOINTS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://z.overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

DN_BBOX = "15.93,107.88,16.22,108.35"

GENERIC_AUTHORS = {
    "", "thành viên facebook", "thành viên ẩn danh", "anonymous participant",
    "facebook public search", "threads search", "facebook user", "ẩn danh",
    "khách vãng lai", "người dùng", "chưa cập nhật", "không tên", "guest", "unknown", "user",
}

BAD_NAME_WORDS = {
    "zalo", "zl", "whatsapp", "viber", "facebook", "viettel", "mobifone", "vinaphone",
    "liên hệ", "số điện thoại", "điện thoại", "hotline", "tổng đài", "cskh",
    "tư vấn", "call", "phone", "tel", "fax", "sdt", "sđt", "di động", "người đăng",
    "địa chỉ", "chi nhánh", "cửa hàng", "công ty", "văn phòng", "inbox", "nhắn tin",
    "đặt hàng", "đặt xe", "giá", "bảng giá", "khuyến mãi", "mọi người", "các bạn",
    "chủ nhà", "chủ trọ", "chính chủ", "admin", "cộng đồng",
    "trực tiếp", "xem nhà", "xem đất", "xem phòng", "khách vãng lai",
    "ngay", "biết thêm", "để biết", "mua bán", "cho thuê",
    "anh chị", "chị em", "anh em", "quý khách", "cô bác", "chú bác",
    "đà nẵng", "hải châu", "sơn trà", "thanh khê", "liên chiểu", "cẩm lệ", "hòa vang", "ngũ hành sơn",
}

DENTAL_RE = re.compile(
    r"(?:"
    r"\bnha\s*khoa\b|\bnhakhoa\b|"
    r"\brăng\s*hàm\s*mặt\b|\brang\s*ham\s*mat\b|"
    r"\bniềng\s*răng\b|\bnieng\s*rang\b|"
    r"\btrồng\s*răng\b|\btrong\s*rang\b|"
    r"\bbọc\s*răng\b|\bboc\s*rang\b|"
    r"\brăng\s*sứ\b|\brang\s*su\b|"
    r"\btẩy\s*trắng\s*răng\b|\btay\s*trang\s*rang\b|"
    r"\bnhổ\s*răng\b|\bnho\s*rang\b|"
    r"\bchỉnh\s*nha\b|\bchinh\s*nha\b|"
    r"\bphòng\s*khám\s*(?:nha|răng)\b|\bphong\s*kham\s*(?:nha|rang)\b|"
    r"\bbác\s*sĩ\s*(?:nha|răng)\b|\bnha\s*sĩ\b|\bnha\s*si\b|"
    r"\bcấy\s*ghép\s*implant\b|\bimplant\s*răng\b|\b(?:nha|răng)\s*implant\b|"
    r"\bdental\b|\bdentist\b|\borthodont|\binvisalign\b|\bveneer\s*răng\b|"
    r"\bcạo\s*vôi\s*răng\b|\blấy\s*cao\s*răng\b|\btrám\s*răng\b|\bchữa\s*tủy\b"
    r")",
    flags=re.IGNORECASE,
)

MEDICAL_AESTHETIC_RE = re.compile(
    r"(?:"
    r"\bbác\s*sĩ\b|\bbac\s*si\b|\bbs\.\s*[a-zà-ỹ]|\bdr\.\s*[a-zà-ỹ]|\bdoctor\b|\by\s*sĩ\b|\bdược\s*sĩ\b|"
    r"\bphòng\s*khám\b|\bphong\s*kham\b|\bđa\s*khoa\b|\bchuyên\s*khoa\b|\by\s*khoa\b|\bnhà\s*thuốc\b|\bclinic\b|"
    r"\bthẩm\s*mỹ\b|\btham\s*my\b|\bphẫu\s*thuật\s*thẩm\s*mỹ\b|\bthẩm\s*mỹ\s*viện\b|\bviện\s*thẩm\s*mỹ\b|"
    r"\bnâng\s*mũi\b|\bcắt\s*mí\b|\bhút\s*mỡ\b|\bfiller\b|\bbotox\b|\btiêm\s*meso\b|\bda\s*liễu\b|"
    r"\bphun\s*xăm\b|\bđiêu\s*khắc\s*(?:chân|lông)\s*mày\b|\btriệt\s*lông\b|\btrẻ\s*hóa\s*da\b|"
    r"\bbeauty\s*(?:spa|salon|clinic)\b"
    r")",
    flags=re.IGNORECASE,
)

DENTAL_URL_RE = re.compile(
    r"(?:nha-?khoa|rang-?ham-?mat|nieng-?rang|trong-?rang|boc-?rang|rang-?su|"
    r"chinh-?nha|dental|dentist|implant|nha-?si|nho-?rang|tay-?trang-?rang|"
    r"tham-?my|phong-?kham|bac-?si|benh-?vien|clinic|"
    r"nha-?xuong|kho-?xuong|van-?phong|bat-dong-san-khac|nha-?kho|bonbanh\.com|raovat321\.com)",
    flags=re.IGNORECASE,
)

LANDMARK_RE = re.compile(
    r"\b(?:gần|sát|cách|đối\s*diện|sau\s*lưng|cạnh|bên\s*cạnh|kế\s*bên|khu\s*vực|ngay\s*cạnh)\s+[^.;\n]{0,65}",
    flags=re.IGNORECASE,
)

EXCLUDED_COMMERCIAL_DOMAINS = (
    "top10danang.com", "toplistdanang.com", "topdanangaz.com", "danangaz.com",
    "danangbest.com", "inhat.vn", "toplist.vn", "vieclamdanang.vn",
    "mytour.vn", "booking.com", "agoda.com", "traveloka.com",
    "hagiakhanh.com.vn", "xedihoian.com", "hoianit.com", "danang43.vn", "tpro.com.vn", "hanamihotel.com",
    "vietnamworks.com", "topcv.vn", "thegioididong.com", "fptshop.com.vn", "dienmayxanh.com",
    "bonbanh.com", "raovat321.com",
)

STRICT_B2B_RE = re.compile(
    r"(?:\btnhh\b|\bcổ\s*phần\b|\bdoanh\s*nghiệp\b|\btập\s*đoàn\b|\bmã\s*số\s*thuế\b|\bgpkd\b|"
    r"\bco\.?,?\s*ltd\b|\bjsc\b|\bcorp\b|\bholdings\b|"
    r"\bnhà\s*xe\b|\bhãng\s*xe\b|\blimousine\b|\blogistics\b|"
    r"\bxưởng\s*sản\s*xuất\b|\bnhà\s*phân\s*phối\b|\bnhà\s*xưởng\b|\bkho\s*xưởng\b|\bkho\s*nhà\s*xưởng\b|"
    r"\bnhà\s*kho\b|\bkho\s*bãi\b|\bkhu\s*công\s*nghiệp\b|\bkcn\b|"
    r"\bcho\s*thuê\s*văn\s*phòng\b|\btòa\s*nhà\s*văn\s*phòng\b|\bmặt\s*bằng\s*văn\s*phòng\b|"
    r"\bcho\s*thuê\s*trường\s*học\b|\bcho\s*thuê\s*kho\b|\btòa\s*nhà\s*căn\s*hộ\s*cho\s*thuê\b|"
    r"\bbơm\s*định\s*lượng\b|\bhóa\s*chất\b|\bgia\s*công\s*(?:cơ\s*khí|mặt\s*bích|inox)\b|"
    r"\bthép\s*kéo\s*nguội\b|\bống\s*ruột\s*gà\b|\bcáp\s*điều\s*khiển\b|"
    r"\btổng\s*đài\b|\bcskh\b|\bphòng\s*nhân\s*sự\b|\bphòng\s*kinh\s*doanh\b|\btuyển\s*dụng\b|"
    r"\bsàn\s*bđs\b|\bsàn\s*giao\s*dịch\b|\bhọc\s*viện\b|\bacademy\b|\bđịa\s*ốc\b|\brealty\b|\bshowroom\b|"
    r"\btop\s*\d+\s*(?:địa\s*chỉ|quán|tiệm|shop|công\s*ty|nhà\s*xe|spa|nail|thẩm\s*mỹ|cửa\s*hàng))",
    flags=re.IGNORECASE,
)

HARD_CORP_RE = re.compile(
    r"(?:\bcông\s*ty\b|\bcong\s*ty\b|\bcty\b|\bexpress\b|\btaxi\b|\bcơ\s*khí\b|\bmái\s*hiên\b|"
    r"\bhotline\b|\bchi\s*nhánh\b|\bbảng\s*giá\b|\bđại\s*lý\b)",
    flags=re.IGNORECASE,
)

VENUE_ENTITY_RE = re.compile(
    r"(?:\bshowroom\b|\bđại\s*lý\b|\btrung\s*tâm\s*(?:anh\s*ngữ|ngoại\s*ngữ|đào\s*tạo|dịch\s*vụ|bảo\s*hành|chăm\s*sóc|y\s*tế|thẩm\s*mỹ|nha\s*khoa)\b|"
    r"\bphòng\s*khám\b|\bbệnh\s*viện\b|\bhotel\b|\bresort\b|\bstore\b|\bmart\b)",
    flags=re.IGNORECASE,
)

SHOP_AUTHOR_RE = re.compile(
    r"(?:\bexpress\b|\blimousine\b|\bnhà\s*xe\b|\bcơ\s*khí\b|\bmái\s*hiên\b|\bhouse\b|\bdress\b|"
    r"\bshop\b|\bstore\b|\bmart\b|\bboutique\b|\bbeauty\b|\bspa\b|\bnail\b|\bnails\b|\bsalon\b|"
    r"\bstudio\b|\bclinic\b|\bacademy\b|\bthẩm\s*mỹ\b|\btham\s*my\b|\bnha\s*khoa\b|\bcông\s*ty\b|\bcty\b|"
    r"\btnhh\b|\bviệt\s*nam\b|\bvietnam\b|\bgroup\b|\bcenter\b|\btrung\s*tâm\b|\bcửa\s*hàng\b|"
    r"\btiệm\s|\bquán\s|\bbếp\s|\bcoffee\b|\bcafe\b|\bhotel\b|\bresort\b|\bcộng\s*đồng\b|"
    r"\bsàn\s|\btập\s*đoàn\b|\bdoanh\s*nghiệp\b|\bdịch\s*vụ\b|\bxưởng\s|\bphòng\s*khám\b|\bbệnh\s*viện\b|"
    r"\bbác\s*sĩ\b|\bbac\s*si\b|\bbs\.?\s|\bdr\.?\s|\bdoctor\b|\by\s*sĩ\b|\bdược\s*sĩ\b|\by\s*khoa\b|\bnhà\s*thuốc\b|"
    r"\bbđs\b|\bbds[a-z0-9]*\b|bất\s*động\s*sản|bat\s*dong\s*san|\bmôi\s*giới\b|\bmoi\s*gioi\b|\bđất\s*xanh\b|\bdat\s*xanh\b|\bcenland\b|\bnovaland\b|\bvinhomes\b|\bsun\s*group\b|"
    r"\blands?\b|lands?\d+|newlands?|\brealty\b|\bđịa\s*ốc\b|\bdia\s*oc\b|\boffice\b|5soffice|"
    r"\bproperty\b|\binvest\b|\bhomes?\b|\bhousing\b|\bsales?\b|\bco\.?(?:\s|$)|\bltd\b|\bjsc\b|\bcorp\b|\bcompany\b|\bholdings?\b|\bteam\b|\bagency\b|"
    r"\bvinfast\b|\bbmw\b|\blexus\b|\bgeely\b|\bbyd\b|\btoyota\b|\bhyundai\b|\bmazda\b|\bhonda\b|\bford\b|\bmercedes\b|\bkia\b|\bnissan\b|\bmitsubishi\b|\bvolvo\b|\baudi\b|\bporsche\b|\b3s\b|\bgreen\s*future\b|\bluxury\s*car\b|"
    r"\bauto\b|\bshowroom\b|\bgara\b|\bgarage\b|\bô\s*tô\b|\bo\s*to\b|\bxe\s*hơi\b|\bcars?\b|"
    r"\bmotors?\b|\bđại\s*lý\b|\bchợ\s*xe\b|\bthông\s*tin\s*liên\s*hệ\b|\btham\s*gia\s*từ\b)",
    flags=re.IGNORECASE,
)

SERVICE_TOPIC_RE = re.compile(
    r"(?:\bspa\b|\bnail\b|\bnails\b|\bthẩm\s*mỹ\b|\bnối\s*mi\b|\bphun\s*xăm\b|\bgội\s*đầu\b|"
    r"\bsalon\b|\blàm\s*đẹp\b|\bchăm\s*sóc\s*da\b|\bxe\s*ghép\b|\bxe\s*tiện\s*chuyến\b|\bbao\s*xe\b)",
    flags=re.IGNORECASE,
)

VENDOR_AD_RE = re.compile(
    r"(?:\bnhận\s*đón\b|\bđón\s*tận\s*nơi\b|\bchạy\s*tuyến\b|\bkhởi\s*hành\b|\bgiá\s*vé\b|"
    r"\bđặt\s*lịch\b|\bưu\s*đãi\b|\bkhuyến\s*mãi\b|\bkhai\s*trương\b|\bgiảm\s*\d+%|"
    r"\btư\s*vấn\s*miễn\s*phí\b|\bnhận\s*làm\b|\bnhận\s*học\s*viên\b|\bđào\s*tạo\b|"
    r"\bchuyên\s*(?:làm|phun|nối|điều\s*trị|cung\s*cấp|thi\s*công)\b|\bcombo\s*\d|"
    r"\bcơ\s*sở\s*\d|\bđịa\s*chỉ\s*cơ\s*sở\b|\bnhà\s*xe\b|\bhãng\s*xe\b|\bxuất\s*bến\b|"
    r"\btiệm\s*nail\b|\bviện\s*thẩm\s*mỹ\b|\bthẩm\s*mỹ\s*viện\b|\bbooking\b|\bđặt\s*chỗ\s*ngay\b)",
    flags=re.IGNORECASE,
)

PERSONAL_DEMAND_RE = re.compile(
    r"(?:\bcần\s*tìm\b|\btìm\s*(?:chỗ|tiệm|quán|nơi|xe|ghế|người|thợ|mẫu|spa|nail)\b|"
    r"\bcần\s*(?:xe|đi|làm|mua|thuê|\d+\s*ghế|ghế|gấp)\b|\bmuốn\s*(?:tìm|làm|đi|mua|thuê)\b|"
    r"\bxin\s*review\b|\bhỏi\s*(?:chỗ|địa\s*chỉ|tiệm)\b|\bcó\s*ai\s*(?:biết|đi|nhận)\b|"
    r"\bai\s*(?:có\s*xe|đi\s*chung|biết\s*chỗ)\b|\bđặt\s*\d*\s*ghế\b|"
    r"\bmình\s*(?:cần|muốn|tìm)\b|\bem\s*(?:cần|muốn|tìm)\b|\btôi\s*(?:cần|muốn|tìm)\b|"
    r"\bpass\s*(?:lại|nhanh|gấp)\b|\bthanh\s*lý\b)",
    flags=re.IGNORECASE,
)


def is_dental_contact(text: str, snippet: str = "", author: str = "", source_url: str = "") -> bool:
    """Loại bỏ hoàn toàn mọi liên hệ thuộc ngành Nha khoa, Bác sĩ/Phòng khám, Thẩm mỹ viện."""
    url_low = (source_url or "").lower()
    if DENTAL_URL_RE.search(url_low):
        return True

    norm_auth = clean_unicode_text(author or "")
    if DENTAL_RE.search(norm_auth) or MEDICAL_AESTHETIC_RE.search(norm_auth):
        return True

    norm_snip = clean_unicode_text(snippet or "")
    snip_no_landmark = LANDMARK_RE.sub(" ", norm_snip)
    if DENTAL_RE.search(snip_no_landmark) or MEDICAL_AESTHETIC_RE.search(snip_no_landmark):
        return True

    norm_text = clean_unicode_text(text or "")
    text_no_landmark = LANDMARK_RE.sub(" ", norm_text)
    if DENTAL_RE.search(text_no_landmark) or MEDICAL_AESTHETIC_RE.search(text_no_landmark):
        return True

    return False


def is_company_contact(text: str, snippet: str, author: str = "", source_url: str = "") -> bool:
    """Chỉ giữ SĐT cá nhân & bài nhu cầu; chặn hoàn toàn Nha khoa, Bác sĩ, Thẩm mỹ, doanh nghiệp, sàn BĐS/đại lý xe, kho xưởng."""
    if is_dental_contact(text, snippet, author, source_url):
        return True

    url_low = (source_url or "").lower()
    if any(dom in url_low for dom in EXCLUDED_COMMERCIAL_DOMAINS):
        return True

    norm_text = clean_unicode_text(text or "")
    norm_snip = clean_unicode_text(snippet or "")
    norm_auth = clean_unicode_text(author or "")

    # 1. Chặn tên tác giả là doanh nghiệp / nhà xe / đại lý ô tô / sàn BĐS / bác sĩ / shop / spa / nail
    if norm_auth and (
        STRICT_B2B_RE.search(norm_auth)
        or HARD_CORP_RE.search(norm_auth)
        or SHOP_AUTHOR_RE.search(norm_auth)
    ):
        return True

    text_no_landmark = LANDMARK_RE.sub(" ", norm_text)
    snip_no_landmark = LANDMARK_RE.sub(" ", norm_snip)
    first_lines = "\n".join(text_no_landmark.splitlines()[:2])
    is_chinh_chu = bool(re.search(r"\bchính\s*chủ\b|\bchinh\s*chu\b", norm_text))

    # 2. Chặn tuyệt đối doanh nghiệp B2B, kho xưởng, KCN, văn phòng, sàn BĐS, đại lý, tuyển dụng (không bỏ qua dù có chữ chính chủ)
    if STRICT_B2B_RE.search(snip_no_landmark) or STRICT_B2B_RE.search(text_no_landmark):
        return True

    # 3. Chặn công ty, đại lý, địa điểm thương mại (nếu bài ghi rõ "chính chủ" nhà/đất cá nhân thì chỉ bỏ qua từ mô tả tiện ích ở dòng tiêu đề)
    if HARD_CORP_RE.search(snip_no_landmark):
        return True
    if not is_chinh_chu and (HARD_CORP_RE.search(first_lines) or VENUE_ENTITY_RE.search(first_lines)):
        return True
    if VENUE_ENTITY_RE.search(snip_no_landmark):
        return True

    # 4. Riêng nhóm Spa / Nail / Xe ghép: CHỈ nhận bài nhu cầu của khách cá nhân, chặn mọi quảng cáo chủ tiệm/tài xế
    topic_scope = f"{norm_auth}\n{first_lines}\n{snip_no_landmark}"
    if SERVICE_TOPIC_RE.search(topic_scope):
        if VENDOR_AD_RE.search(text_no_landmark) or VENDOR_AD_RE.search(snip_no_landmark):
            return True
        if not (PERSONAL_DEMAND_RE.search(text_no_landmark) or PERSONAL_DEMAND_RE.search(snip_no_landmark)):
            return True

    return False


def clean_unicode_text(text: str) -> str:
    if not text:
        return ""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFKC", text))


def normalize_phone(raw: str, only_personal: bool = True) -> Optional[str]:
    digits = re.sub(r"\D+", "", clean_unicode_text(raw or ""))
    if digits.startswith("840") and len(digits) in (12, 13):
        digits = "0" + digits[3:]
    elif digits.startswith("84") and len(digits) in (11, 12):
        digits = "0" + digits[2:]

    if len(digits) == 10 and digits[:3] in CARRIER_PREFIXES:
        if len(set(digits[3:])) <= 1:
            return None
        return digits
    if not only_personal and len(digits) == 11 and digits.startswith("0236"):
        if len(set(digits[4:])) <= 1:
            return None
        return digits
    return None


def classify_phone(phone: str) -> Optional[Tuple[bool, str, str]]:
    if len(phone) == 11 and phone.startswith("0236"):
        return True, "VNPT/Landline-0236", "0236"
    if len(phone) == 10:
        p3 = phone[:3]
        carrier = CARRIER_PREFIXES.get(p3)
        if carrier:
            return False, carrier, p3
    return None


def detect_district(text: str) -> str:
    low = clean_unicode_text(text or "").lower()
    for name, keys in DISTRICT_RULES:
        for k in keys:
            if k in low:
                return name
    return "Đà Nẵng (Chung)"


def detect_district_from_coords(lat: Optional[float], lon: Optional[float]) -> str:
    if lat is None or lon is None:
        return "Đà Nẵng (Chung)"
    if lon >= 108.227:
        return "Sơn Trà" if lat >= 16.055 else "Ngũ Hành Sơn"
    if 16.025 <= lat <= 16.085 and 108.204 <= lon < 108.227:
        return "Hải Châu"
    if 16.048 <= lat <= 16.082 and 108.165 <= lon < 108.204:
        return "Thanh Khê"
    if lat > 16.082 or (lat >= 16.055 and lon < 108.165):
        return "Liên Chiểu"
    if 15.985 <= lat < 16.048 and 108.160 <= lon < 108.227:
        return "Cẩm Lệ"
    return "Hòa Vang"


def has_danang_signal(text: str) -> bool:
    low = clean_unicode_text(text or "").lower()
    return any(k in low for k in DN_KEYWORDS)


def has_other_city_signal(text: str) -> bool:
    low = DN_LOCAL_STREET_RE.sub(" ", clean_unicode_text(text or "")).lower()
    return any(k in low for k in OTHER_CITY_KEYWORDS)


EMAIL_AUTHOR_RE = re.compile(r"[^\s@]+@[^\s@]+")
MASKED_PHONE_RE = re.compile(r"(?<!\d)(?:\+?84|0)\d{2,7}[\*xX]{2,}(?!\d)")


def clean_author_candidate(raw: str) -> str:
    """Làm sạch tên liên hệ: loại bỏ SĐT, SĐT che sao, email (@vietid/@gmail) và nhãn chung chung."""
    auth = re.sub(r"\s+", " ", clean_unicode_text(raw or "")).strip(" .:-–|/()[]")
    if not auth:
        return ""
    # Loại email (nhưng vẫn giữ @username của Threads bắt đầu bằng '@')
    if EMAIL_AUTHOR_RE.search(auth):
        return ""
    # Gỡ SĐT hoặc SĐT che sao bị dính vào tên (vd: "Anh Minh 0905123456" -> "Anh Minh", "0935393159" -> "")
    auth = PHONE_RE.sub(" ", auth)
    auth = MASKED_PHONE_RE.sub(" ", auth)
    auth = re.sub(r"\b(?:sdt|sđt|lh|liên hệ|zalo|zl|call|tel)\b[:.\-\s]*$", "", auth, flags=re.IGNORECASE)
    auth = re.sub(r"\b\d+\s*(?:giây|phút|giờ|ngày|tuần|tháng|năm)\s*trước\b", " ", auth, flags=re.IGNORECASE)
    auth = re.sub(r"\s+", " ", auth).strip(" .:-–|/()[]")
    if not auth:
        return ""
    low = auth.lower()
    if low in GENERIC_AUTHORS or low in BAD_NAME_WORDS:
        return ""
    digits_cnt = sum(ch.isdigit() for ch in auth)
    letters_cnt = sum(ch.isalpha() for ch in auth)
    # Chặn chuỗi toàn số / SĐT / mã số (vd: 0935393159, 84935393159, user1234567)
    if digits_cnt >= 7 or letters_cnt < 2 or (digits_cnt >= 5 and digits_cnt >= letters_cnt):
        return ""
    return auth[:45]


def is_invalid_author_name(raw: str) -> bool:
    """Kiểm tra tên liên hệ hiện tại có phải SĐT, email, hoặc nhãn rác cần làm sạch hay không."""
    s = (raw or "").strip()
    if not s or s.lower() in GENERIC_AUTHORS:
        return True
    if EMAIL_AUTHOR_RE.search(s) or PHONE_RE.search(s) or MASKED_PHONE_RE.search(s):
        return True
    if re.search(r"\b\d+\s*(?:giây|phút|giờ|ngày|tuần|tháng|năm)\s*trước\b", s, flags=re.IGNORECASE):
        return True
    digits_cnt = sum(ch.isdigit() for ch in s)
    letters_cnt = sum(ch.isalpha() for ch in s)
    if digits_cnt >= 7 or letters_cnt < 2:
        return True
    return False


def extract_contact_name(text: str, snippet: str, fallback_author: str = "") -> str:
    norm_snip = clean_unicode_text(snippet or "")
    norm_text = clean_unicode_text(text or "")
    clean_auth = clean_author_candidate(fallback_author)

    if clean_auth:
        return clean_auth

    # 1. Tìm tên người trong đoạn quanh SĐT (snippet)
    snip_patterns = [
        r"(?:Mr|Ms|Mrs|Miss|Anh|Chị|Em|Cô|Chú|Bác|Liên hệ|LH)\.?[\s:]+([A-ZÀ-Ỹa-zà-ỹ]{1,16}(?:\s+[A-ZÀ-Ỹa-zà-ỹ]{1,16}){0,2})",
        r"([A-ZÀ-Ỹ][a-zà-ỹ]{1,12}(?:\s+[A-ZÀ-Ỹa-zà-ỹ]{1,12}){1,2})\s*[:\-–]\s*(?:\+?84|0)\d",
    ]
    for pat in snip_patterns:
        m = re.search(pat, norm_snip)
        if m:
            cand = re.sub(r"\s+", " ", m.group(0 if pat.startswith("(?:Mr|Ms") else 1)).strip(" .:-–")
            if pat.startswith("(?:Mr|Ms"):
                cand = re.sub(r"^(?:Liên hệ|LH)\s*[:\-]?\s*", "", cand, flags=re.IGNORECASE).strip()
                cand = re.sub(r"\b(Mr|Ms|Mrs|Miss)\s*[:.\-]+\s*", r"\1. ", cand)
            cand = clean_author_candidate(cand)
            cand_low = cand.lower()
            if 2 <= len(cand) <= 32 and cand_low not in BAD_NAME_WORDS and not any(bad in cand_low for bad in BAD_NAME_WORDS):
                return cand

    # 2. Tìm tên riêng có viết hoa sau danh xưng trong toàn bài (khi tác giả gốc là SĐT/email)
    body_patterns = [
        r"\b(?:Mr|Ms|Mrs|Miss|Anh|Chị|Cô|Chú|Bác)\.?\s+([A-ZÀ-Ỹ][a-zà-ỹ]{1,14}(?:\s+[A-ZÀ-Ỹ][a-zà-ỹ]{1,14}){0,2})",
        r"\b([A-ZÀ-Ỹ][a-zà-ỹ]{1,12}(?:\s+[A-ZÀ-Ỹ][a-zà-ỹ]{1,12}){1,2})\s*[:\-–]\s*(?:\+?84|0)[35789]\d",
    ]
    for pat in body_patterns:
        m = re.search(pat, norm_text)
        if m:
            cand = re.sub(r"\s+", " ", m.group(0 if pat.startswith(r"\b(?:Mr") else 1)).strip(" .:-–")
            cand = re.sub(r"\b(Mr|Ms|Mrs|Miss)\s*[:.\-]+\s*", r"\1. ", cand)
            cand = clean_author_candidate(cand)
            cand_low = cand.lower()
            if 2 <= len(cand) <= 32 and cand_low not in BAD_NAME_WORDS and not any(bad in cand_low for bad in BAD_NAME_WORDS):
                return cand

    m_owner = re.search(r"(?:Chính chủ|Host)\s+([A-ZÀ-Ỹ][a-zà-ỹA-ZÀ-Ỹ]{1,14}(?:\s+[A-ZÀ-Ỹ][a-zà-ỹA-ZÀ-Ỹ]{1,14}){0,2})", norm_text)
    if m_owner:
        cand = clean_author_candidate(m_owner.group(0))
        if cand:
            return cand[:32]

    return "Cá nhân (Đà Nẵng)"


def extract_danang_address(text: str, snippet: str, district: str) -> str:
    norm_text = clean_unicode_text(text or "")

    for line in norm_text.splitlines():
        ln = re.sub(r"\s+", " ", line).strip()
        if not ln or len(ln) > 180:
            continue
        m_dc = re.search(r"(?:Đ/c|ĐC|Địa chỉ|Address|Location|Tại|tại)\s*[:\-]?\s*([^\n.!?;]{6,110})", ln)
        if m_dc:
            addr = m_dc.group(1).strip(" ,.-:")
            addr = re.sub(r"\s*Xem bản đồ lớn.*$", "", addr, flags=re.IGNORECASE).strip(" ,.-")
            if has_danang_signal(addr) or any(w in addr.lower() for w in ("đường", "phường", "quận", "p.", "q.", "nguyễn", "lê ", "trần ", "hoàng", "xô viết", "tôn đức", "võ nguyên")):
                return addr[:95]

    m_street = re.search(
        r"(\d+(?:/\d+)?\s+[A-ZÀ-Ỹa-zà-ỹ0-9\s.,/]{4,55}(?:Hải Châu|Thanh Khê|Sơn Trà|Ngũ Hành Sơn|Liên Chiểu|Cẩm Lệ|Hòa Vang|Đà Nẵng))",
        norm_text,
        flags=re.IGNORECASE,
    )
    if m_street:
        return re.sub(r"\s+", " ", m_street.group(1)).strip(" ,.-")[:95]

    if district and district != "Đà Nẵng (Chung)":
        return f"Quận {district}, Đà Nẵng" if district != "Hòa Vang" else "Huyện Hòa Vang, Đà Nẵng"
    return "Đà Nẵng"


def extract_danang_phones_from_text(
    text: str,
    source_label: str = "Manual",
    source_url: str = "",
    author: str = "",
    context_hint: str = "",
    only_danang: bool = True,
    only_personal: bool = True,
    status_label: str = "Cá nhân",
) -> List[Dict]:
    if not text:
        return []
    norm_text = clean_unicode_text(text)
    norm_hint = clean_unicode_text(context_hint)
    overall_has_dn = has_danang_signal(norm_text) or has_danang_signal(norm_hint) or has_danang_signal(source_url)
    found: Dict[str, Dict] = {}

    for m in PHONE_RE.finditer(norm_text):
        norm = normalize_phone(m.group(0), only_personal=only_personal)
        if not norm or norm in found:
            continue
        cls = classify_phone(norm)
        if not cls:
            continue
        is_landline, carrier, prefix = cls
        if only_personal and is_landline:
            continue

        line_start = norm_text.rfind("\n", 0, m.start()) + 1
        line_end = norm_text.find("\n", m.end())
        if line_end == -1:
            line_end = len(norm_text)
        s_idx = max(line_start, m.start() - 85)
        e_idx = min(line_end, m.end() + 85)
        snippet = re.sub(r"\s+", " ", norm_text[s_idx:e_idx]).strip()

        if is_dental_contact(f"{norm_hint}\n{norm_text}", snippet, author, source_url):
            continue
        if only_personal and is_company_contact(f"{norm_hint}\n{norm_text}", snippet, author, source_url):
            continue

        is_intercity_ride = bool(
            re.search(
                r"\b(?:xe\s*ghép|tiện\s*chuyến|đi\s*chung|cần\s*xe|tìm\s*xe|đặt\s*\d*\s*ghế)\b",
                norm_text,
                re.IGNORECASE,
            )
        )
        snippet_has_dn = has_danang_signal(snippet)
        hint_has_dn = has_danang_signal(norm_hint)
        url_other = has_other_city_signal(source_url)
        auth_other = has_other_city_signal(author)
        if is_intercity_ride:
            snippet_other = has_other_city_signal(snippet) and not snippet_has_dn
            hint_other = has_other_city_signal(norm_hint) and not hint_has_dn
            text_other = has_other_city_signal(norm_text) and not (snippet_has_dn or hint_has_dn)
        else:
            snippet_other = has_other_city_signal(snippet)
            hint_other = has_other_city_signal(norm_hint)
            text_other = has_other_city_signal(norm_text)

        if only_danang:
            if snippet_other or hint_other or url_other or auth_other:
                continue
            if text_other and (not is_intercity_ride or not has_danang_signal(source_url)):
                continue
            if not (snippet_has_dn or overall_has_dn):
                continue

        district = detect_district(snippet)
        if district == "Đà Nẵng (Chung)":
            district = detect_district(f"{norm_text} {norm_hint} {source_url}")

        contact_name = extract_contact_name(norm_text, snippet, author)
        if only_danang and has_other_city_signal(contact_name):
            continue
        if only_personal and is_company_contact("", "", contact_name, ""):
            continue
        address = extract_danang_address(norm_text, snippet, district)

        found[norm] = {
            "phone": norm,
            "prefix": prefix,
            "carrier": carrier,
            "type": "Cố định 0236" if is_landline else "Di động",
            "district": district,
            "location": address,
            "source": source_label,
            "source_url": source_url,
            "author": contact_name,
            "status": status_label,
        }

    return list(found.values())


# ============================================================
# HTML / URL / OVERPASS SCRAPERS
# ============================================================
class PageExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "svg", "template"}
    LINE_TAGS = {"p", "div", "li", "tr", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}
    INLINE_PAD_TAGS = {"td", "th", "span", "a", "strong", "b"}

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.skip_depth = 0
        self.in_title = False
        self.title_parts: List[str] = []
        self.text_parts: List[str] = []
        self.tel_numbers: List[Tuple[str, str]] = []
        self.links: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if t == "title":
            self.in_title = True
        if t in self.LINE_TAGS:
            self.text_parts.append("\n")
        elif t in self.INLINE_PAD_TAGS:
            self.text_parts.append(" ")
        if t == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href.lower().startswith("tel:"):
                tel_val = urllib.parse.unquote(href[4:]).strip()
                self.tel_numbers.append((tel_val, "tel-link"))
            elif href and not href.startswith(("#", "javascript:", "mailto:")):
                self.links.append(urllib.parse.urljoin(self.base_url, href))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
            return
        if t == "title":
            self.in_title = False
        if t in self.LINE_TAGS:
            self.text_parts.append("\n")
        elif t in self.INLINE_PAD_TAGS:
            self.text_parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_title:
            self.title_parts.append(data)
        self.text_parts.append(data)

    def get_title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()

    def get_text(self) -> str:
        raw = html.unescape("".join(self.text_parts))
        lines = [re.sub(r"[ \t\r]+", " ", ln).strip() for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln)


def fetch_url(url: str, timeout: int = 12) -> Tuple[int, str, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Chỉ hỗ trợ URL http:// hoặc https://")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.7",
        },
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        status = getattr(resp, "status", 200)
        raw = resp.read(3 * 1024 * 1024)
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            body = raw.decode(charset, errors="replace")
        except LookupError:
            body = raw.decode("utf-8", errors="replace")
        return status, resp.geturl(), body


def is_blocked_challenge(status: int, body: str) -> Optional[str]:
    if status in (401, 403, 429):
        return f"HTTP {status} (website chặn truy cập tự động hoặc yêu cầu xác thực)"
    low = body[:6000].lower()
    if "just a moment..." in low and ("cf-browser-verification" in low or "challenge-platform" in low):
        return "Website có Cloudflare JS Challenge (không vượt rào)"
    if "g-recaptcha" in low and len(body) < 15000:
        return "Trang yêu cầu CAPTCHA"
    return None


def extract_phones_from_html(page_url: str, body: str, only_danang: bool) -> Tuple[List[Dict], List[str], str]:
    parser = PageExtractor(page_url)
    parser.feed(body)
    parser.close()
    title = parser.get_title()
    text = parser.get_text()

    records = extract_danang_phones_from_text(
        text=text,
        source_label="Web URL",
        source_url=page_url,
        context_hint=title,
        only_danang=only_danang,
        status_label="Công khai (Web)",
    )
    seen = {r["phone"] for r in records}
    for tel_raw, _ in parser.tel_numbers:
        for r in extract_danang_phones_from_text(
            text=f"{title}\n{tel_raw}",
            source_label="Web URL",
            source_url=page_url,
            context_hint=title,
            only_danang=only_danang,
            status_label="Công khai (Web)",
        ):
            if r["phone"] not in seen:
                seen.add(r["phone"])
                records.append(r)
    return records, parser.links, title


def pick_follow_links(base_url: str, links: List[str], visited: Set[str]) -> List[str]:
    base_host = urllib.parse.urlparse(base_url).netloc.lower()
    priority, normal, seen_local = [], [], set()
    skip_ext = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".zip", ".css", ".js", ".svg", ".ico", ".mp4")
    prio_keys = ("da-nang", "danang", "page", "trang", "lien-he", "contact", "danh-ba", "cua-hang", "tin-dang")
    for link in links:
        clean = link.split("#")[0]
        p = urllib.parse.urlparse(clean)
        if p.scheme not in ("http", "https") or p.netloc.lower() != base_host:
            continue
        if p.path.lower().endswith(skip_ext) or clean in visited or clean in seen_local:
            continue
        seen_local.add(clean)
        if any(k in clean.lower() for k in prio_keys):
            priority.append(clean)
        else:
            normal.append(clean)
    return priority + normal


def scrape_urls(
    seed_urls: List[str],
    follow_links: bool = False,
    max_pages: int = 10,
    only_danang: bool = True,
    delay_ms: int = 400,
) -> dict:
    max_pages = max(1, min(int(max_pages), 50))
    delay_sec = max(0.0, min(float(delay_ms) / 1000.0, 3.0))
    queue = [u.strip() for u in seed_urls if u.strip()]
    visited: Set[str] = set()
    results_by_phone: Dict[str, dict] = {}
    logs: List[dict] = []

    while queue and len(visited) < max_pages:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        try:
            status, final_url, body = fetch_url(url)
            blocked_msg = is_blocked_challenge(status, body)
            if blocked_msg:
                logs.append({"url": url, "status": "blocked", "count": 0, "message": blocked_msg})
                continue
            items, links, title = extract_phones_from_html(final_url, body, only_danang)
            new_cnt = 0
            for item in items:
                if item["phone"] not in results_by_phone:
                    results_by_phone[item["phone"]] = item
                    new_cnt += 1
            logs.append({"url": final_url, "status": "ok", "count": new_cnt, "title": title[:60]})
            if follow_links and len(visited) + len(queue) < max_pages * 2:
                for nl in pick_follow_links(final_url, links, visited)[:15]:
                    if nl not in queue:
                        queue.append(nl)
        except urllib.error.HTTPError as e:
            logs.append({"url": url, "status": "error", "count": 0, "message": f"HTTP {e.code}"})
        except Exception as e:
            logs.append({"url": url, "status": "error", "count": 0, "message": str(e)})
        if queue and len(visited) < max_pages and delay_sec > 0:
            time.sleep(delay_sec)

    return {
        "pages_scanned": len(visited),
        "total_found": len(results_by_phone),
        "records": list(results_by_phone.values()),
        "logs": logs,
    }


def build_overpass_query(category: str) -> str:
    if category == "food":
        filt = '["amenity"~"restaurant|cafe|bar|fast_food|pub"]'
    elif category == "hotel":
        filt = '["tourism"~"hotel|hostel|guest_house|resort|apartment"]'
    elif category == "shop":
        filt = '["shop"]'
    elif category == "office":
        filt = '["office"]'
    else:
        filt = ""
    return (
        f"[out:json][timeout:30];("
        f'nw{filt}["phone"]({DN_BBOX});'
        f'nw{filt}["contact:phone"]({DN_BBOX});'
        f'nw{filt}["mobile"]({DN_BBOX});'
        f'nw{filt}["contact:mobile"]({DN_BBOX});'
        f");out tags center;"
    )


def scrape_osm_danang(category: str = "all", only_mobile: bool = False) -> dict:
    query = build_overpass_query(category)
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    errors: List[str] = []
    payload = None
    used_endpoint = ""

    for endpoint in OVERPASS_ENDPOINTS:
        try:
            req = urllib.request.Request(
                endpoint,
                data=data,
                headers={"User-Agent": "DNPhoneManager/1.0", "Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=35, context=ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                payload = json.loads(raw)
                used_endpoint = endpoint
                break
        except Exception as e:
            errors.append(f"{endpoint}: {e}")

    if payload is None:
        raise RuntimeError("Không kết nối được Overpass API (" + " | ".join(errors) + ")")

    results_by_phone: Dict[str, dict] = {}
    elements = payload.get("elements", [])
    for el in elements:
        tags = el.get("tags") or {}
        combined = ";".join(
            tags.get(k, "") for k in ("phone", "contact:phone", "mobile", "contact:mobile") if tags.get(k)
        )
        if not combined:
            continue
        name = tags.get("name") or tags.get("brand") or tags.get("operator") or "Địa điểm Đà Nẵng"
        addr = " ".join(
            x for x in [
                tags.get("addr:housenumber", ""),
                tags.get("addr:street", ""),
                tags.get("addr:district") or tags.get("addr:suburb") or tags.get("addr:quarter") or tags.get("addr:city") or "",
            ] if x
        ).strip()
        loc_display = f"{name} - {addr}" if addr else f"{name} (Đà Nẵng)"
        district = detect_district(loc_display)
        if district == "Đà Nẵng (Chung)":
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lon = el.get("lon") or (el.get("center") or {}).get("lon")
            district = detect_district_from_coords(lat, lon)

        for piece in re.split(r"[;/,|]+", combined):
            norm = normalize_phone(piece)
            if not norm or norm in results_by_phone:
                continue
            cls = classify_phone(norm)
            if not cls:
                continue
            is_landline, carrier, prefix = cls
            if only_mobile and is_landline:
                continue
            results_by_phone[norm] = {
                "phone": norm,
                "prefix": prefix,
                "carrier": carrier,
                "type": "Cố định 0236" if is_landline else "Di động",
                "district": district,
                "location": loc_display,
                "source": f"OSM ({category})",
                "source_url": used_endpoint,
                "author": name,
                "status": "Công khai (OSM)",
            }

    return {
        "endpoint": used_endpoint,
        "osm_elements": len(elements),
        "total_found": len(results_by_phone),
        "records": list(results_by_phone.values()),
    }


# ============================================================
# PROCESS WATCHDOG HELPERS (Matching xeghep-backend/utils.py)
# ============================================================
_crawlers_status_cache = None
_crawlers_status_time = 0.0


def invalidate_crawler_status_cache() -> None:
    global _crawlers_status_cache, _crawlers_status_time
    _crawlers_status_cache = None
    _crawlers_status_time = 0.0


def _is_worker_argv(argv: List[str], needle: str) -> bool:
    if not argv or len(argv) < 2:
        return False
    exe = os.path.basename((argv[0] or "").strip()).lower()
    if not exe.startswith("python"):
        return False
    target = needle.lower()
    for arg in argv[1:]:
        clean = (arg or "").strip().lower()
        if not clean or " " in clean or "\n" in clean:
            continue
        if clean == target or os.path.basename(clean) == target:
            return True
    return False


def _is_worker_cmdline(cmd: str, needle: str) -> bool:
    parts = (cmd or "").strip().split()
    return _is_worker_argv(parts, needle)


def _scan_proc_cmdline(pattern: str) -> bool:
    if not os.path.isdir("/proc"):
        return False
    my_pid = os.getpid()
    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit() or int(entry) == my_pid:
                continue
            try:
                with open(f"/proc/{entry}/cmdline", "rb") as f:
                    raw = f.read()
                if not raw:
                    continue
                argv = [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]
                if _is_worker_argv(argv, pattern):
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _tien_trinh_dang_chay(ten_file: str) -> bool:
    if os.path.isdir("/proc"):
        return _scan_proc_cmdline(ten_file)
    try:
        r = subprocess.run(["pgrep", "-fl", ten_file], capture_output=True, text=True, timeout=1.0)
        for line in (r.stdout or "").splitlines():
            parts = line.strip().split(None, 1)
            cmd = parts[1] if len(parts) > 1 else line
            if _is_worker_cmdline(cmd, ten_file):
                return True
        return False
    except FileNotFoundError:
        return _scan_proc_cmdline(ten_file)
    except Exception:
        return False


def get_all_crawlers_status() -> dict:
    global _crawlers_status_cache, _crawlers_status_time
    now = time.time()
    if _crawlers_status_cache is not None and (now - _crawlers_status_time) < 2.0:
        return _crawlers_status_cache
    res = {
        "facebook": _tien_trinh_dang_chay("crawl_facebook_http.py"),
        "threads": _tien_trinh_dang_chay("crawl_threads_http.py"),
        "web": _tien_trinh_dang_chay("crawl_web_http.py"),
    }
    _crawlers_status_cache = res
    _crawlers_status_time = now
    return res


def create_http_client(timeout: int = 15, cookie_store: bool = False):
    """Tạo HTTP client tương thích cả primp 2.x, 1.x lẫn 0.15.x và tự fallback sang requests.Session."""
    try:
        import primp
        impersonates = (
            "chrome",
            "chrome_145",
            "chrome_144",
            "chrome_143",
            "chrome_142",
            "chrome_140",
            "chrome_133",
            "chrome_131",
            "chrome_130",
            "random",
            None,
        )
        for imp in impersonates:
            kw_options = (
                {"verify": False, "timeout": timeout, "cookie_store": cookie_store},
                {"verify": False, "timeout": timeout},
                {"timeout": timeout},
            )
            for kw in kw_options:
                try:
                    if imp is not None:
                        return primp.Client(impersonate=imp, **kw)
                    return primp.Client(**kw)
                except Exception:
                    continue
    except Exception:
        pass
    import requests
    session = requests.Session()
    session.verify = False
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _xml_esc(val: str) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(val or ""))
    return (
        cleaned.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def build_xlsx_bytes(groups: List[Dict]) -> bytes:
    """Tạo file .xlsx chuẩn OpenXML (mở trực tiếp trên macOS QuickLook, Apple Numbers, Excel, Google Sheets)."""
    import io
    import zipfile

    if not groups:
        groups = [{"label": "Danh sách SĐT Đà Nẵng", "items": []}]

    used_names: Set[str] = set()
    sheet_entries = []
    for idx, g in enumerate(groups, 1):
        raw_label = re.sub(r"[:\\/?*\[\]]+", " ", str(g.get("label") or f"Phần {idx}")).strip()
        base_name = (raw_label[:28] or f"Phan {idx}").strip()
        cand = base_name
        suffix = 2
        while cand.lower() in used_names:
            cand = f"{base_name[:25]} ({suffix})"
            suffix += 1
        used_names.add(cand.lower())
        sheet_entries.append((idx, cand, g.get("items") or []))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        override_tags = "\n".join(
            f'  <Override PartName="/xl/worksheets/sheet{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for idx, _, _ in sheet_entries
        )
        content_types = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
{override_tags}
</Types>"""
        zf.writestr("[Content_Types].xml", content_types)

        root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
        zf.writestr("_rels/.rels", root_rels)

        sheets_xml = "\n".join(
            f'    <sheet name="{_xml_esc(sname)}" sheetId="{idx}" r:id="rId{idx}"/>'
            for idx, sname, _ in sheet_entries
        )
        workbook_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
{sheets_xml}
  </sheets>
</workbook>"""
        zf.writestr("xl/workbook.xml", workbook_xml)

        styles_rid = len(sheet_entries) + 1
        wb_rels_lines = [
            f'  <Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>'
            for idx, _, _ in sheet_entries
        ]
        wb_rels_lines.append(
            f'  <Relationship Id="rId{styles_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        )
        wb_rels = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
{chr(10).join(wb_rels_lines)}
</Relationships>"""
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)

        styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <fonts count="3">
    <font><sz val="11"/><color rgb="FF0F172A"/><name val="Arial"/></font>
    <font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>
    <font><b/><sz val="11"/><color rgb="FF0F172A"/><name val="Arial"/></font>
  </fonts>
  <fills count="3">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFCA8A04"/><bgColor indexed="64"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFE5E7EB"/></left>
      <right style="thin"><color rgb="FFE5E7EB"/></right>
      <top style="thin"><color rgb="FFE5E7EB"/></top>
      <bottom style="thin"><color rgb="FFE5E7EB"/></bottom>
      <diagonal/>
    </border>
  </borders>
  <cellStyleXfs count="1">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>
  </cellStyleXfs>
  <cellXfs count="4">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>
    <xf numFmtId="49" fontId="2" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyBorder="1"/>
  </cellXfs>
</styleSheet>"""
        zf.writestr("xl/styles.xml", styles_xml)

        for idx, _, items in sheet_entries:
            row_parts = [
                '    <row r="1" ht="24" customHeight="1">'
                '<c r="A1" s="1" t="inlineStr"><is><t>ID</t></is></c>'
                '<c r="B1" s="1" t="inlineStr"><is><t>Tên</t></is></c>'
                '<c r="C1" s="1" t="inlineStr"><is><t>Số Điện Thoại</t></is></c>'
                "</row>"
            ]
            for i, item in enumerate(items):
                r_num = i + 2
                seq_val = i + 1
                name_val = (item.get("author") or "").strip() or "Cá nhân (Đà Nẵng)"
                phone_val = str(item.get("phone") or "").strip()
                row_parts.append(
                    f'    <row r="{r_num}" ht="20" customHeight="1">'
                    f'<c r="A{r_num}" s="2"><v>{int(seq_val)}</v></c>'
                    f'<c r="B{r_num}" s="2" t="inlineStr"><is><t xml:space="preserve">{_xml_esc(name_val)}</t></is></c>'
                    f'<c r="C{r_num}" s="3" t="inlineStr"><is><t>{_xml_esc(phone_val)}</t></is></c>'
                    f"</row>"
                )
            sheet_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetViews>
    <sheetView workbookViewId="0">
      <pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>
    </sheetView>
  </sheetViews>
  <cols>
    <col min="1" max="1" width="10" customWidth="1"/>
    <col min="2" max="2" width="36" customWidth="1"/>
    <col min="3" max="3" width="22" customWidth="1"/>
  </cols>
  <sheetData>
{chr(10).join(row_parts)}
  </sheetData>
</worksheet>"""
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", sheet_xml)

    return buf.getvalue()
