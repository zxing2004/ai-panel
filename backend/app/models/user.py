"""用户模型。

role:
  admin  —— 完整权限：安装/卸载/启停、自检修复、调优、Docker、任务中心
  viewer —— 只读：可浏览服务、查看机器性能、跳转使用已装服务，不可安装或改动配置
"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String

from ..core.database import Base

ROLE_ADMIN = "admin"
ROLE_VIEWER = "viewer"


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(16), default=ROLE_ADMIN, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    def to_dict(self) -> dict:
        return {"username": self.username, "role": self.role}
