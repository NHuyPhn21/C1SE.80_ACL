# TRỌN BỘ 14 MÃ NGUỒN MERMAID CHUẨN CỦA DỰ ÁN ACL (C1SE.80)

> Cách dùng: Copy từng khối mã bên dưới dán trực tiếp vào [https://mermaid.live](https://mermaid.live) (hoặc Draw.io `Arrange -> Insert -> Advanced -> Mermaid`) để xuất ảnh PNG/SVG đồng bộ 100% phong cách. Tất cả cú pháp đã được kiểm tra tương thích chuẩn với Mermaid v10/v11 (không dùng `Tesseract`, không dùng `Streamlit`, đủ 12 bảng SQLAlchemy).

---

## NHÓM 1: 9 SƠ ĐỒ CHO PROPOSAL, ARCHITECTURE (SAD) & DATABASE DESIGN

### 1. System Context Diagram (Proposal Fig 2 & Architecture Fig 1)
```mermaid
flowchart TB
    User["User (Scanlation Team Member)\nOwner / PM / Translator / Typesetter"]
    ACL(("ACL System\n(Automated Comic Localization)\nReact 19 SPA + FastAPI"))
    TransAPI["Cloud Translation APIs\n(DeepL / Google Gemini)"]
    Mail["SMTP Email Service\n(Gmail SMTP STARTTLS)"]

    User -->|"[1] Create Projects, upload batches & manage Glossary"| ACL
    User -->|"[2] Review AI output (BBox & OCR text)"| ACL
    User -->|"[3] Edit Typesetting & manage API keys"| ACL
    ACL -->|"[4] Live SSE progress & return Manifest ZIP"| User

    ACL -->|"[5] Send approved OCR text (with Custom Glossary)"| TransAPI
    TransAPI -->|"[6] Return translated Vietnamese text"| ACL

    ACL -->|"[7] Trigger alerts (Quota warnings, Password reset)"| Mail
    Mail -->|"[8] Deliver transactional emails"| User
```

### 2. Component-and-Connector (C&C) Runtime View (Architecture Fig 2 — Chuẩn SEI C&C)
```mermaid
flowchart LR
    Client["[client]\nReact SPA Client\n(Browser UI, Canvas & SSE Listener)"]

    Server["[server]\nFastAPI REST Server\n(Auth/RBAC & HTTP 429 Quota Lock)"]
    Worker["[orchestrator]\nTask Queue Worker\n(ThreadPoolExecutor Runtime)"]
    SSE["[streamer]\nSSE Stream Broker\n(/queue/stream Pusher)"]

    F1["[filter]\nYOLOv8 Detector"]
    F2["[filter]\nMangaOCR Engine"]
    F3["[filter]\nTranslation Client\n(DeepL / Gemini + Glossary)"]
    F4["[filter]\nOpenCV Telea Inpainter"]
    F5["[filter]\nSafe-Zone Typesetter"]

    DB[("Relational DB\n(SQLite / PostgreSQL - 12 Tables)")]
    FS[("Media File Store\n(Raw / Clean / Rendered / ZIP)")]

    TransAPI["[external]\nDeepL & Google Gemini APIs"]
    Mail["[external]\nSMTP Email Server"]

    Client <-->|"Sync HTTP/REST (JSON)"| Server
    SSE -.->|"Async SSE Push (text/event-stream)"| Client

    Server -.->|"Async Enqueue Job"| Worker
    Worker -.->|"Emit Progress & Logs"| SSE

    Worker -.->|"Dispatch Phase 1"| F1
    F1 ==>|"Pipe: BBox Regions"| F2
    F2 -.->|"Checkpoint: AWAITING_REVIEW"| Worker

    Server -->|"Phase 2: Approved OCR (/api/translate)"| F3
    F3 <-->|"HTTPS TLS (REST / JSON)"| TransAPI
    F3 ==>|"Pipe: Translated Text"| F4
    F4 ==>|"Pipe: Cleaned Page"| F5

    Server <-->|"SQLAlchemy ORM"| DB
    Worker <-->|"SQLAlchemy ORM"| DB
    SSE -->|"Poll State"| DB
    Worker <-->|"Read/Write Images"| FS
    F5 -->|"Write Rendered Page & ZIP"| FS
    Server -->|"SMTP STARTTLS"| Mail
```

### 3. C4 Container Diagram (Architecture Fig 3)
```mermaid
flowchart TB
    User(("Scanlation User\nPM / Translator / Typesetter"))

    subgraph Boundary["ACL System Boundary"]
        SPA["React 19 SPA Container\nTechnology: TypeScript, Vite 6"]
        API["FastAPI Backend Container\nTechnology: Python, FastAPI, SSE"]
        Orch["Task Queue & SMTP Mailer Container\nTechnology: ThreadPoolExecutor, smtplib"]
        Engine["AI Pipeline Engine Container\nTechnology: YOLOv8, MangaOCR, OpenCV Telea, Pillow"]
        DB[("Relational Database\nSQLite / PostgreSQL (12 Tables)")]
        FS[("File Storage\ndata/raw, cleaned, rendered, exports")]
    end

    TransAPI["Cloud Translation APIs\nDeepL API & Google Gemini"]
    SMTP["Transactional Email Server\nSMTP (STARTTLS)"]

    User -->|"Uses HTTPS"| SPA
    SPA <-->|"REST JSON & SSE Stream"| API
    API -->|"Enqueues jobs & triggers alerts"| Orch
    Orch -->|"Dispatches AI stages"| Engine
    API <-->|"Reads/Writes via SQLAlchemy"| DB
    Orch <-->|"Updates task status & logs"| DB
    Engine <-->|"Reads/Writes comic images"| FS
    Engine <-->|"Translation Requests (HTTPS)"| TransAPI
    Orch -->|"Sends reset & quota emails (SMTP)"| SMTP
```

### 4. Component Diagram — React 19 SPA Frontend (Architecture Fig 4)
```mermaid
flowchart TB
    subgraph SPA["React 19 + TypeScript Single-Page Application (frontend/src/)"]
        subgraph Views["Authenticated Workspace & Studio Views"]
            V1["Auth & Password Recovery\n(Login, Register, Reset Token)"]
            V2["Project Workspace\n(Series Grid, Create/Edit/Delete)"]
            V3["Team & Roles (RBAC)\n(Invite Members, Switch Roles)"]
            V4["Chapter Studio\n(Multi-Chapter Picker & Batch Upload)"]
            V5["Queue Monitor\n(Live SSE Progress, KPIs & ZIP Export)"]
            V6["Interactive Review Studio\n(Side-by-Side BBox Undo, Draft & Flag)"]
            V7["Typesetting Studio\n(Font Size, Align L/C/R & Live Render)"]
            V8["Personal Settings & Glossary\n(Fernet API Key, Glossary CRUD & Quota)"]
        end

        RestClient["Typed REST API Client (api.ts)\nfetch Wrapper + ApiRequestError (401 / 403 / 429)"]
        SSEClient["SSE Stream Client (EventSource)\n/api/projects/{id}/queue/stream Auto-Sync"]
    end

    Backend["FastAPI Backend Router (/api/* & /media/*)"]

    V1 & V2 & V3 & V4 & V6 & V7 & V8 --> RestClient
    V5 --> RestClient
    V5 --> SSEClient
    RestClient <-->|"HTTP REST JSON"| Backend
    Backend -.->|"text/event-stream"| SSEClient
```

### 5. Component Diagram — Queue Orchestrator & 2-Phase AI Pipeline (Architecture Fig 5)
```mermaid
flowchart TB
    subgraph Core["Application Orchestration & Concurrency Control"]
        Ctrl["FastAPI Pipeline Controller"]
        Quota["Atomic Quota Guard\n(BEGIN IMMEDIATE - HTTP 429)"]
        Pool["ThreadPoolExecutor Queue\n(Bounded GPU/CPU Concurrency)"]
    end

    subgraph Phase1["Phase 1: Automated Extraction & Human Checkpoint"]
        S1["1. YOLOv8 Bubble Detector\n(IoU > 0.35 & RTL Reading Order)"]
        S2["2. MangaOCR Engine\n(JP & Embedded Latin Extraction)"]
        S3["3. Human Review Gate\n(Status: AWAITING_REVIEW)"]
    end

    subgraph Phase2["Phase 2: Localization, Restoration & Typesetting"]
        S4["4. Custom Glossary & Fernet Key Loader\n(System Default or Custom Project Key)"]
        S5["5. Translation Adapter\n(Primary DeepL API + Gemini LLM Fallback)"]
        S6["6. OpenCV Telea Inpainting\n(Morphological Text Mask Removal)"]
        S7["7. Safe-Zone Typesetting Engine\n(Pillow Interior Fit & Anti-Overlap)"]
        S8["8. Manifest ZIP Exporter\n(Images + RELEASE_MANIFEST.txt)"]
    end

    DB[("SQLite / PostgreSQL DB\n(12 Tables)")]
    Disk[("Local Media Storage\n(raw / cleaned / rendered)")]
    CloudTrans["DeepL & Google Gemini APIs"]

    Ctrl --> Quota --> Pool --> S1 --> S2 --> S3
    S3 -.->|"Persist Regions & Pause"| DB
    S3 -->|"User Approves OCR (/api/translate)"| S4
    S4 --> S5 <-->|"HTTPS"| CloudTrans
    S5 --> S6 --> S7 --> S8
    S1 & S6 & S7 & S8 <--> Disk
    Pool & S7 --> DB
```

### 6. Core Domain Class Diagram — Đủ 12 SQLAlchemy Models (Architecture Fig 6)
```mermaid
classDiagram
    class ProjectRole {
        <<enumeration>>
        Owner
        ProjectManager
        Translator
        Typesetter
    }

    class TaskStatus {
        <<enumeration>>
        QUEUED
        RUNNING
        AWAITING_REVIEW
        COMPLETED
        FAILED
    }

    class TextAlignment {
        <<enumeration>>
        left
        center
        right
    }

    class User {
        +int id
        +string username
        +string email
        +string password_hash
        +string role
        +datetime created_at
    }

    class PasswordResetToken {
        +int id
        +int user_id
        +string token_hash
        +datetime expires_at
        +datetime used_at
        +datetime created_at
    }

    class Project {
        +int id
        +int owner_id
        +string title
        +string description
        +datetime created_at
    }

    class ProjectMembership {
        +int id
        +int project_id
        +int user_id
        +string project_role
        +datetime joined_at
    }

    class ApiKeyConfig {
        +int id
        +int project_id
        +string provider
        +string encrypted_key
        +bool is_active
    }

    class CustomGlossary {
        +int id
        +int project_id
        +string source_term
        +string target_term
        +datetime created_at
    }

    class ApiUsage {
        +int id
        +int project_id
        +string action
        +datetime created_at
    }

    class Chapter {
        +int id
        +int project_id
        +int chapter_number
        +string chapter_name
        +datetime created_at
    }

    class ComicPage {
        +int id
        +int chapter_id
        +int page_number
        +string original_path
        +string clean_path
        +string rendered_path
        +string status
    }

    class QueueTask {
        +int id
        +int chapter_id
        +string status
        +int progress_percent
        +datetime created_at
        +datetime updated_at
    }

    class TextRegion {
        +int id
        +int page_id
        +string bbox_json
        +string original_text
        +string translated_text
        +string font_family
        +float font_size
        +string alignment
    }

    class SystemLog {
        +int id
        +int task_id
        +string level
        +string message
        +datetime timestamp
    }

    User "1" *-- "0..*" Project : owns
    User "1" *-- "0..*" PasswordResetToken : requests
    User "1" *-- "0..*" ProjectMembership : joins
    Project "1" *-- "0..*" ProjectMembership : has_members
    Project "1" *-- "0..*" ApiKeyConfig : configures
    Project "1" *-- "0..*" CustomGlossary : defines
    Project "1" *-- "0..*" ApiUsage : meters
    Project "1" *-- "1..*" Chapter : contains
    Chapter "1" *-- "1..*" ComicPage : contains
    Chapter "1" *-- "0..*" QueueTask : executes
    ComicPage "1" *-- "0..*" TextRegion : contains
    QueueTask "1" *-- "0..*" SystemLog : generates
```

### 7. Allocation / Deployment View (Architecture Fig 7)
```mermaid
flowchart LR
    subgraph ClientDevice["Client Machine"]
        Browser["Web Browser\n(React 19 SPA + Canvas Editor + SSE Client)"]
    end

    subgraph AppServer["Application Server (Local GPU / CPU Machine)"]
        Uvicorn["Uvicorn + FastAPI Server\n(REST Router, Static SPA & SSE Stream)"]
        Worker["Background ThreadPool & AI Engine\n(YOLOv8, MangaOCR, OpenCV Telea, Pillow)"]
        DB[("SQLite (acl.db) /\nPostgreSQL")]
        Storage[("Local Disk Storage\n(data/raw, clean, rendered, ZIP)")]
    end

    subgraph Cloud["External Services"]
        TransAPI["DeepL & Google Gemini APIs\n(Cloud Translation)"]
        SMTP["SMTP Email Server\n(Transactional Emails)"]
    end

    Browser <-->|"HTTP / HTTPS (REST JSON & SSE)"| Uvicorn
    Uvicorn -->|"In-Process Dispatch"| Worker
    Uvicorn <-->|"SQLAlchemy ORM"| DB
    Worker <-->|"SQLAlchemy ORM"| DB
    Worker <-->|"File I/O"| Storage
    Uvicorn -->|"Static /media & ZIP"| Storage
    Worker <-->|"HTTPS REST API"| TransAPI
    Uvicorn -->|"SMTP STARTTLS"| SMTP
```

### 8. Conceptual Entity Relationship Diagram — ERD 12 Bảng (Architecture Fig 8 & DB Design 2.2)
```mermaid
erDiagram
    USERS ||--o{ PASSWORD_RESET_TOKENS : "requests"
    USERS ||--o{ PROJECTS : "owns"
    USERS ||--o{ PROJECT_MEMBERSHIPS : "joins"

    PROJECTS ||--o{ PROJECT_MEMBERSHIPS : "includes"
    PROJECTS ||--o{ API_KEY_CONFIGS : "uses"
    PROJECTS ||--o{ CUSTOM_GLOSSARIES : "contains"
    PROJECTS ||--o{ API_USAGE : "tracks_quota"
    PROJECTS ||--o{ CHAPTERS : "contains"

    CHAPTERS ||--o{ COMIC_PAGES : "contains"
    CHAPTERS ||--o{ QUEUE_TASKS : "generates"

    COMIC_PAGES ||--o{ TEXT_REGIONS : "contains"
    QUEUE_TASKS ||--o{ SYSTEM_LOGS : "generates"
```

### 9. Physical Table Relationship Diagrams — TRD 12 Bảng (Architecture Fig 9 & DB Design 2.3)

> **Hướng dẫn chèn vào Word (A4 Portrait)**: Sơ đồ TRD 12 bảng đầy đủ bị bè ngang do `projects` có 5 bảng con. Trong tài liệu **Database Design (Mục 2.3)**, hãy chèn **3 sơ đồ con `9.1`, `9.2`, `9.3`** bên dưới (mỗi hình chỉ rộng 2–3 bảng nên chữ to, rõ nét 100% trên khổ A4 dọc; bảng `projects` đóng vai trò bảng neo tham chiếu khóa ngoại). Sơ đồ `9.4` bên dưới là bản tổng 12 bảng chỉ dùng khi dàn trang khổ ngang (Landscape / A3).

#### 9.1. TRD Sub-schema 1 — Identity & Workspace Access (DB Design Fig 2.3.1 — 4 Bảng)
```mermaid
erDiagram
    users ||--o{ password_reset_tokens : "user_id"
    users ||--o{ projects : "owner_id"
    users ||--o{ project_memberships : "user_id"
    projects ||--o{ project_memberships : "project_id"

    users {
        int id PK "AUTOINCREMENT"
        varchar username "VARCHAR(256) NOT NULL"
        varchar email UK "VARCHAR(256) NOT NULL, INDEX"
        text password_hash "TEXT NOT NULL"
        varchar role "VARCHAR(50) DEFAULT USER"
        datetime created_at "DATETIME NOT NULL"
    }
    password_reset_tokens {
        int id PK "AUTOINCREMENT"
        int user_id FK "NOT NULL, INDEX"
        varchar token_hash UK "VARCHAR(64) NOT NULL, INDEX"
        datetime expires_at "DATETIME NOT NULL"
        datetime used_at "DATETIME NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    projects {
        int id PK "AUTOINCREMENT"
        int owner_id FK "NOT NULL, INDEX"
        varchar title "VARCHAR(256) NOT NULL"
        text description "TEXT NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    project_memberships {
        int id PK "AUTOINCREMENT"
        int project_id FK "NOT NULL, UK(project_id,user_id), INDEX"
        int user_id FK "NOT NULL, UK(project_id,user_id), INDEX"
        varchar project_role "VARCHAR(50) NOT NULL"
        datetime joined_at "DATETIME NOT NULL"
    }
```

#### 9.2. TRD Sub-schema 2 — Project AI Configuration & Quota Metering (DB Design Fig 2.3.2 — 4 Bảng)
```mermaid
erDiagram
    projects ||--o{ api_key_configs : "project_id"
    projects ||--o{ custom_glossaries : "project_id"
    projects ||--o{ api_usage : "project_id"

    projects {
        int id PK "Ref: Workspace Root"
        int owner_id FK "FK -> users(id)"
        varchar title "VARCHAR(256) NOT NULL"
    }
    api_key_configs {
        int id PK "AUTOINCREMENT"
        int project_id FK "NOT NULL, INDEX"
        varchar provider "VARCHAR(100) NOT NULL"
        text encrypted_key "TEXT NOT NULL (Fernet)"
        boolean is_active "BOOLEAN DEFAULT TRUE"
    }
    custom_glossaries {
        int id PK "AUTOINCREMENT"
        int project_id FK "NOT NULL, UK(project_id,source_term), INDEX"
        varchar source_term "VARCHAR(256) NOT NULL"
        varchar target_term "VARCHAR(256) NOT NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    api_usage {
        int id PK "AUTOINCREMENT"
        int project_id FK "NOT NULL, INDEX"
        varchar action "VARCHAR(50) NOT NULL"
        datetime created_at "DATETIME NOT NULL"
    }
```

#### 9.3. TRD Sub-schema 3 — Comic Localization Pipeline & Background Queue (DB Design Fig 2.3.3 — 6 Bảng)
```mermaid
erDiagram
    projects ||--o{ chapters : "project_id"
    chapters ||--o{ comic_pages : "chapter_id"
    chapters ||--o{ queue_tasks : "chapter_id"
    comic_pages ||--o{ text_regions : "page_id"
    queue_tasks ||--o{ system_logs : "task_id"

    projects {
        int id PK "Ref: Workspace Root"
        int owner_id FK "FK -> users(id)"
        varchar title "VARCHAR(256) NOT NULL"
    }
    chapters {
        int id PK "AUTOINCREMENT"
        int project_id FK "NOT NULL, INDEX"
        int chapter_number "INT NOT NULL"
        varchar chapter_name "VARCHAR(256) NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    comic_pages {
        int id PK "AUTOINCREMENT"
        int chapter_id FK "NOT NULL, INDEX"
        int page_number "INT NOT NULL"
        varchar original_path "VARCHAR(500) NOT NULL"
        varchar clean_path "VARCHAR(500) NULL"
        varchar rendered_path "VARCHAR(500) NULL"
        varchar status "VARCHAR(50) DEFAULT PENDING"
    }
    queue_tasks {
        int id PK "AUTOINCREMENT"
        int chapter_id FK "NOT NULL, INDEX"
        varchar status "VARCHAR(50) DEFAULT QUEUED"
        int progress_percent "INT DEFAULT 0 (0..100)"
        datetime created_at "DATETIME NOT NULL"
        datetime updated_at "DATETIME NOT NULL"
    }
    text_regions {
        int id PK "AUTOINCREMENT"
        int page_id FK "NOT NULL, INDEX"
        varchar bbox_json "VARCHAR(500) NOT NULL"
        text original_text "TEXT NULL"
        text translated_text "TEXT NULL"
        varchar font_family "VARCHAR(100) NULL"
        float font_size "FLOAT NULL"
        varchar alignment "VARCHAR(50) NULL"
    }
    system_logs {
        int id PK "AUTOINCREMENT"
        int task_id FK "NOT NULL, INDEX"
        varchar level "VARCHAR(50) NOT NULL"
        text message "TEXT NOT NULL"
        datetime timestamp "DATETIME NOT NULL"
    }
```

#### 9.4. Master Physical TRD — Tổng thể 12 Bảng (Chỉ dùng cho trang Landscape / Phụ lục A3)
```mermaid
erDiagram
    users ||--o{ password_reset_tokens : "user_id"
    users ||--o{ projects : "owner_id"
    users ||--o{ project_memberships : "user_id"
    projects ||--o{ project_memberships : "project_id"
    projects ||--o{ api_key_configs : "project_id"
    projects ||--o{ custom_glossaries : "project_id"
    projects ||--o{ api_usage : "project_id"
    projects ||--o{ chapters : "project_id"
    chapters ||--o{ comic_pages : "chapter_id"
    chapters ||--o{ queue_tasks : "chapter_id"
    comic_pages ||--o{ text_regions : "page_id"
    queue_tasks ||--o{ system_logs : "task_id"

    users {
        int id PK
        varchar username "VARCHAR(256) NOT NULL"
        varchar email UK "VARCHAR(256) NOT NULL, INDEX"
        text password_hash "TEXT NOT NULL"
        varchar role "VARCHAR(50) DEFAULT USER"
        datetime created_at "DATETIME NOT NULL"
    }
    password_reset_tokens {
        int id PK
        int user_id FK "NOT NULL, INDEX"
        varchar token_hash UK "VARCHAR(64) NOT NULL, INDEX"
        datetime expires_at "DATETIME NOT NULL"
        datetime used_at "DATETIME NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    projects {
        int id PK
        int owner_id FK "NOT NULL, INDEX"
        varchar title "VARCHAR(256) NOT NULL"
        text description "TEXT NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    project_memberships {
        int id PK
        int project_id FK "NOT NULL, UK, INDEX"
        int user_id FK "NOT NULL, UK, INDEX"
        varchar project_role "VARCHAR(50) NOT NULL"
        datetime joined_at "DATETIME NOT NULL"
    }
    api_key_configs {
        int id PK
        int project_id FK "NOT NULL, INDEX"
        varchar provider "VARCHAR(100) NOT NULL"
        text encrypted_key "TEXT NOT NULL (Fernet)"
        boolean is_active "BOOLEAN DEFAULT TRUE"
    }
    custom_glossaries {
        int id PK
        int project_id FK "NOT NULL, UK, INDEX"
        varchar source_term "VARCHAR(256) NOT NULL"
        varchar target_term "VARCHAR(256) NOT NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    api_usage {
        int id PK
        int project_id FK "NOT NULL, INDEX"
        varchar action "VARCHAR(50) NOT NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    chapters {
        int id PK
        int project_id FK "NOT NULL, INDEX"
        int chapter_number "INT NOT NULL"
        varchar chapter_name "VARCHAR(256) NULL"
        datetime created_at "DATETIME NOT NULL"
    }
    comic_pages {
        int id PK
        int chapter_id FK "NOT NULL, INDEX"
        int page_number "INT NOT NULL"
        varchar original_path "VARCHAR(500) NOT NULL"
        varchar clean_path "VARCHAR(500) NULL"
        varchar rendered_path "VARCHAR(500) NULL"
        varchar status "VARCHAR(50) DEFAULT PENDING"
    }
    queue_tasks {
        int id PK
        int chapter_id FK "NOT NULL, INDEX"
        varchar status "VARCHAR(50) DEFAULT QUEUED"
        int progress_percent "INT DEFAULT 0 (0..100)"
        datetime created_at "DATETIME NOT NULL"
        datetime updated_at "DATETIME NOT NULL"
    }
    text_regions {
        int id PK
        int page_id FK "NOT NULL, INDEX"
        varchar bbox_json "VARCHAR(500) NOT NULL"
        text original_text "TEXT NULL"
        text translated_text "TEXT NULL"
        varchar font_family "VARCHAR(100) NULL"
        float font_size "FLOAT NULL"
        varchar alignment "VARCHAR(50) NULL"
    }
    system_logs {
        int id PK
        int task_id FK "NOT NULL, INDEX"
        varchar level "VARCHAR(50) NOT NULL"
        text message "TEXT NOT NULL"
        datetime timestamp "DATETIME NOT NULL"
    }
```

---

## NHÓM 2: 5 SƠ ĐỒ HÀNH VI, GIẢI THUẬT & GIAO DIỆN (DÙNG CHO SRS, UI DESIGN & GIẢI THUẬT)

### 10. Use Case Diagram — 4 Vai trò RBAC & FR01–FR09 (Dùng cho SRS v1.0)
```mermaid
flowchart LR
    Owner["Actor: Project Owner / PM"]
    Trans["Actor: Translator"]
    Type["Actor: Typesetter"]
    TransAPI["External: DeepL & Google Gemini APIs"]
    Mail["External: SMTP Email Server"]

    subgraph ACL["ACL System Use Cases"]
        UC1(("UC01: Register, Login &\nRecover Password"))
        UC2(("UC02: Manage Projects &\nInvite Team Members (RBAC)"))
        UC3(("UC03: Manage Chapters &\nBatch Upload Pages"))
        UC4(("UC04: Run Async Queue &\nMonitor Live SSE Stream"))
        UC5(("UC05: Review BBoxes, Save\nOCR Draft & Flag Pages"))
        UC6(("UC06: Manage Project\nCustom Glossary"))
        UC7(("UC07: Batch Translate &\nInpaint Comic Pages"))
        UC8(("UC08: Adjust Typesetting\n(Font, Alignment) & Render"))
        UC9(("UC09: Export Finalized\nChapter Manifest ZIP"))
        UC10(("UC10: Configure Custom/Default\nAPI Keys & Monitor Quota"))
    end

    Owner & Trans & Type --> UC1
    Owner --> UC2
    Owner & Trans --> UC3
    Owner & Trans & Type --> UC4
    Owner & Trans --> UC5
    Owner & Trans --> UC6
    Owner & Trans --> UC7
    Owner & Type --> UC8
    Owner & Trans & Type --> UC9
    Owner --> UC10

    UC7 --> TransAPI
    UC1 & UC10 --> Mail
```

### 11. End-to-End Sequence Diagram — 2-Phase Pipeline + SSE + Quota 429 (Dùng cho SRS & Architecture)
```mermaid
sequenceDiagram
    actor User as Scanlation Member
    participant SPA as React 19 SPA
    participant API as FastAPI Server
    participant WK as Queue Worker
    participant AI as YOLOv8 + MangaOCR + DeepL/Gemini + OpenCV Telea
    participant DB as SQLite / PostgreSQL

    User->>SPA: Select Chapter & Upload Pages (JPG/PNG/WEBP)
    SPA->>API: POST /api/upload
    API->>DB: Save ComicPage (PENDING)

    User->>SPA: Click Run Pipeline
    SPA->>API: POST /api/projects/{id}/queue/start
    API->>DB: BEGIN IMMEDIATE -> Check Monthly ApiUsage Quota
    alt Quota Exceeded
        API-->>SPA: HTTP 429 Too Many Requests (Retry-After)
    else Within Quota
        API->>DB: Create QueueTask (QUEUED) & Record ApiUsage
        API->>WK: Submit Background Pipeline Job
        SPA->>API: GET /api/projects/{id}/queue/stream (SSE)
        WK->>AI: Run YOLOv8 Bubble Detection + MangaOCR
        AI-->>DB: Store TextRegions & Set AWAITING_REVIEW
        API-->>SPA: Push SSE Progress + event: done
    end

    User->>SPA: Open Review Studio (Edit BBox/OCR, Save Draft or Approve)
    SPA->>API: POST /api/translate
    API->>DB: Check Quota + Load Custom Glossary & Fernet API Key
    API->>AI: Translate with DeepL or Gemini fallback -> Telea cleanup -> Pillow typesetting
    AI-->>DB: Update ComicPage (COMPLETED) & QueueTask (100%)
    API-->>SPA: Return Localized Page

    User->>SPA: Open Typesetting Studio (Adjust Font Size & Alignment L/C/R)
    SPA->>API: POST /api/pages/{id}/typeset
    API->>AI: Re-render Safe-Zone Typography on Cleaned Page
    API-->>SPA: Updated Rendered Image

    User->>SPA: Click Download ZIP
    SPA->>API: GET /api/projects/{id}/queue/export
    API-->>User: Stream Chapter ZIP + RELEASE_MANIFEST.txt
```

### 12. State Machine Diagram — Vòng đời Trạng thái `ComicPage` (Dùng cho SRS & Architecture)
```mermaid
stateDiagram-v2
    [*] --> PENDING : Batch Upload (JPG/PNG/WEBP)

    PENDING --> PROCESSING : Queue Worker Starts Phase 1
    PROCESSING --> EXTRACTED : YOLOv8 + MangaOCR Succeeded
    PROCESSING --> FAILED : Corrupt Image / Model Error

    EXTRACTED --> REVIEW_DRAFT : Translator Clicks Save OCR Draft
    EXTRACTED --> NEEDS_REVIEW : Translator Flags Page for Check
    REVIEW_DRAFT --> NEEDS_REVIEW : Flagged for Second Review
    NEEDS_REVIEW --> REVIEW_DRAFT : Reviewer Updates OCR Text

    EXTRACTED --> TRANSLATED : POST /api/translate (LLM Done)
    REVIEW_DRAFT --> TRANSLATED : POST /api/translate (LLM Done)
    NEEDS_REVIEW --> TRANSLATED : POST /api/translate (LLM Done)

    TRANSLATED --> COMPLETED : Telea Cleanup + Pillow Typesetting Done
    TRANSLATED --> FAILED : API Quota 429 / Rendering Error

    COMPLETED --> COMPLETED : Re-render in Typesetting Studio (/typeset)
    FAILED --> PROCESSING : User Clicks Re-run Pipeline
    COMPLETED --> [*] : Exported in Chapter Manifest ZIP
```

### 13. Algorithm Flowchart — Safe-Zone & Collision-Aware Typesetting (Dùng cho Mục 6.3 Thiết kế Giải thuật)
```mermaid
flowchart TD
    Start(["Start: Cleaned Page + Approved TextRegions"]) --> InitMask["Initialize Empty Page occupied_mask"]
    InitMask --> NextReg{"More Speech Bubbles?"}

    NextReg -- "Yes" --> Crop["Crop Bubble Region [x1, y1, x2, y2]"]
    Crop --> SafeZone["Compute Interior White Safe-Zone\n(get_bubble_safe_zone)"]
    SafeZone --> CheckOverlap["Subtract Existing occupied_mask\nPrevent Cross-Bubble Collision"]
    CheckOverlap --> InitFont["Set font_size = User Size or Max Auto Size"]

    InitFont --> Wrap["Word-Wrap Vietnamese Text\nto Safe-Zone Width"]
    Wrap --> FitCheck{"Wrapped Height <= Safe-Zone\nOR font_size <= 8pt?"}
    FitCheck -- "No" --> Shrink["Decrease font_size = font_size - 1"]
    Shrink --> Wrap

    FitCheck -- "Yes" --> Render["Render Text with Pillow\nAlignment: Left / Center / Right\n+ White Stroke Halo"]
    Render --> MarkMask["Mark Drawn Region on occupied_mask"]
    MarkMask --> NextReg

    NextReg -- "No" --> Save(["Save Final Rendered Page (data/rendered_pages/)"])
```

### 14. UI Navigation / Screen Flow Diagram — 8 Màn hình React SPA (Dùng cho UI Design v1.0)
```mermaid
flowchart LR
    Auth["1. Auth Screen\n(Login / Register)"] <--> Reset["2. Password Recovery\n(Forgot / Verify / Reset)"]
    Auth -->|"Authenticated"| Projects["3. Project Workspace\n(Create / Edit / Delete Series)"]

    Projects -->|"Select Project"| Chapter["4. Chapter Studio\n(Create Chapter & Batch Upload)"]
    Projects -->|"Manage Team"| Team["7. Team & Roles\n(Invite & RBAC)"]
    Projects -->|"System Config"| Settings["8. Personal Settings\n(API Key, Glossary, Quota)"]

    Chapter -->|"Run Pipeline"| Queue["5. Queue Monitor\n(Live SSE Logs & Export ZIP)"]
    Queue -->|"AWAITING_REVIEW"| Review["6A. Review Studio\n(Canvas BBox, Draft, Flag)"]
    Review -->|"Approve & Translate"| Typeset["6B. Typesetting Studio\n(Font Size, Align L/C/R, Download)"]
    Typeset -->|"All Pages Done"| Queue
```
