"""ACL FastAPI application entry point."""

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from sqlalchemy import or_

from backend.api import _check_project_role, router
from backend.database import SessionLocal, init_db
from backend.image_utils import BASE_DIR
from backend.models import ComicPage
from backend.sessions import authenticate_request

_default_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5000",
    "http://127.0.0.1:5000",
]
_extra_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
FRONTEND_DIST_DIR = BASE_DIR / "frontend" / "dist"
init_db()

app = FastAPI(title="Automated Comic Localization API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[*_default_origins, *_extra_origins],
    allow_origin_regex=r"https://.*\.(ngrok-free\.app|ngrok-free\.dev|trycloudflare\.com|id\.vn)",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)


@app.get("/media/{media_path:path}")
def project_media(media_path: str, request: Request):
    user_id = authenticate_request(request)
    path = (DATA_DIR / media_path).resolve()
    if DATA_DIR.resolve() not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    stored_path = f"data/{media_path}"
    db = SessionLocal()
    try:
        page = db.query(ComicPage).filter(or_(
            ComicPage.original_path == stored_path,
            ComicPage.clean_path == stored_path,
            ComicPage.rendered_path == stored_path,
        )).first()
        if page is None or page.chapter is None:
            raise HTTPException(status_code=404, detail="File not found")
        _check_project_role(page.chapter.project_id, user_id, ("Owner", "Project Manager", "Translator", "Typesetter"))
    finally:
        db.close()
    return FileResponse(path)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


if (FRONTEND_DIST_DIR / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=FRONTEND_DIST_DIR / "assets"),
        name="frontend-assets",
    )


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa_fallback(full_path: str):
    """Serve built React SPA in single-server production mode if `frontend/dist` exists."""
    if full_path.startswith(("api/", "media/")) or full_path in {"api", "media"}:
        raise HTTPException(status_code=404, detail="Not Found")

    index_file = FRONTEND_DIST_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Not Found")

    if full_path:
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        if FRONTEND_DIST_DIR.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)

    return FileResponse(index_file)
