# Đà Nẵng Contact Radar

Hệ thống cào và quản lý **SĐT di động cá nhân tại Đà Nẵng** chạy đa luồng từ 3 nguồn:
- **Bot Web (`crawl_web_http.py`)**: chia **102 chuyên mục/quận Đà Nẵng** trên 11 sàn (Homedy, CafeLand, Batdongsan.vn, Nhadat247, Phongtro123, Tromoi, Thuephongtro, BDS123, Alonhadat, RongBay, Guland) cho nhiều worker chạy song song.
- **Bot Facebook (`crawl_facebook_http.py`)**: xoay chiều **106 hội nhóm Đà Nẵng**, chia nhóm cho nhiều worker song song (hỗ trợ dán 1 hoặc nhiều Cookie acc phụ), đọc bài viết và **quét bình luận ngay lập tức** cho từng bài.
- **Bot Threads (`crawl_threads_http.py`)**: chia từ khóa Đà Nẵng cho nhiều worker song song, quét cả bài gốc lẫn bình luận/reply.

Bộ lọc tự động chặn: **ngoài tỉnh** (Hà Nội, TP.HCM, Quảng Nam và các tỉnh khác), **doanh nghiệp/công ty/TNHH**, **sàn BĐS/đại lý ô tô/kho xưởng/văn phòng**, **bác sĩ/phòng khám/nha khoa/thẩm mỹ viện**.

---

## 1. Dành cho AI Agent (Đọc để cài & chạy tự động)

Nếu bạn là AI coding assistant được giao nhiệm vụ chạy dự án này cho người dùng, thực hiện đúng thứ tự sau:

1. **Yêu cầu môi trường**: Python `3.9` – `3.11` (khuyến nghị `3.11`, xem `.python-version`).
2. **Tạo virtualenv & cài thư viện**:
   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install --upgrade pip
   .venv/bin/python -m pip install -r requirements.txt
   ```
3. **Tạo file `.env` chạy local (SQLite)** nếu chưa có — đặt tài khoản đăng nhập mới cho người dùng:
   ```env
   DB_TYPE=sqlite
   DATA_DIR=./local_data
   DB_PATH=./local_data/dn_phones.db
   HOST=127.0.0.1
   PORT=8765
   BACKEND_API_URL=http://127.0.0.1:8765/api/crawler/posts
   ADMIN_USER=admin
   ADMIN_PASSWORD=changeme123
   ```
   *(Thay `changeme123` bằng mật khẩu tùy chọn và báo lại tài khoản/mật khẩu cho người dùng.)*
4. **Khởi động server** (macOS / Linux / WSL):
   ```bash
   mkdir -p local_data/logs
   .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8765
   ```
   *(Trên **Windows PowerShell**, đổi `.venv/bin/python` thành `.venv\Scripts\python.exe`. Xem mục 3 bên dưới về cách bật bot trên Windows native.)*
5. **Kiểm tra server đã sống**:
   ```bash
   curl -fsS http://127.0.0.1:8765/api/health
   ```
   Thành công khi trả JSON có `"status": "ok"` và `"db_stats"`.
6. **Mở giao diện web**: truy cập `http://127.0.0.1:8765`, đăng nhập bằng `ADMIN_USER` / `ADMIN_PASSWORD` trong `.env`, sau đó bấm nút **Bật bot** trên giao diện.

---

## 2. Cách chạy nhanh trên macOS

### Cách A — Nhanh nhất (1 click)
1. Tải dự án về máy:
   ```bash
   git clone https://github.com/datcao-deli/dn-contact-radar.git
   cd dn-contact-radar
   ```
2. Tạo file `.env` ở thư mục gốc để đặt tài khoản đăng nhập của riêng bạn:
   ```env
   ADMIN_USER=admin
   ADMIN_PASSWORD=mat_khau_cua_ban
   ```
3. Cấp quyền chạy (chỉ cần làm 1 lần đầu) rồi mở:
   ```bash
   chmod +x mo_macbook.command
   ./mo_macbook.command
   ```
   Script sẽ tự tạo `.venv`, cài `requirements.txt`, chạy server tại `http://127.0.0.1:8765` (dữ liệu lưu riêng trong thư mục `macbook/dn_phones.db`) và tự mở trình duyệt.

### Cách B — Chạy bằng Terminal
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
ADMIN_USER=admin ADMIN_PASSWORD=mat_khau_cua_ban DB_TYPE=sqlite DATA_DIR="$PWD/local_data" DB_PATH="$PWD/local_data/dn_phones.db" BACKEND_API_URL="http://127.0.0.1:8765/api/crawler/posts" .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8765
```
Sau đó mở trình duyệt vào `http://127.0.0.1:8765`.

---

## 3. Cách chạy trên Linux / WSL / Windows

### Linux hoặc Windows dùng WSL (Ubuntu)
Chạy giống hệt macOS (Cách B ở trên). Nút bật/tắt 3 bot trực tiếp trên giao diện web hoạt động đầy đủ vì dùng supervisor `/bin/sh`.

### Windows (PowerShell trực tiếp, không dùng WSL)
```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```
Tạo file `.env` với nội dung:
```env
DB_TYPE=sqlite
DATA_DIR=./local_data
DB_PATH=./local_data/dn_phones.db
HOST=127.0.0.1
PORT=8765
BACKEND_API_URL=http://127.0.0.1:8765/api/crawler/posts
ADMIN_USER=admin
ADMIN_PASSWORD=mat_khau_cua_ban
```
Mở terminal chạy web server:
```powershell
.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8765
```
> **Lưu ý Windows native**: Nút bật bot tự động trên web dùng `/bin/sh` (macOS/Linux/WSL). Nếu chạy thẳng trên Windows không qua WSL, mở thêm các cửa sổ PowerShell riêng và chạy trực tiếp từng bot:
> ```powershell
> .venv\Scripts\python.exe crawl_web_http.py
> .venv\Scripts\python.exe crawl_facebook_http.py
> .venv\Scripts\python.exe crawl_threads_http.py
> ```

---

## 4. Hướng dẫn sử dụng trên giao diện Web

1. Truy cập `http://127.0.0.1:8765` và đăng nhập bằng `ADMIN_USER` / `ADMIN_PASSWORD`.
2. **Bật / Tắt Bot**: bấm bật từng bot (`Facebook`, `Threads`, `Web`) hoặc **Chạy tất cả / Dừng tất cả**.
3. **Cấu hình nguồn & dán Cookie Facebook**:
   - Bấm **Nguồn & Nhật ký** để thêm/bớt nhóm Facebook, từ khóa Threads, link Web, và xem nhật ký chạy trực tiếp của từng worker (`[W1..W10]`, `[FB-W1..FB-W6]`, `[TH-W1..TH-W4]`).
   - **Cookie Facebook (tùy chọn nhưng nên có để cào nhóm Facebook + bình luận)**:
     - Dùng **tài khoản Facebook phụ**, mở Facebook trên trình duyệt → F12 → Network → chọn 1 request bất kỳ tới `facebook.com` → copy chuỗi `Cookie` (chứa `c_user=...; xs=...;`).
     - Dán vào ô **Cookie Facebook** rồi bấm **Lưu nguồn quét**.
     - **Hỗ trợ nhiều Cookie**: dán **mỗi dòng 1 cookie** của nhiều acc phụ khác nhau → Bot Facebook tự chia mỗi worker cầm 1 cookie riêng chạy song song (tối đa 6 luồng), vừa nhanh vừa hạn chế checkpoint.
4. **Lọc & Xuất dữ liệu**:
   - Lọc theo **Chưa xuất / Đã xuất**, theo **Quận Đà Nẵng**, hoặc tìm theo tên / SĐT.
   - Bấm xuất **Excel (.xlsx)** hoặc **CSV** — các số đã xuất sẽ được đánh dấu `Đã xuất` để lần sau không xuất trùng và không bao giờ bị tác vụ dọn dữ liệu tự động xóa nhầm.

---

## 5. Tùy chỉnh tốc độ đa luồng (Biến môi trường)

Hệ thống tự nhận diện chạy **Local (máy cá nhân)** hay **Render Free (512MB RAM)** để chia số luồng phù hợp. Có thể chỉnh tay trong `.env`:

| Biến môi trường | Mặc định Local | Mặc định Render | Ý nghĩa |
|---|---|---|---|
| `WEB_WORKERS` | `10` | `4` | Số worker Web chia 102 chuyên mục/quận chạy song song |
| `WEB_DETAIL_WORKERS` | `4` | `3` | Số luồng đọc chi tiết tin bên trong mỗi worker Web |
| `WEB_PER_DOMAIN_WORKERS` | `3` | `2` | Giới hạn tối đa luồng chạm cùng 1 tên miền (tránh 429) |
| `FB_WORKERS` | `3` (1 cookie) / `≤6` (nhiều cookie) / `5` (công khai) | `2`–`3` | Số worker chia 106 nhóm Facebook |
| `THREADS_WORKERS` | `4` | `2` | Số worker chia từ khóa Threads |
| `CRAWL_INTERVAL_SECONDS` | `1800` | `1800` | Thời lượng 1 phiên quét (giây) |

---

## 6. Deploy lên Render Free + TiDB Cloud (chạy 1 cụm hoặc nối song song 2+ tài khoản)

File cấu hình sẵn nằm ở `render.yaml` và mẫu biến môi trường ở `.env.example`.

### 6.1. Chạy 1 cụm cơ bản
1. Tạo tài khoản **TiDB Cloud Serverless** (miễn phí) để lưu dữ liệu vĩnh viễn không bị mất khi Render khởi động lại.
2. Trên **Render.com** → tạo **Web Service** nối với repo GitHub này:
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `python main.py`
3. Thêm các Environment Variables trên Render:
   - `PYTHON_VERSION=3.11.9`, `DB_TYPE=mysql`
   - `MYSQL_HOST`, `MYSQL_PORT=4000`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DB=dn_phones_db`
   - `ADMIN_USER`, `ADMIN_PASSWORD`
   - `ENABLE_KEEP_ALIVE=1`, `PING_URL=https://<ten-app-cua-ban>.onrender.com`

### 6.2. Nối 2 tài khoản Render + 2 tài khoản TiDB chạy song song & tự chuyển dự phòng (vượt trần Free tier)
Hệ thống hỗ trợ nối cùng lúc **2+ tài khoản TiDB** và **2+ tài khoản Render** từ **cùng 1 repo GitHub**:

1. **Đổ trước danh sách `Đã xuất` từ MacBook lên TiDB #2 mới** (1 lần duy nhất để cụm #2 không xuất trùng):
   - Tạo file `.env.tidb.2` trên máy (cùng định dạng `.env.tidb`, điền thông tin TiDB #2).
   - Chạy:
     ```bash
     .venv/bin/python sync_db_to_tidb.py --env .env.tidb.2
     ```
2. **Trên Render #1 (tài khoản cũ)** — đặt Environment Variables:
   - `MYSQL_HOST/USER/PASSWORD` = **TiDB #1** (chính)
   - `MYSQL_FALLBACK_HOST/USER/PASSWORD` = **TiDB #2** (dự phòng + đồng bộ 2 chiều mỗi 15 phút)
   - `NODE_INDEX=0`, `NODE_TOTAL=2` (tự nhận nửa nguồn đầu, không cào trùng Render #2)
   - `ENABLE_KEEP_ALIVE=1`, `PING_URL=https://<render-1>.onrender.com,https://<render-2>.onrender.com`
3. **Trên Render #2 (tài khoản mới)** — nối **cùng repo GitHub này**, đặt Environment Variables:
   - `MYSQL_HOST/USER/PASSWORD` = **TiDB #2** (chính)
   - `MYSQL_FALLBACK_HOST/USER/PASSWORD` = **TiDB #1** (dự phòng + đồng bộ 2 chiều mỗi 15 phút)
   - `NODE_INDEX=1`, `NODE_TOTAL=2` (tự nhận nửa nguồn còn lại)
   - `ENABLE_KEEP_ALIVE=1`, `PING_URL=https://<render-2>.onrender.com,https://<render-1>.onrender.com`
4. **Cơ chế hoạt động tự động**:
   - Khi **cả 2 TiDB còn hạn mức**: Render #1 ghi TiDB #1, Render #2 ghi TiDB #2, cứ 15 phút tự đồng bộ SĐT mới và trạng thái `Đã xuất` qua lại giữa 2 TiDB.
   - Khi **1 TiDB hết hạn mức Free (50M RU)**: cả 2 Render tự chuyển mạch sang cụm TiDB còn lại (`🔀 tự động chuyển sang TiDB dự phòng`) mà không sập web; khi đầu tháng TiDB cũ reset hạn mức sẽ tự hồi lại.
   - Khi **1 Render hết 750 giờ/tháng**: Render còn lại vẫn chạy độc lập và vẫn xem/xuất được toàn bộ dữ liệu.
   - Trên MacBook, `tidb_pull.py` tự quét tất cả file `.env.tidb*` (`.env.tidb`, `.env.tidb.2`, ...) kéo gom về `macbook/dn_phones.db` và tự bỏ qua cụm nào đang hết quota.

---

## 7. Cấu trúc file chính

- `main.py` — điểm khởi chạy FastAPI + scheduler tự phục hồi bot & dọn data rác chưa xuất khi boot.
- `config.py` — cấu hình đường dẫn DB, danh sách mặc định 106 nhóm FB, từ khóa Threads, 82 link Web Đà Nẵng.
- `database.py` — lớp DB hỗ trợ cả SQLite (local) và MySQL/TiDB Cloud (online).
- `utils.py` — trích xuất SĐT, tách tên liên hệ, bộ lọc nghiêm ngặt Đà Nẵng & chặn doanh nghiệp/bác sĩ/nha khoa/thẩm mỹ.
- `crawl_web_http.py` — Bot Web đa luồng (`W1..W10`).
- `crawl_facebook_http.py` — Bot Facebook đa luồng (`FB-W1..FB-WN`) + đọc bình luận ngay từng bài + hỗ trợ nhiều cookie.
- `crawl_threads_http.py` — Bot Threads đa luồng (`TH-W1..TH-W4`) + đọc bình luận/reply.
- `crawler_service.py` — quản lý bật/tắt, watchdog tự khởi động lại bot, hẹn giờ phiên quét.
- `routers/` — API đăng nhập (`auth_routes.py`), quản lý bot & log (`crawler_routes.py`), quản lý/xuất SĐT (`posts_routes.py`).
- `index.html`, `login.html` — giao diện web quản trị.

---

## 8. Xử lý lỗi hay gặp

- **Cổng 8765 đã bị chiếm (`Address already in use`)**:
  - macOS/Linux: chạy `lsof -nP -iTCP:8765 -sTCP:LISTEN` để xem PID đang giữ cổng rồi `kill <PID>`, hoặc đổi `PORT=8766` và `BACKEND_API_URL=http://127.0.0.1:8766/api/crawler/posts`.
- **Bot Facebook báo "nhóm khóa đăng nhập"**:
  - Facebook chặn đọc bài nhóm khi không đăng nhập. Dán Cookie tài khoản phụ vào **Nguồn & Nhật ký → Cookie Facebook → Lưu nguồn quét**.
- **Không đăng nhập được giao diện web**:
  - Kiểm tra lại `ADMIN_USER` và `ADMIN_PASSWORD` trong file `.env`, sau đó khởi động lại server.
- **Không có thư viện `primp` khi cài trên Python quá mới (3.13+)**:
  - Dùng Python `3.11` theo đúng `.python-version` (hệ thống vẫn tự fallback sang `requests.Session` nếu thiếu `primp`).
