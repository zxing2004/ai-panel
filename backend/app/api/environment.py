"""环境配置：显卡检测与驱动/加速运行时安装。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..models.task import Task
from ..models.user import User
from ..services import gpu
from ..services.runner import runner
from .auth import current_user, require_admin

router = APIRouter(prefix="/api/env", tags=["environment"])


class InstallIn(BaseModel):
    vendor: str = Field(pattern="^(nvidia|amd|intel)$")
    part: str = Field(default="all", pattern="^(all|driver|runtime)$")


@router.get("/gpu")
def detect_gpu(_: User = Depends(current_user)):
    """枚举显卡、运行时状态与告警。只读接口，供性能页与环境页共用。"""
    return gpu.detect()


@router.get("/gpu/plan")
def gpu_plan(vendor: str = Query(...), part: str = Query("all"),
             _: User = Depends(require_admin)):
    try:
        return gpu.plan(vendor, part)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/gpu/install")
def install_gpu(body: InstallIn, db: Session = Depends(get_db),
                _: User = Depends(require_admin)):
    """异步安装驱动或加速运行时。"""
    # 先做一次可行性校验，避免把注定失败的任务排进队列
    try:
        plan = gpu.plan(body.vendor, body.part)
    except ValueError as e:
        raise HTTPException(400, str(e))

    found = {g["vendor"] for g in gpu.detect()["gpus"] if g["usable"]}
    if body.vendor not in found:
        raise HTTPException(
            400,
            f"未检测到 {gpu.VENDOR_LABEL.get(body.vendor, body.vendor)} 显卡，"
            "拒绝安装其驱动（在无对应硬件的机器上安装厂商驱动可能破坏系统启动）。",
        )

    task = Task(id=str(uuid.uuid4()), service_id=f"gpu:{body.vendor}",
                action=f"install-{body.part}", method="apt", status="pending")
    task.log_path = str(runner.log_path(task.id))
    db.add(task)
    db.commit()

    vendor, part = body.vendor, body.part

    def work(log):
        log(f"安装计划：{plan['vendor_label']} / {part}")
        for step in plan["steps"]:
            log(f"— {step['label']}：{step['hint']}")
        result = gpu.install(vendor, part, log)
        if not result["ok"]:
            raise RuntimeError(result["message"])
        return {"message": result["message"]}

    runner.submit(task.id, work)
    return {"task_id": task.id, "status": "pending", "plan": plan}
