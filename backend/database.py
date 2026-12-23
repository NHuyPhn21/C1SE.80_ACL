import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

_raw_db_url = os.getenv("DATABASE_URL", "sqlite:///./acl.db").strip()
if _raw_db_url.startswith("postgres://"):
    SQLALCHEMY_DATABASE_URL = _raw_db_url.replace("postgres://", "postgresql://", 1)
else:
    SQLALCHEMY_DATABASE_URL = _raw_db_url or "sqlite:///./acl.db"

_is_sqlite = SQLALCHEMY_DATABASE_URL.startswith("sqlite")
_engine_kwargs = (
    {"connect_args": {"check_same_thread": False}}
    if _is_sqlite
    else {"pool_pre_ping": True}
)

engine = create_engine(SQLALCHEMY_DATABASE_URL, **_engine_kwargs)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def init_db():
    import backend.models 
    
    Base.metadata.create_all(bind=engine)
    print("Database acl.db and tables initialized successfully.")

if __name__ == "__main__":
    init_db()