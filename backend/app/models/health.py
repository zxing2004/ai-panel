"""服务健康快照模型：保存最近一次自检结果。"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text

from ..core.database import Base


def _now():
    return datetime.now(timezone.utc)


class ServiceHealth(Base):
    __tablename__ = "service_health"

    service_id = Column(String(64), primary_key=True)
    state = Column(String(16), nullable=False)      # healthy/degraded/stopped/broken/external/unknown
    score = Column(Integer, default=0)
    checks_json = Column(Text, default="[]")
    issues_json = Column(Text, default="[]")
    repair_actions_json = Column(Text, default="[]")
    checked_at = Column(DateTime, default=_now)


class RepairLog(Base):
    __tablename__ = "repair_log"

    id = Column(Integer, primary_key=True)
    service_id = Column(String(64), index=True)
    action = Column(String(64))
    result = Column(String(16))                     # success / failed
    detail = Column(Text, default="")
    created_at = Column(DateTime, default=_now)
