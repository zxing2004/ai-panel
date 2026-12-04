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
        }
