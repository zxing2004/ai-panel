"""Docker 环境与镜像加速接口。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..models.task import Task
from ..models.user import User
from ..services import dockerctl
from ..services.runner import runner
from .auth import current_user, require_admin

router = APIRouter(prefix="/api/docker", tags=["docker"])


class MirrorsIn(BaseModel):
    mirrors: list[str] = Field(min_length=1, max_length=6)


@router.get("/status")
def docker_status(_: User = Depends(require_admin)):
    return dockerctl.status()


@router.get("/mirrors/candidates")
def candidates(_: User = Depends(require_admin)):
    return {"items": dockerctl.CANDIDATE_MIRRORS}


@router.get("/mirrors/test")
def test_mirrors(_: User = Depends(require_admin)):
    """实测各加速器可用性与延迟，按可用优先、延迟升序返回。"""
    results = dockerctl.test_mirrors()
    return {
        "items": results,
        "recommended": [r["url"] for r in results if r["ok"]][:3],
    }


@router.post("/mirrors/apply")
def apply_mirrors(body: MirrorsIn, _: User = Depends(require_admin)):
    try:
        return dockerctl.apply_mirrors(body.mirrors, lambda m: None)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/install")
def install_docker(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """异步安装 Docker Engine。"""
    task = Task(id=str(uuid.uuid4()), service_id="docker", action="install",
                method="apt", status="pending")
    task.log_path = str(runner.log_path(task.id))
    db.add(task)
    db.commit()

    def work(log):
        dockerctl.install_docker(log)
        return {"message": "Docker 已安装，建议继续配置镜像加速器"}

    runner.submit(task.id, work)
    return {"task_id": task.id, "status": "pending"}
