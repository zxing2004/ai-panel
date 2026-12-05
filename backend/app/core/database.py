"""数据库引擎与会话。"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from .config import settings

settings.runtime_dir.mkdir(parents=True, exist_ok=True)
Path = settings.database_url
if Path.startswith("sqlite:///"):
    import os
    db_path = Path.replace("sqlite:///", "")
    os.makedirs(os.path.dirname(db_path), exist_ok=True) if os.path.dirname(db_path) else None

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def light_migrate(bind) -> None:
    """极简迁移：为已有 SQLite 库补充新增列，避免引入 Alembic 的复杂度。"""
    from sqlalchemy import inspect, text

    insp = inspect(bind)
    if "users" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("users")}
    if "role" not in cols:
        with bind.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'admin'"))

    # 已安装服务：版本与更新相关列
    if "installed_services" in insp.get_table_names():
        have = {c["name"] for c in insp.get_columns("installed_services")}
        additions = {
            "installed_version": "VARCHAR(64) DEFAULT ''",
            "latest_version": "VARCHAR(64) DEFAULT ''",
            "update_available": "VARCHAR(8) DEFAULT 'false'",
            "update_checked_at": "DATETIME",
            "auto_upgrade": "VARCHAR(8) DEFAULT 'false'",
        }
        with bind.begin() as conn:
            for col, ddl in additions.items():
                if col not in have:
                    conn.execute(text(f"ALTER TABLE installed_services ADD COLUMN {col} {ddl}"))
