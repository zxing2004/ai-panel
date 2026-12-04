"""服务发现与纳管接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.config import settings
from ..models.installed import InstalledService
from ..models.user import User
from ..services import discovery
from ..services.assessment import Catalog
from .auth import require_admin

router = APIRouter(prefix="/api/discovery", tags=["discovery"])
_catalog = Catalog(settings.catalog_dir / "services.json")


class AdoptIn(BaseModel):
    service_id: str
    mode: str = Field(default="external", pattern="^(external|systemd)$")


@router.post("/scan")
def scan(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """扫描环境中已存在的服务，返回候选与建议动作。"""
    registered = {r.service_id for r in db.query(InstalledService).all()}
    items = discovery.scan(_catalog.services(), registered)
    return {
        "total": len(items),
        "adoptable": sum(1 for i in items if i["adoptable"]),
        "items": items,
    }


@router.post("/adopt")
def adopt(body: AdoptIn, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """把候选服务登记进面板。"""
    svc = _catalog.get(body.service_id)
    if not svc:
        raise HTTPException(404, "服务不在目录中")

    registered = {r.service_id for r in db.query(InstalledService).all()}
    items = discovery.scan(_catalog.services(), registered)
    item = next((i for i in items if i["service_id"] == body.service_id), None)
    if not item:
        raise HTTPException(404, "未在环境中发现该服务，请先重新扫描")

    try:
        return discovery.adopt(db, svc, item, mode=body.mode)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
