# ACL — Automated Comic Localization (C1SE.80)

> **Nền tảng Web AI Lai & Human-in-the-Loop hỗ trợ dịch và biên tập truyện tranh Nhật → Việt đầu-cuối**  
> **Capstone Project 1 (CMU-SE 450)** · Trường Quốc tế, Đại học Duy Tân (Duy Tan University) · **Giảng viên hướng dẫn:** TS. Lê Thanh Long

[![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](#5-yêu-cầu-hệ-thống--cài-đặt)
[![FastAPI](https://img.shields.io/badge/FastAPI-REST_%26_SSE-009688?logo=fastapi&logoColor=white)](#2-kiến-trúc-hệ-thống--công-nghệ)
[![React](https://img.shields.io/badge/React_19-TypeScript_%2B_Vite-61DAFB?logo=react&logoColor=0F172A)](#2-kiến-trúc-hệ-thống--công-nghệ)
[![YOLOv8n](https://img.shields.io/badge/YOLOv8n-94.65%25_mAP%400.50-047857)](#4-kết-quả-đánh-giá-thực-nghiệm-manga109-8020)
[![MangaOCR](https://img.shields.io/badge/MangaOCR-94.85%25_Accuracy-0E7490)](#4-kết-quả-đánh-giá-thực-nghiệm-manga109-8020)
[![Tests](https://img.shields.io/badge/QA-75_E2E_Cases_%2B_90_Pytest-2563EB)](#8-chạy-kiểm-thử-tự-động-automated-tests)

- **Live HTTPS Demo:** https://cheddar-blatantly-rundown.ngrok-free.dev
- **GitHub Repository:** https://github.com/NHuyPhn21/C1SE.80_ACL

---

## Mục lục

1. [Giới thiệu tổng quan](#1-giới-thiệu-tổng-quan)
2. [Kiến trúc hệ thống & Công nghệ](#2-kiến-trúc-hệ-thống--công-nghệ)
3. [Tính năng cốt lõi & Ma trận phân quyền RBAC](#3-tính-năng-cốt-lõi--ma-trận-phân-quyền-rbac)
4. [Kết quả đánh giá thực nghiệm (Manga109 80/20)](#4-kết-quả-đánh-giá-thực-nghiệm-manga109-8020)
5. [Yêu cầu hệ thống & Cài đặt](#5-yêu-cầu-hệ-thống--cài-đặt)
6. [Hướng dẫn chạy ứng dụng (3 chế độ)](#6-hướng-dẫn-chạy-ứng-dụng-3-chế-độ)
7. [Cấu trúc thư mục dự án](#7-cấu-trúc-thư-mục-dự-án)
8. [Chạy kiểm thử tự động (Automated Tests)](#8-chạy-kiểm-thử-tự-động-automated-tests)
9. [Đội ngũ phát triển (Team C1SE.80)](#9-đội-ngũ-phát-triển-team-c1se80)

---

## 1. Giới thiệu tổng quan

Dịch thủ công một chương manga đen trắng (20–30 trang) thường mất **4–8 giờ** qua 5 công đoạn rời rạc: tìm bóng thoại, gõ chữ Nhật, dịch thuật, tẩy mực cũ và dàn lại chữ tiếng Việt.

**ACL (Automated Comic Localization)** hợp nhất toàn bộ quy trình vào **một không gian làm việc Web phân quyền 4 vai trò**, vận hành theo **Pipeline AI Lai 2 pha (Hybrid 2-Phase AI)** có chốt kiểm duyệt của con người (**Human-in-the-Loop**):

1. **Pha 1 — Local Vision & OCR (Miễn phí, ảnh gốc không rời máy chủ):**
   - Tải ảnh hàng loạt hoặc dán trực tiếp từ clipboard (`Ctrl + V`, tự động phóng nét ảnh nhỏ).
   - **YOLOv8n** (fine-tuned trên Manga109) phát hiện bóng thoại, tách vùng chồng lấn bằng **Voronoi Isolation** và sắp xếp thứ tự đọc phải-sang-trái (RTL).
   - **MangaOCR** trích xuất văn bản tiếng Nhật viết dọc, sau đó pipeline tự động **dừng tại cổng `WAITING_REVIEW`**.
2. **Chốt duyệt `Interactive Review Studio`:**
   - Biên tập viên kiểm tra, kéo/vẽ thêm/xóa & hoàn tác (`Undo`) khung bóng thoại và chỉnh văn bản tiếng Nhật trước khi gọi API dịch — ngăn lỗi OCR lan truyền và tiết kiệm quota dịch thuật.
3. **Pha 2 — Cloud MT, Tẩy chữ giữ viền & Dàn trang tiếng Việt:**
   - Dịch hàng loạt Nhật → Việt qua **DeepL API** (chính, khóa thuật ngữ bằng thẻ XML `<keep>`) kết hợp **Google Gemini API** (dự phòng tự động) và bộ **Custom Glossary** đồng nhất tên nhân vật/xưng hô.
   - Tách mặt nạ hình thái học bảo toàn viền đen bóng thoại + **Adaptive Clean Fill & OpenCV Telea** xóa sạch chữ Nhật trong ~1.9 giây/trang.
   - **Pillow Contour-Aware Typesetting** dàn chữ tiếng Việt ôm khít đường cong elip bóng thoại, chống tràn viền và xuất gói **Chapter ZIP** kèm `RELEASE_MANIFEST.txt`.

### Giao diện thực tế

| Interactive Review Studio (Kiểm duyệt OCR & Box) | Typesetting Studio (Đối chiếu & Tinh chỉnh Tiếng Việt) |
| :---: | :---: |
| ![Review Studio](docs/figures/poster/showcase_v2_review_wide.png) | ![Typesetting Studio](docs/figures/poster/showcase_v2_typesetting_wide.png) |

---

## 2. Kiến trúc hệ thống & Công nghệ

ACL áp dụng **Kiến trúc Client–Server 4 tầng** kết hợp **Hàng đợi xử lý nền 1-worker (Async Worker Queue)** theo mô hình *Modular Monolith* gọn nhẹ, ổn định trên phần cứng GPU phổ thông:

![C4 Container Architecture](docs/figures/slide_c4_container_architecture_v2.png)

| Thành phần | Công nghệ sử dụng | Lý do lựa chọn & Vai trò |
| :--- | :--- | :--- |
| **Frontend SPA** | `React 19`, `TypeScript`, `Vite` | Canvas kéo-vẽ bóng thoại mượt, dán ảnh `Ctrl+V` và nhận luồng tiến độ trực tiếp |
| **Backend & Queue** | `Python 3.11`, `FastAPI`, `SSE` | Chạy PyTorch AI gốc trên cùng runtime, đẩy tiến độ thời gian thực qua `Server-Sent Events` (có `polling fallback`) |
| **Cơ sở dữ liệu** | `SQLite` (12 bảng), `SQLAlchemy ORM` | Triển khai tức thì không cần cài DB server rời; quản lý người dùng, chương, bóng thoại, glossary, quota & log |
| **Phát hiện bóng thoại** | `YOLOv8n` (`6.2 MB`, fine-tuned) | Nhẹ (~3M tham số), không tràn VRAM GPU sinh viên, đạt **94.65% mAP@0.50** |
| **Nhận dạng chữ Nhật** | `MangaOCR` (ViT + Japanese BERT) | Tối ưu chuyên biệt cho chữ Nhật viết dọc (*tategaki*), furigana và font manga cách điệu |
| **Dịch thuật AI** | `DeepL API` + `Google Gemini API` | DeepL khóa chặt từ vựng Custom Glossary; Gemini tự động dự phòng khi chạm rate-limit |
| **Tẩy chữ & Dàn chữ** | `OpenCV Telea` + `Pillow` | Tẩy mực giữ viền bóng thoại và ngắt dòng tiếng Việt lọt lòng bóng thoại trong ~1.9 s/trang |
| **Bảo mật & Email** | `PBKDF2`, `Fernet`, `SMTP TLS` | Băm mật khẩu an toàn, mã hóa AES-128 khóa API riêng và gửi link khôi phục mật khẩu hạn 30 phút |

---

## 3. Tính năng cốt lõi & Ma trận phân quyền RBAC

Các thao tác theo vai trò được kiểm soát trên giao diện React và API FastAPI; yêu cầu thiếu phiên hợp lệ trả `HTTP 401`, còn thao tác vượt quyền trả `HTTP 403`:

Backend xác thực phiên đăng nhập trước khi kiểm tra vai trò; ID do client gửi không thay thế danh tính trong phiên. Phiên hết hạn sau 1 giờ, bị thu hồi khi đăng xuất hoặc đổi mật khẩu, và được lưu **trong bộ nhớ của một tiến trình backend**: khởi động lại backend sẽ yêu cầu đăng nhập lại. Cách này phù hợp triển khai một tiến trình, không dùng nhiều tiến trình backend hoặc nhiều máy chủ; cần kho phiên dùng chung trước khi mở rộng. Với HTTPS sau reverse proxy, cấu hình proxy tin cậy và chuyển tiếp `X-Forwarded-Proto` chính xác.

| Nhóm chức năng / Thao tác | Owner | Project Manager | Translator | Typesetter |
| :--- | :---: | :---: | :---: | :---: |
| Xóa dự án (`Delete Project`) | **✓** | ✗ (`403`) | ✗ (`403`) | ✗ (`403`) |
| Sửa dự án, mời thành viên, đổi vai trò, cấu hình API Key | **✓** | **✓** | ✗ (`403`) | ✗ (`403`) |
| Tạo/xóa chương, Upload ảnh, `Clear old results`, chạy AI Pipeline | **✓** | **✓** | ✗ (`403`) | ✗ (`403`) |
| **Review Studio** (vẽ/sửa/xóa/Undo box, sửa OCR, duyệt dịch) & **Custom Glossary** | **✓** | **✓** | **✓** | *Chỉ xem* (`403`) |
| **Typesetting Studio** (sửa lời thoại VI, cỡ chữ, căn lề, Re-render) & **Export ZIP** | **✓** | **✓** | *Chỉ xem* (`403`) | **✓** |

- **Kiểm soát hạn mức tháng (`Quota Enforcement`):** Mặc định giới hạn nguyên tử **500 lượt AI/tháng** cho mỗi dự án, tự động trả `HTTP 429 Too Many Requests` khi vượt ngưỡng để bảo vệ khóa API dùng chung (hỗ trợ gắn khóa DeepL/Gemini riêng theo dự án).

---

## 4. Kết quả đánh giá thực nghiệm (Manga109 80/20)

Đánh giá độc lập trên **100 trang Manga109** (`2.838` bóng thoại gán nhãn, kiểm tra `SHA-256 = 0` ảnh trùng lặp, chia **80 trang train / 20 trang validation**):

| Tiêu chí đánh giá | Mục tiêu đề ra | Kết quả đạt được | Ghi chú đo lường |
| :--- | :---: | :---: | :--- |
| **Phát hiện bóng thoại (`YOLOv8n`)** | `≥ 85%` | **94.65% mAP@0.50** | Đỉnh **95.62%** · Precision `91.82%` · Recall `88.10%` (20 trang val, 502 box) |
| **Đọc chữ Nhật (`MangaOCR`)** | `≥ 80%` | **94.85%** | Đúng `442 / 466` ký tự (`CER = 5.15%`) trên 37 bóng thoại kiểm thử độc lập |
| **Tốc độ xử lý ước tính** | `< 30 s / ảnh` | **6.36 s / ảnh (ước tính)** | Đo local sau warm-up: `3.05 s` phát hiện/OCR + `1.91 s` tẩy/dàn chữ mẫu; cộng `1.4 s` giả định cho Cloud API, không phải thời gian API đã đo. |
| **Thời gian làm thủ công tiết kiệm** | `Tới 80%` | **~80%** | Pilot thực tế 2 trang đôi (37 bóng): giảm từ `~15 phút` xuống `~3 phút` |
| **Kiểm thử chất lượng (QA)** | `100% Pass` | **75 / 75** & **90 / 90** | `75` kịch bản chức năng/E2E (`73` tự động API & Playwright, `1` kiểm tra trực quan thủ công, `1` chờ tự động hóa) + `90` bài hồi quy `Pytest` |

---

## 5. Yêu cầu hệ thống & Cài đặt

### Yêu cầu môi trường
- **Hệ điều hành:** Windows 10/11 64-bit (hoặc Linux/macOS).
- **Python:** `3.11` (hỗ trợ tăng tốc GPU CUDA nếu có, vẫn chạy tốt trên CPU).
- **Node.js:** `20+` kèm `npm`.
- **Trọng số YOLOv8n:** đã đặt sẵn tại `models/yolo/manga_v14/weights/best.pt` (`6.2 MB`).

### Bước 1 — Cài đặt Backend & Khởi tạo Database

Mở **PowerShell** tại thư mục gốc của dự án:

```powershell
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python setup_db.py
```

*(Nếu PowerShell chặn chạy script lần đầu, chạy trước lệnh: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`)*

### Bước 2 — Cấu hình biến môi trường (`.env`)

Sao chép file mẫu `.env.example` sang `.env`:

```powershell
Copy-Item .env.example .env
```

Mở file `.env` và điền khóa API của bạn:

| Biến môi trường | Bắt buộc | Mô tả |
| :--- | :---: | :--- |
| `DEEPL_API_KEY` | Khuyến nghị | Khóa DeepL API mặc định (engine dịch chính Nhật → Việt) |
| `GEMINI_API_KEY` | Khuyến nghị | Khóa Google Gemini API (engine dự phòng & xử lý ngữ cảnh) |
| `GEMINI_MODEL` | Tùy chọn | Tên model Gemini (mặc định: `gemini-2.5-flash`) |
| `ACL_MONTHLY_QUOTA` | Tùy chọn | Hạn mức request AI mỗi dự án/tháng (mặc định: `500`) |
| `APP_BASE_URL` | Tùy chọn | URL giao diện để tạo link trong email khôi phục mật khẩu (`http://localhost:5173`) |
| `SMTP_HOST` / `SMTP_PORT` | Tùy chọn | Máy chủ SMTP gửi email đặt lại mật khẩu (mặc định: `smtp.gmail.com` / `587`) |
| `SMTP_USER` / `SMTP_PASSWORD` | Tùy chọn | Email gửi & Mật khẩu ứng dụng Gmail 16 ký tự (App Password) |
| `NGROK_STATIC_DOMAIN` | Tùy chọn | Tên miền tĩnh ngrok khi chạy script public HTTPS dưới nền |

### Bước 3 — Cài đặt Frontend

```powershell
cd frontend
npm install
cd ..
```

---

## 6. Hướng dẫn chạy ứng dụng (3 chế độ)

### Chế độ A — Development (2 cổng riêng cho lập trình viên)

Nháy đúp trực tiếp hoặc chạy trên 2 cửa sổ PowerShell:

- **Terminal 1 — Backend FastAPI (`http://127.0.0.1:5000`):**
  ```powershell
  .\run_backend.bat
  ```
- **Terminal 2 — Frontend Vite (`http://localhost:5173`):**
  ```powershell
  .\run_frontend.bat
  ```

Truy cập:
- Giao diện Web Studio: `http://localhost:5173`
- Tài liệu Swagger API: `http://127.0.0.1:5000/docs`
- Kiểm tra trạng thái server: `http://127.0.0.1:5000/health`

### Chế độ B — Production 1 cổng duy nhất (Single-Port Local)

Sau khi build `frontend/dist`, FastAPI tự phục vụ luôn cả giao diện React SPA, REST/SSE API và ảnh `/media` trên cùng cổng `5000`:

```powershell
npm --prefix frontend run build
.\venv\Scripts\python.exe -m uvicorn fastapi_app:app --host 0.0.0.0 --port 5000
```

Mở trực tiếp trên trình duyệt: `http://127.0.0.1:5000`

### Chế độ C — Chạy ngầm Online HTTPS qua ngrok (1 cú click trên Windows)

Phù hợp khi trình diễn Live Demo mà không cần giữ cửa sổ terminal trên màn hình:

- **Bật server + ngrok chạy ẩn dưới nền:** nháy đúp `start_golive_background.bat`
- **Tắt sạch toàn bộ tiến trình chạy ngầm:** nháy đúp `stop_golive.bat`

---

## 7. Cấu trúc thư mục dự án

```text
C1SE.80_ACL/
├── ai_core/                     # Lõi AI: Huấn luyện YOLOv8n, MangaOCR + Voronoi, DeepL/Gemini + Glossary
│   ├── split_data.py            # Chia tập dữ liệu Manga109 80/20 & khử trùng SHA-256
│   ├── train_yolo.py            # Script fine-tune YOLOv8n (50 epochs)
│   ├── text_extractor.py        # Phát hiện bóng thoại, tách vùng Voronoi & đọc MangaOCR
│   └── translator.py            # Dịch thuật DeepL (XML <keep>) + Gemini fallback & đồng nhất xưng hô
├── backend/                     # Tầng API, Database, Worker & Xử lý ảnh
│   ├── api.py                   # Toàn bộ REST/SSE endpoints & kiểm tra phân quyền RBAC
│   ├── database.py              # Kết nối SQLite & khởi tạo session SQLAlchemy
│   ├── models.py                # Định nghĩa 12 bảng cơ sở dữ liệu
│   ├── schemas.py               # Pydantic request/response schemas
│   ├── queue_worker.py          # Hàng đợi bất đồng bộ 1-worker kiểm soát VRAM
│   ├── pipeline.py              # Điều phối Pipeline 2 pha (dừng tại WAITING_REVIEW)
│   └── image_utils.py           # Mặt nạ giữ viền, OpenCV Telea & Pillow Contour Typesetting
├── services/                    # Tầng nghiệp vụ (Auth, Workspace, Team RBAC, Queue, Review, Settings, Mailer)
├── frontend/                    # Giao diện React 19 + TypeScript + Vite (Workspace, Chapter, Queue, Review, Typesetting, Team, Settings)
├── models/yolo/manga_v14/       # Trọng số YOLOv8n đã fine-tune (weights/best.pt - 6.2 MB)
├── assets/fonts/                # Bộ font tiếng Việt chuyên dụng cho truyện tranh
├── data/                        # Thư mục lưu ảnh tải lên, mask, ảnh sạch & ảnh thành phẩm (gitignored)
├── docs/                        # Hồ sơ thiết kế, báo cáo kỹ thuật, kiểm thử, Slide & Poster A0
├── tests/                       # Bộ Unit & Integration Tests tự động (Pytest)
├── fastapi_app.py               # Điểm vào ứng dụng FastAPI & phục vụ SPA một cổng
├── setup_db.py                  # Script khởi tạo nhanh cơ sở dữ liệu acl.db
├── start_golive_background.bat  # Bật ngầm Backend + ngrok HTTPS trên Windows
└── stop_golive.bat              # Dừng toàn bộ tiến trình Backend + ngrok chạy ngầm
```

---

## 8. Chạy kiểm thử tự động (Automated Tests)

Chạy bộ kiểm thử tự động bằng `pytest` trong môi trường ảo `venv`:

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_translator_glossary.py tests/test_settings_and_typesetting.py tests/test_api_quota.py tests/test_quota_http.py tests/test_queue_stream.py tests/test_workspace_upload_integration.py tests/test_review_typeset_api.py tests/test_workspace_and_queue.py tests/test_quan_workspace_queue.py tests/test_sqlite_auth_and_team.py tests/test_review_service.py tests/test_auth_service.py tests/test_password_reset_mailer.py tests/test_error_handler.py -q
```

Kiểm tra nhanh biên dịch TypeScript & đóng gói giao diện Frontend:

```powershell
npm --prefix frontend run build
```

---

## 9. Đội ngũ phát triển (Team C1SE.80)

Đồ án **Capstone Project 1 (CMU-SE 450)** — Khoa Khoa học Máy tính / Trường Quốc tế, **Đại học Duy Tân (Duy Tan University)**:

- **Giảng viên hướng dẫn (Mentor):** TS. Lê Thanh Long (*Dr. Le Thanh Long*)
- **Thành viên nhóm C1SE.80:**
  - **Phan Nhật Huy (Lead / Scrum Master)** — Backend Architecture, Fine-tuned YOLOv8n, MangaOCR, Image Cleaning & Queue Worker
  - **Phan Văn Quân (Product Owner)** — System Analysis (SRS/SAD), Workspace & Project RBAC, QA Testing
  - **Lê Châu Thiên Phú (Developer)** — Interactive Review Studio Canvas, Draft/Undo & Typesetting Studio
  - **Phan Thanh Hoàng (Developer)** — UI/UX System, Chapter Upload, Custom Glossary & Live SSE Queue Monitor
  - **Phan Nhật Huy (Developer / QA)** — Authentication, SMTP Password Recovery & 75 End-to-End Test Cases
