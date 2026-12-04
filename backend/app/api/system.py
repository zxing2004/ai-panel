"""资源评估与系统状态接口。"""
from fastapi import APIRouter, Depends, HTTPException

from ..core.config import settings
from ..core.database import get_db
from ..models.user import User
from ..services import metrics
from ..services.assessment import Catalog, evaluate
from .auth import current_user

router = APIRouter(prefix="/api", tags=["system"])
_catalog = Catalog(settings.catalog_dir / "services.json")


@router.get("/system/status")
def system_status(_: User = Depends(current_user)):
    """基础状态：CPU / 内存 / 磁盘 / GPU / 机器信息。"""
    snap = metrics.collect()
    return snap.to_dict()


@router.get("/system/assessment")
def resource_assessment(refresh: bool = False, db=Depends(get_db),
                        _: User = Depends(current_user)):
    """资源评估：可安装性、压力等级、推荐组合。"""
    from ..models.installed import InstalledService
    registered = {r.service_id for r in db.query(InstalledService).all()}
    try:
        return evaluate(_catalog, registered)
    except FileNotFoundError:
        raise HTTPException(500, "服务目录文件缺失")


@router.get("/catalog/services")
def list_services(_: User = Depends(current_user)):
    """服务目录（含原生与 Docker 两种安装方式）。"""
    return _catalog.load()


@router.get("/catalog/services/{service_id}")
def get_service(service_id: str, _: User = Depends(current_user)):
    svc = _catalog.get(service_id)
    if not svc:
        raise HTTPException(404, "服务不存在")
    return svc
