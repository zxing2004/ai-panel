"""任务记录模型。"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text

from ..core.database import Base


def _now():
    return datetime.now(timezone.utc)


class Task(Base):
    __tablename__ = "tasks"

    id = Column(String(36), primary_key=True)
    service_id = Column(String(64), index=True, nullable=False)
    action = Column(String(32), nullable=False)      # install / uninstall / start / stop / restart
    method = Column(String(16), nullable=False)      # native / docker
    status = Column(String(16), default="pending", index=True)  # pending/running/success/failed
    message = Column(String(512), default="")
    log_path = Column(String(512), default="")
    progress = Column(Integer, default=0)
    created_at = Column(DateTime, default=_now)
    finished_at = Column(DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "service_id": self.service_id,
            "action": self.action,
            "method": self.method,
            "status": self.status,
            "message": self.message,
            "progress": self.progress,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }
