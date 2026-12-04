"""运行环境调优接口。

本组接口要求面板以 root 运行：写 /proc/sys、/sys 与 /etc/sysctl.d 均需特权。
非 root 时直接返回 403 并说明原因，不做静默降级。
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from ..models.user import User
from ..services import tuning
from .auth import current_user, require_admin

router = APIRouter(prefix="/api/tuning", tags=["tuning"])


class ApplyIn(BaseModel):
    profile: Optional[str] = None
    items: Optional[dict] = None


def require_root() -> None:
    if os.geteuid() != 0:
        raise HTTPException(
            403,
            "该操作需要 root 权限。当前面板以非 root 用户运行，"
            "请将 systemd 单元的 User 改为 root 后重启服务。",
        )


@router.get("/inspect")
def inspect(_: User = Depends(require_admin)):
    """读取当前调优项现状与可用预设。"""
    data = tuning.inspect()
    data["root_required"] = True
    return data


@router.post("/apply")
def apply(body: ApplyIn, _: User = Depends(require_admin)):
    """应用调优预设或单项参数。"""
    require_root()
    try:
        return tuning.apply(profile=body.profile, items=body.items)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
