================================================================================
AUTOMATED COMIC LOCALIZATION (ACL)
================================================================================

1. PROJECT OVERVIEW
--------------------------------------------------------------------------------
Automated Comic Localization (ACL) is a Human-in-the-Loop AI web platform for
localizing Japanese comic/manga pages into Vietnamese.

Core 2-Phase Pipeline:
  - Phase 1 (Detection & OCR):
      YOLOv8n Bubble Detection -> MangaOCR (Japanese text extraction)
      -> Interactive Review Studio (Human-in-the-Loop box & OCR editing)
  - Phase 2 (Inpainting, Translation & Typesetting):
      LaMa / OpenCV Telea Inpainting -> DeepL / Gemini Translation + Custom
      Glossary -> Collision-Aware Pillow Typesetting -> Studio Refinement & ZIP

Key Technical Stack:
  - Backend:  FastAPI (Python 3.11), SQLAlchemy ORM (12 tables), SQLite / PostgreSQL
  - Frontend: React 19, TypeScript, Vite, Tailwind CSS
  - AI Core:  Ultralytics YOLOv8n, MangaOCR, LaMa Inpainting, DeepL, Google Gemini
  - Security: PBKDF2 password hashing, session auth, 4-role RBAC (Owner, Project
              Manager, Translator, Typesetter), Fernet-encrypted API keys, SMTP
              password reset, atomic monthly quota guard.

2. SYSTEM REQUIREMENTS
--------------------------------------------------------------------------------
  - OS:         Windows 10 / 11 (64-bit) or Linux
  - Python:     3.11+ (NVIDIA CUDA GPU recommended for faster AI inference;
                CPU mode is supported out of the box)
  - Node.js:    20.x+ and npm
  - AI Weights: Trained YOLOv8n weights placed at:
                  models/yolo/manga_v14/weights/best.pt

3. ENVIRONMENT CONFIGURATION (.env)
--------------------------------------------------------------------------------
Copy `.env.example` to `.env` in the repository root and configure your values:

  DEEPL_API_KEY=your_deepl_api_key_here
  GEMINI_API_KEY=your_gemini_api_key_here
  GEMINI_MODEL=gemini-2.5-flash
  ACL_CONFIG_SECRET=replace_with_a_long_random_secret_string
  ACL_MONTHLY_QUOTA=500
  APP_BASE_URL=http://localhost:5173
  CORS_ORIGINS=
  SMTP_HOST=smtp.gmail.com
  SMTP_PORT=587
  SMTP_FROM_NAME=ACL Studio — Automated Comic Localization
  SMTP_USER=your_project_email@gmail.com
  SMTP_FROM_EMAIL=your_project_email@gmail.com
  SMTP_PASSWORD=your_16_char_gmail_app_password

Note: Users can also configure project-level BYOK keys (DeepL / Gemini) directly
in Project Settings inside the web UI.

4. INSTALLATION & DEPLOYMENT
--------------------------------------------------------------------------------
Step 1 — Backend Setup (PowerShell at repository root):
  py -3.11 -m venv venv
  .\venv\Scripts\Activate.ps1
  python -m pip install --upgrade pip
  pip install -r requirements.txt

Step 2 — Initialize Database (12 SQLAlchemy tables):
  python setup_db.py

Step 3 — Frontend Setup & Production Build:
  cd frontend
  npm install
  npm run build
  cd ..

5. RUNNING THE APPLICATION
--------------------------------------------------------------------------------
Development Mode (Separate Backend + Frontend Vite HMR):
  Terminal 1 (Backend on port 5000):  .\run_backend.bat
  Terminal 2 (Frontend on port 5173): .\run_frontend.bat
  -> Open http://localhost:5173

Production Mode (Single-Port FastAPI serving API + built React SPA):
  .\venv\Scripts\Activate.ps1
  python -m uvicorn fastapi_app:app --host 0.0.0.0 --port 5000
  -> Open http://127.0.0.1:5000

6. RUNNING AUTOMATED TESTS
--------------------------------------------------------------------------------
Run the full backend & API pytest suite (90 tests):
  .\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider

Verify Frontend TypeScript & production bundle:
  npm --prefix frontend run build
================================================================================
