"""服务接口：服务商店（全量目录）与我的服务（已安装）。

模块划分
--------
- /api/store      服务商店：全部可装服务，不受本机性能限制，仅标注资源需求
- /api/services   我的服务：已安装/已纳管的实例，可跳转使用与运维
- 写操作（安装/卸载/启停）仅管理员可用；只读账号只能浏览与跳转。
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.database import SessionLocal, get_db
from ..models.installed import InstalledService
from ..models.task import Task
from ..models.user import User
from ..services import installer, systemd, updater
from ..services.installer import LIBRARY_ONLY
from ..services.assessment import Catalog, evaluate
from ..services.runner import runner
from .auth import current_user, require_admin

router = APIRouter(prefix="/api", tags=["services"])
_catalog = Catalog(settings.catalog_dir / "services.json")

VALID_ACTIONS = {"start", "stop", "restart"}


class InstallIn(BaseModel):
    method: str = Field(default="native", pattern="^(native|docker)$")
    confirm_script: bool = False


class ActionIn(BaseModel):
    action: str


def _service_or_404(service_id: str) -> dict:
    svc = _catalog.get(service_id)
    if not svc:
        raise HTTPException(404, f"服务 {service_id} 不在目录中")
    return svc


def _installed_map(db: Session) -> dict[str, InstalledService]:
    return {r.service_id: r for r in db.query(InstalledService).all()}


def _link(request: Request, port: int, path: str = "/") -> str:
    if not port:
        return ""
    host = request.url.hostname or "127.0.0.1"
    return f"http://{host}:{port}{path or '/'}"


# ————————————————— 服务商店 —————————————————

@router.get("/store")
def store(request: Request, category: str = Query(""), db: Session = Depends(get_db),
          _: User = Depends(current_user)):
    """全部可装服务 + 运行可行性。

    可行性数据直接调用概览页使用的同一个 evaluate()，不做二次计算，
    保证商店与概览的口径、数值完全同源。
    """
    installed = _installed_map(db)
    registered = set(installed.keys())

    try:
        assess = evaluate(_catalog, registered)
        by_id = {a["service_id"]: a for a in assess["assessments"]}
        runnability = {
            "source": "/api/system/assessment",
            "generated_at": assess["generated_at"],
            "summary": assess["summary"],
            "baseline": assess["baseline"],
            "vram": assess["resources"]["vram"],
            "ram": assess["resources"]["ram"],
            "disk": assess["resources"]["disk"],
        }
    except Exception as e:      # 评估失败不应让商店整体不可用
        by_id = {}
        runnability = {"source": "", "error": f"{type(e).__name__}: {e}"}

    items = []
    for s in _catalog.services():
        if category and s.get("category") != category:
            continue
        rec = installed.get(s["id"])
        items.append({
            "id": s["id"],
            "name": s["name"],
            "category": s.get("category", ""),
            "class": s["class"],
            "description": s.get("description", ""),
            "port": s.get("port", 0),
            "resources": s.get("resources", {}),
            "install": s.get("install", {}),
            "perf": s.get("perf"),
            "notes": s.get("notes", ""),
            "installed": rec is not None,
            "link": _link(request, s.get("port", 0), s.get("web_path", "/")) if rec else "",
            "method": rec.method if rec else "",
            "runnability": _runnability_of(by_id.get(s["id"])),
        })

    cats = sorted({s.get("category", "") for s in _catalog.services()})
    return {"total": len(items), "categories": cats,
            "runnability": runnability, "items": items}


def _runnability_of(a: dict | None) -> dict:
    """把评估结果裁剪成商店需要的字段，字段名与概览保持一致。"""
    if not a:
        return {}
    return {
        "verdict": a.get("verdict", ""),
        "verdict_label": a.get("verdict_label", ""),
        "intrinsic_level": a.get("intrinsic_level", ""),
        "contextual_level": a.get("contextual_level", ""),
        "contextual_label": a.get("contextual_label", ""),
        "binding_resource": a.get("binding_resource", ""),
        "requires_release": a.get("requires_release", False),
        "release_gb": a.get("release_gb", 0),
        "pressure": a.get("pressure", ""),
        "blockers": a.get("blockers", []),
        "warnings": a.get("warnings", []),
    }


# ————————————————— 我的服务（已安装） —————————————————

@router.get("/services")
def my_services(request: Request, db: Session = Depends(get_db),
                _: User = Depends(current_user)):
    """已安装/已纳管的服务实例。"""
    from ..services import dockerctl
    from ..services.metrics import port_listening

    installed = _installed_map(db)
    items = []
    for sid, rec in installed.items():
        s = _catalog.get(sid) or {"id": sid, "name": sid, "description": ""}
        port = rec.port or s.get("port", 0)

        running = False
        if rec.unit_name:
            running = systemd.is_active(rec.unit_name)
        elif rec.method == "docker" and rec.container_name:
            running = dockerctl.container_state(rec.container_name) == "running"
        if not running and port:
            running = port_listening(port)

        items.append({
            "id": sid,
            "name": s.get("name", sid),
            "category": s.get("category", ""),
            "description": s.get("description", ""),
            "method": rec.method,
            "unit_name": rec.unit_name,
            "container_name": rec.container_name,
            "install_path": rec.install_path,
            "port": port,
            "link": _link(request, port, s.get("web_path", "/")),
            "running": running,
            "library_only": sid in LIBRARY_ONLY,
            "state": "running" if running else ("library" if sid in LIBRARY_ONLY else "stopped"),
            "installed_at": rec.installed_at.isoformat() if rec.installed_at else None,
        })
    items.sort(key=lambda x: (not x["running"], x["name"]))
    return {"total": len(items),
            "running": sum(1 for i in items if i["running"]),
            "items": items}


# ————————————————— 安装 / 卸载 / 启停（仅管理员） —————————————————

@router.post("/services/{service_id}/install")
def install_service(service_id: str, body: InstallIn, db: Session = Depends(get_db),
                    _: User = Depends(require_admin)):
    svc = _service_or_404(service_id)

    if db.query(InstalledService).filter_by(service_id=service_id).first():
        raise HTTPException(409, "该服务已安装，如需重装请先卸载")

    # 同一服务的安装任务不允许并发：并发会争用同一目录与虚拟环境
    busy = db.query(Task).filter(
        Task.service_id == service_id, Task.action == "install",
        Task.status.in_(("pending", "running"))).first()
    if busy:
        raise HTTPException(409, f"该服务正在安装中（任务 {busy.id[:8]}），请等待其完成")

    if body.method == "docker" and not installer.docker_available():
        raise HTTPException(400, "未检测到 docker，请先在「Docker 环境」完成安装")

    kind = svc.get("install", {}).get("native", {}).get("type")
    if body.method == "native" and kind == "script" and not body.confirm_script:
        raise HTTPException(400, "该安装方式会执行远程脚本，需勾选确认后重试")

    task = Task(id=str(uuid.uuid4()), service_id=service_id, action="install",
                method=body.method, status="pending")
    task.log_path = str(runner.log_path(task.id))
    db.add(task)
    db.commit()

    method, confirm = body.method, body.confirm_script

    def work(log):
        db2 = SessionLocal()
        try:
            ctx = installer.Ctx(service=svc, method=method, log=log)
            meta = installer.install(ctx, confirm_script=confirm)
            db2.merge(InstalledService(
                service_id=service_id,
                method=meta["method"],
                install_path=meta.get("install_path", ""),
                unit_name=meta.get("unit_name", ""),
                container_name=meta.get("container_name", ""),
                port=int(svc.get("port") or 0),
                enabled="true" if meta.get("unit_name") else "false",
            ))
            rec = db2.query(InstalledService).filter_by(service_id=service_id).first()
            if rec:
                rec.installed_version = updater.seed_version(rec, svc)
                db2.commit()
            if meta.get("library_only"):
                msg = "依赖已装入虚拟环境（库/工具类，无独立服务进程）"
            elif meta.get("unit_name"):
                msg = f"已安装并由 {meta['unit_name']} 托管"
            else:
                msg = "安装完成"
            return {"message": msg}
        finally:
            db2.close()

    runner.submit(task.id, work)
    return {"task_id": task.id, "status": "pending"}


@router.post("/services/{service_id}/uninstall")
def uninstall_service(service_id: str, db: Session = Depends(get_db),
                      _: User = Depends(require_admin)):
    svc = _service_or_404(service_id)
    rec = db.query(InstalledService).filter_by(service_id=service_id).first()
    if not rec:
        raise HTTPException(404, "该服务未安装")

    busy = db.query(Task).filter(
        Task.service_id == service_id, Task.action.in_(("install", "uninstall")),
        Task.status.in_(("pending", "running"))).first()
    if busy:
        raise HTTPException(409, f"该服务有进行中的任务（{busy.id[:8]}），请等待其完成")
    meta = rec.to_dict()

    task = Task(id=str(uuid.uuid4()), service_id=service_id, action="uninstall",
                method=meta["method"], status="pending")
    task.log_path = str(runner.log_path(task.id))
    db.add(task)
    db.commit()

    def work(log):
        db2 = SessionLocal()
        try:
            ctx = installer.Ctx(service=svc, method=meta["method"], log=log)
            result = installer.uninstall(ctx, meta)
            db2.query(InstalledService).filter_by(service_id=service_id).delete()
            db2.commit()
            return {"message": f"已移除 {len(result.get('removed', []))} 项"}
        finally:
            db2.close()

    runner.submit(task.id, work)
    return {"task_id": task.id, "status": "pending"}


@router.post("/services/{service_id}/action")
def service_action(service_id: str, body: ActionIn, db: Session = Depends(get_db),
                   _: User = Depends(require_admin)):
    if body.action not in VALID_ACTIONS:
        raise HTTPException(400, f"不支持的操作，可选：{sorted(VALID_ACTIONS)}")
    rec = db.query(InstalledService).filter_by(service_id=service_id).first()
    if not rec:
        raise HTTPException(404, "该服务未安装")

    if rec.method == "docker":
        if not installer.docker_available():
            raise HTTPException(400, "docker 不可用")
        from ..services import shell
        name = rec.container_name or f"aipanel-{service_id}"
        try:
            shell.run(["docker", body.action, name], check=True)
        except Exception as e:
            raise HTTPException(500, f"操作失败：{e}")
        return {"ok": True, "action": body.action}

    if not rec.unit_name:
        raise HTTPException(400, "该服务未由 systemd 托管，无法启停")
    fn = {"start": systemd.start, "stop": systemd.stop, "restart": systemd.restart}[body.action]
    try:
        fn(rec.unit_name, lambda m: None)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except Exception as e:
        raise HTTPException(500, f"操作失败：{e}")
    return {"ok": True, "action": body.action, "unit": rec.unit_name}


# ————————————————— 任务（仅管理员） —————————————————

@router.get("/tasks")
def list_tasks(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db),
               _: User = Depends(require_admin)):
    rows = db.query(Task).order_by(Task.created_at.desc()).limit(limit).all()
    return {"items": [t.to_dict() for t in rows]}


@router.get("/tasks/{task_id}")
def get_task(task_id: str, db: Session = Depends(get_db),
             _: User = Depends(require_admin)):
    t = db.get(Task, task_id)
    if not t:
        raise HTTPException(404, "任务不存在")
    return t.to_dict()


@router.get("/tasks/{task_id}/log")
def get_task_log(task_id: str, offset: int = 0, db: Session = Depends(get_db),
                 _: User = Depends(require_admin)):
    if not db.get(Task, task_id):
        raise HTTPException(404, "任务不存在")
    return runner.read_log(task_id, offset)
