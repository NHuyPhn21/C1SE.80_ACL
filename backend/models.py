from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

# Lấy Base trực tiếp từ database.py để đồng bộ luồng khởi tạo
from backend.database import Base

# ==========================================
# NHÓM BẢNG USERS & PROJECTS
# ==========================================

class User(Base):
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(256), nullable=False, unique=True)
    email = Column(String(256), nullable=False, unique=True, index=True)
    password_hash = Column(Text, nullable=False)
    role = Column(String(50), nullable=False, default='USER')
    created_at = Column(DateTime, default=func.now(), nullable=False)

    # Quan hệ (Relationships) - Thêm cascade để dọn dẹp dữ liệu khi User bị xóa
    projects_owned = relationship("Project", back_populates="owner", cascade="all, delete-orphan")
    memberships = relationship("ProjectMembership", back_populates="user", cascade="all, delete-orphan")
    password_reset_tokens = relationship(
        "PasswordResetToken", back_populates="user", cascade="all, delete-orphan"
    )


class PasswordResetToken(Base):
    __tablename__ = 'password_reset_tokens'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    user = relationship("User", back_populates="password_reset_tokens")


class Project(Base):
    __tablename__ = 'projects'

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    title = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    owner = relationship("User", back_populates="projects_owned")
    memberships = relationship("ProjectMembership", back_populates="project", cascade="all, delete-orphan")
    api_keys = relationship("ApiKeyConfig", back_populates="project", cascade="all, delete-orphan")
    glossaries = relationship("CustomGlossary", back_populates="project", cascade="all, delete-orphan")
    chapters = relationship("Chapter", back_populates="project", cascade="all, delete-orphan")
    api_usages = relationship("ApiUsage", back_populates="project", cascade="all, delete-orphan")


class ProjectMembership(Base):
    __tablename__ = 'project_memberships'
    __table_args__ = (
        UniqueConstraint('project_id', 'user_id', name='uq_project_membership_project_user'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    project_role = Column(String(50), nullable=False)
    joined_at = Column(DateTime, default=func.now(), nullable=False)

    project = relationship("Project", back_populates="memberships")
    user = relationship("User", back_populates="memberships")


class ApiKeyConfig(Base):
    __tablename__ = 'api_key_configs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, index=True)
    provider = Column(String(100), nullable=False)
    encrypted_key = Column(Text, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)

    project = relationship("Project", back_populates="api_keys")


class CustomGlossary(Base):
    __tablename__ = 'custom_glossaries'
    __table_args__ = (
        UniqueConstraint('project_id', 'source_term', name='uq_glossary_project_source'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, index=True)
    source_term = Column(String(256), nullable=False)
    target_term = Column(String(256), nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    project = relationship("Project", back_populates="glossaries")


# ==========================================
# NHÓM BẢNG COMIC PAGES & TASKS
# ==========================================

class Chapter(Base):
    __tablename__ = 'chapters'
    __table_args__ = (
        UniqueConstraint('project_id', 'chapter_number', name='uq_chapters_project_number'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, index=True)
    chapter_number = Column(Integer, nullable=False)
    chapter_name = Column(String(256), nullable=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    project = relationship("Project", back_populates="chapters")
    pages = relationship("ComicPage", back_populates="chapter", cascade="all, delete-orphan")
    queue_tasks = relationship("QueueTask", back_populates="chapter", cascade="all, delete-orphan")


class ComicPage(Base):
    __tablename__ = 'comic_pages'
    __table_args__ = (
        UniqueConstraint('chapter_id', 'page_number', name='uq_comic_pages_chapter_page'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    chapter_id = Column(Integer, ForeignKey('chapters.id', ondelete='CASCADE'), nullable=False, index=True)
    page_number = Column(Integer, nullable=False)
    original_path = Column(String(500), nullable=False)
    clean_path = Column(String(500), nullable=True)
    rendered_path = Column(String(500), nullable=True)
    status = Column(String(50), nullable=False, default='PENDING')

    chapter = relationship("Chapter", back_populates="pages")
    text_regions = relationship("TextRegion", back_populates="page", cascade="all, delete-orphan")


class QueueTask(Base):
    __tablename__ = 'queue_tasks'
    __table_args__ = (
        CheckConstraint(
            'progress_percent >= 0 AND progress_percent <= 100',
            name='ck_queue_tasks_progress_range',
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    chapter_id = Column(Integer, ForeignKey('chapters.id', ondelete='CASCADE'), nullable=False, index=True)
    status = Column(String(50), nullable=False, default='QUEUED')
    progress_percent = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now(), nullable=False)

    chapter = relationship("Chapter", back_populates="queue_tasks")
    logs = relationship("SystemLog", back_populates="task", cascade="all, delete-orphan")


class TextRegion(Base):
    __tablename__ = 'text_regions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    page_id = Column(Integer, ForeignKey('comic_pages.id', ondelete='CASCADE'), nullable=False, index=True)
    bbox_json = Column(String(500), nullable=False)
    original_text = Column(Text, nullable=True)
    translated_text = Column(Text, nullable=True)
    font_family = Column(String(100), nullable=True)
    font_size = Column(Float, nullable=True)
    alignment = Column(String(50), nullable=True)

    page = relationship("ComicPage", back_populates="text_regions")


class SystemLog(Base):
    __tablename__ = 'system_logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey('queue_tasks.id', ondelete='CASCADE'), nullable=False, index=True)
    level = Column(String(50), nullable=False)
    message = Column(Text, nullable=False)
    timestamp = Column(DateTime, default=func.now(), nullable=False)

    task = relationship("QueueTask", back_populates="logs")


class ApiUsage(Base):
    __tablename__ = "api_usage"
    __table_args__ = (
        Index("ix_api_usage_project_created", "project_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action = Column(String(50), nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    project = relationship("Project", back_populates="api_usages")