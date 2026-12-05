"""已安装服务注册表：记录安装方式、路径与托管单元。"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String

from ..core.database import Base


def _now():
    return datetime.now(timezone.utc)


class InstalledService(Base):
    __tablename__ = "installed_services"

    id = Column(Integer, primary_key=True)
    service_id = Column(String(64), unique=True, nullable=False, index=True)
    method = Column(String(16), nullable=False)       # native / docker
    install_path = Column(String(512), default="")
    unit_name = Column(String(128), default="")       # systemd 单元名，空表示不托管
    container_name = Column(String(128), default="")  # docker 容器名
    port = Column(Integer, default=0)
    enabled = Column(String(8), default="false")      # 开机自启
    installed_at = Column(DateTime, default=_now)

    # —— 版本与更新 ——
    installed_version = Column(String(64), default="")   # 安装时记录的版本标识
    latest_version = Column(String(64), default="")      # 最近一次检查到的可用版本
    update_available = Column(String(8), default="false")
    update_checked_at = Column(DateTime, nullable=True)
    auto_upgrade = Column(String(8), default="false")    # 仅对 supported 且开启的服务自动升级

    def to_dict(self) -> dict:
        return {
            "service_id": self.service_id,
            "method": self.method,
            "install_path": self.install_path,
            "unit_name": self.unit_name,
            "container_name": self.container_name,
            "port": self.port,
            "enabled": self.enabled,
            "installed_at": self.installed_at.isoformat() if self.installed_at else None,
            "installed_version": self.installed_version or "",
            "latest_version": self.latest_version or "",
            "update_available": (self.update_available or "false") == "true",
            "update_checked_at": (self.update_checked_at.isoformat()
                                  if self.update_checked_at else None),
            "auto_upgrade": (self.auto_upgrade or "false") == "true",
        }
