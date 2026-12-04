"""自检与修复接口。"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.database import SessionLocal, get_db
from ..models.health import RepairLog, ServiceHealth
from ..models.installed import InstalledService
from ..models.user import User
from ..services import health, repair as repair_svc
from ..services.assessment import Catalog
from .auth import current_user, require_admin

router = APIRouter(prefix="/api/health", tags=["health"])
_catalog = Catalog(settings.catalog_dir / "services.json")


class RepairIn(BaseModel):
    action: str


def run_checks(db: Session, auto_repair: bool = False) -> dict:
    """对全部已纳管服务执行自检，结果落库。auto_repair 时自动执行 L1 动作。"""
    installed = {r.service_id: r for r in db.query(InstalledService).all()}
    results = []
    repairs = []
    repaired: set[str] = set()

    for sid, rec in installed.items():
        svc = _catalog.get(sid)
        if not svc:
            continue
        r = health.check(svc, rec)
        results.append(r)

        db.merge(ServiceHealth(
            service_id=sid, state=r.state, score=r.score,
            checks_json=json.dumps(r.checks, ensure_ascii=False),
            issues_json=json.dumps(r.issues, ensure_ascii=False),
            repair_actions_json=json.dumps(r.repair_actions, ensure_ascii=False),
            checked_at=datetime.now(timezone.utc),
        ))

        if auto_repair:
            for act in r.repair_actions:
                if act["level"] != "L1":
                    continue
                out = repair_svc.repair(db, svc, rec, act["action"])
                repairs.append({"service_id": sid, **out})
                if out.get("ok"):
                    repaired.add(sid)
    db.commit()

    # 修复成功后必须重新检查，否则返回值仍是修复前的旧状态
    if repaired:
        refreshed = []
        for r in results:
            if r.service_id in repaired:
                rec = installed.get(r.service_id)
                svc = _catalog.get(r.service_id)
                if rec and svc:
                    nr = health.check(svc, rec)
                    db.merge(ServiceHealth(
                        service_id=nr.service_id, state=nr.state, score=nr.score,
                        checks_json=json.dumps(nr.checks, ensure_ascii=False),
                        issues_json=json.dumps(nr.issues, ensure_ascii=False),
                        repair_actions_json=json.dumps(nr.repair_actions, ensure_ascii=False),
                        checked_at=datetime.now(timezone.utc),
                    ))
                    refreshed.append(nr)
                    continue
            refreshed.append(r)
        results = refreshed
        db.commit()

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "results": [r.to_dict() for r in results],
        "summary": health.summary(results),
        "auto_repair": auto_repair,
        "repairs": repairs,
    }


@router.get("/check")
def check_all(auto_repair: bool = Query(False),
              db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """立即巡检全部已纳管服务。auto_repair=true 时自动执行 L1 修复。"""
    return run_checks(db, auto_repair=auto_repair)


@router.get("/report")
def report(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """读取最近一次巡检结果（不触发新的检查）。"""
    rows = db.query(ServiceHealth).all()
    items = []
    for r in rows:
        svc = _catalog.get(r.service_id) or {}
        items.append({
            "service_id": r.service_id,
            "name": svc.get("name", r.service_id),
            "state": r.state,
            "state_label": health.STATE_LABEL.get(r.state, r.state),
            "score": r.score,
            "checks": json.loads(r.checks_json or "[]"),
            "issues": json.loads(r.issues_json or "[]"),
            "repair_actions": json.loads(r.repair_actions_json or "[]"),
            "checked_at": r.checked_at.isoformat() if r.checked_at else None,
        })
    return {"items": items, "total": len(items)}


@router.post("/{service_id}/repair")
def repair_one(service_id: str, body: RepairIn, db: Session = Depends(get_db),
               _: User = Depends(require_admin)):
    svc = _catalog.get(service_id)
    if not svc:
        raise HTTPException(404, "服务不在目录中")
    rec = db.query(InstalledService).filter_by(service_id=service_id).first()
    if not rec:
        raise HTTPException(404, "该服务未纳管")

    try:
        out = repair_svc.repair(db, svc, rec, body.action, log=lambda m: None)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    return out


@router.get("/repair-log")
def repair_log(limit: int = Query(30, ge=1, le=200), db: Session = Depends(get_db),
               _: User = Depends(require_admin)):
    rows = (db.query(RepairLog).order_by(RepairLog.created_at.desc()).limit(limit).all())
    return {"items": [{
        "service_id": r.service_id, "action": r.action, "result": r.result,
        "detail": r.detail,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in rows]}
