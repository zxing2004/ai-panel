"""服务更新：检查、手动升级与自动升级。"""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.database import SessionLocal, get_db
from ..models.installed import InstalledService
from ..models.task import Task
from ..models.user import User
from ..services import installer, updater
from ..services.assessment import Catalog
from ..services.runner import runner
from .auth import require_admin

router = APIRouter(prefix="/api/updates", tags=["updates"])
_catalog = Catalog(settings.catalog_dir / "services.json")


class AutoIn(BaseModel):
    enabled: bool = True


def _svc(service_id: str) -> dict:
    svc = _catalog.get(service_id)
    if not svc:
        raise HTTPException(404, f"服务 {service_id} 不在目录中")
    return svc


@router.get("")
def list_updates(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """返回已安装服务与缓存的更新状态（不触发网络探测）。"""
    recs = db.query(InstalledService).all()
    items = []
    for r in recs:
        svc = _catalog.get(r.service_id)
        if not svc:
            continue
        kind = updater.kind_of(svc, r.method)
        items.append({
            "service_id": r.service_id,
            "name": svc.get("name", r.service_id),
            "kind": kind,
            "supported": kind in ("git", "pip"),
            "installed_version": r.installed_version or "",
            "latest_version": r.latest_version or "",
            "update_available": (r.update_available or "false") == "true",
            "checked_at": r.update_checked_at.isoformat() if r.update_checked_at else None,
            "auto_upgrade": (r.auto_upgrade or "false") == "true",
            "running": bool(r.unit_name or r.container_name),
        })
    return {"items": items, "auto_upgrade_enabled": settings.auto_upgrade}


@router.post("/scan")
def scan(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """并发检查全部已安装服务，结果落库后返回。"""
    recs = db.query(InstalledService).all()
    targets = [(r.service_id, _catalog.get(r.service_id)) for r in recs]
    targets = [(sid, svc) for sid, svc in targets if svc]

    if not targets:
        return {"items": [], "scanned": 0}

    def run_one(item):
        sid, svc = item
        sdb = SessionLocal()
        try:
            rec = sdb.query(InstalledService).filter_by(service_id=sid).first()
            if not rec:
                return None
            res = updater.check(rec, svc)
            updater.persist(sdb, rec, res)
            return {
                "service_id": sid,
                "name": svc.get("name", sid),
                "kind": res.get("kind"),
                "supported": res.get("supported", True),
                "installed_version": res.get("current", ""),
                "latest_version": res.get("latest", ""),
                "update_available": bool(res.get("available")),
                "detail": res.get("detail", ""),
                "error": res.get("error", ""),
            }
        finally:
            sdb.close()

    with ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
        results = [r for r in pool.map(run_one, targets) if r]

    return {"items": results, "scanned": len(results)}


@router.post("/{service_id}/upgrade")
def upgrade(service_id: str, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """创建升级任务。与安装/卸载互斥，避免并发改动同一份文件。"""
    svc = _svc(service_id)
    rec = db.query(InstalledService).filter_by(service_id=service_id).first()
    if not rec:
        raise HTTPException(404, "该服务未安装")

    busy = db.query(Task).filter(
        Task.service_id == service_id,
        Task.action.in_(("install", "uninstall", "upgrade")),
        Task.status.in_(("pending", "running"))).first()
    if busy:
        raise HTTPException(409, f"该服务有进行中的任务（{busy.id[:8]}），请等待其完成")

    task_id = _enqueue_upgrade(db, rec, svc)
    return {"task_id": task_id, "status": "pending"}


def _enqueue_upgrade(db: Session, rec, svc: dict) -> str:
    """创建升级任务并提交执行，返回任务 ID。调用方需保证没有并发任务。"""
    task = Task(id=str(uuid.uuid4()), service_id=rec.service_id, action="upgrade",
                method=rec.method, status="pending")
    task.log_path = str(runner.log_path(task.id))
    db.add(task)
    db.commit()

    service_id = rec.service_id

    def work(log):
        sdb = SessionLocal()
        try:
            r = sdb.query(InstalledService).filter_by(service_id=service_id).first()
            if not r:
                raise RuntimeError("服务记录已被移除")
            ctx = installer.Ctx(service=svc, method=r.method, log=log)
            updater.upgrade(ctx, r)

            # 升级后重新判定版本，写回最新状态
            try:
                res = updater.check(r, svc)
                updater.persist(sdb, r, res)
            except Exception as e:
                log(f"升级后版本回写失败：{type(e).__name__}")
            return {"message": "升级完成"}
        finally:
            sdb.close()

    runner.submit(task.id, work)
    return task.id


@router.patch("/{service_id}/auto")
def set_auto(service_id: str, body: AutoIn, db: Session = Depends(get_db),
             _: User = Depends(require_admin)):
    """开启/关闭单个服务的自动升级。"""
    svc = _svc(service_id)
    rec = db.query(InstalledService).filter_by(service_id=service_id).first()
    if not rec:
        raise HTTPException(404, "该服务未安装")

    kind = updater.kind_of(svc, rec.method)
    if kind not in ("git", "pip"):
        raise HTTPException(400, f"{kind} 类型服务不支持自动升级")

    rec.auto_upgrade = "true" if body.enabled else "false"
    db.commit()
    return {"service_id": service_id, "auto_upgrade": body.enabled}


def run_periodic(auto: bool = False) -> dict:
    """定时任务入口：检查全部服务，auto=True 时对开启自动升级的服务发起升级。"""
    db = SessionLocal()
    try:
        recs = db.query(InstalledService).all()
        checked, queued = 0, []

        for rec in recs:
            svc = _catalog.get(rec.service_id)
            if not svc:
                continue
            kind = updater.kind_of(svc, rec.method)
            if kind not in ("git", "pip"):
                continue
            try:
                res = updater.check(rec, svc)
                updater.persist(db, rec, res)
                checked += 1
            except Exception:
                continue

            if not (auto and (rec.auto_upgrade or "false") == "true" and res.get("available")):
                continue

            busy = db.query(Task).filter(
                Task.service_id == rec.service_id,
                Task.action.in_(("install", "uninstall", "upgrade")),
                Task.status.in_(("pending", "running"))).first()
            if busy:
                continue
            try:
                queued.append(_enqueue_upgrade(db, rec, svc))
            except Exception:
                continue

        return {"checked": checked, "queued": queued}
    finally:
        db.close()
