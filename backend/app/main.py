"""AI 服务整合面板 - 应用入口。

面板必须以 root 运行：安装、systemd 托管、内核参数调优、GPU 性能级别设置
均需要特权。以普通用户部署时会在多处失败，详见 docs/deploy.md「为何必须 root」。
"""
from contextlib import asynccontextmanager
import os
import threading
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import (auth, discovery, docker, environment, health as health_api,
                  services, sources, system, tuning, updates)
from .core.config import settings
from .core.database import Base, SessionLocal, engine, light_migrate

_scheduler_stop = threading.Event()


def _health_scheduler() -> None:
    """周期性自检。间隔与是否自动修复由配置决定。"""
    interval = max(1, settings.health_interval_minutes) * 60
    while not _scheduler_stop.wait(interval):
        db = SessionLocal()
        try:
            health_api.run_checks(db, auto_repair=settings.auto_repair)
        except Exception:
            pass
        finally:
            db.close()


def _auto_upgrade_scheduler() -> None:
    """周期性检查更新；开启自动升级时按服务配置执行。"""
    interval = max(5, settings.update_check_interval_minutes) * 60
    while not _scheduler_stop.wait(interval):
        try:
            updates.run_periodic(auto=settings.auto_upgrade)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    light_migrate(engine)   # 为老库补充新增列（如 users.role）
    db = SessionLocal()
    try:
        auth.ensure_admin(db)
        # 服务重启会中断正在执行的后台任务，需清理僵尸状态，避免前端永久等待
        from .models.task import Task
        stale = db.query(Task).filter(Task.status.in_(["running", "pending"])).all()
        for t in stale:
            t.status = "failed"
            t.message = "服务重启导致任务中断，请重新执行"
            t.finished_at = t.created_at
        if stale:
            db.commit()
    finally:
        db.close()

    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    settings.logs_dir.mkdir(parents=True, exist_ok=True)

    threading.Thread(target=_health_scheduler, daemon=True,
                     name="health-scheduler").start()
    threading.Thread(target=_auto_upgrade_scheduler, daemon=True,
                     name="upgrade-scheduler").start()
    yield
    _scheduler_stop.set()


app = FastAPI(
    title="AI 服务整合面板",
    description="面向 Ubuntu Server 的 AI 服务安装、卸载、跳转、资源评估、自检修复与环境调优",
    version="0.3.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(system.router)
app.include_router(services.router)
app.include_router(docker.router)
app.include_router(health_api.router)
app.include_router(discovery.router)
app.include_router(tuning.router)
app.include_router(environment.router)
app.include_router(sources.router)
app.include_router(updates.router)


@app.exception_handler(PermissionError)
async def permission_error_handler(request: Request, exc: PermissionError):
    """特权操作失败统一返回 403，便于前端提示。"""
    return JSONResponse(status_code=403, content={"detail": str(exc)})


static_dir = Path(__file__).parent / "static"


@app.get("/health")
def health():
    return {"status": "ok", "is_root": os.geteuid() == 0}


@app.get("/")
def index():
    idx = static_dir / "index.html"
    if idx.exists():
        return FileResponse(idx)
    return {"message": "前端未构建。请执行 cd frontend && npm run build，或访问 /docs 查看 API"}


@app.get("/{full_path:path}")
def spa_fallback(full_path: str):
    # 未匹配的 api/ 路径必须返回 404：
    # 抛异常会变成 500（例如用 GET 访问只支持 POST 的接口时）
    if full_path.startswith(("api/", "docs", "openapi.json", "redoc")):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    candidate = static_dir / full_path
    if candidate.is_file():
        return FileResponse(candidate)
    idx = static_dir / "index.html"
    if idx.exists():
        return FileResponse(idx)
    return JSONResponse(status_code=404, content={"detail": "Not Found"})


if static_dir.exists():
    assets = static_dir / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")
