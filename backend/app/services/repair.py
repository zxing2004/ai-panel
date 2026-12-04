"""自动修复：仅执行 L1 安全动作，L2/L3 转为人工指引。

三条硬约束
----------
1. 只有 L1（重启/拉起/重连）允许自动执行；涉及重装、改配置、清理数据的一律转人工。
2. 同一服务同一动作在冷却期内失败过，就不再自动重试，避免修复风暴。
3. 每次修复都落 RepairLog，并复检确认是否真的恢复。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from ..models.health import RepairLog
from ..models.installed import InstalledService
from . import dockerctl, systemd
from .metrics import port_listening

COOLDOWN_MINUTES = 10
# 启动后等待端口就绪的上限。模型加载慢，窗口过短会误判为修复失败。
PORT_WAIT_SECONDS = 25

MANUAL_HINT = {
    "reinstall_deps": "需要重新执行安装以重建虚拟环境与依赖",
    "free_port": "端口被其它进程占用，需先确认占用者再决定是否终止",
    "expand_disk": "磁盘不足，需清理或扩容后再试",
    "recreate_links": "软链丢失，需重新建立模型目录映射",
}

LEVEL = {
    "start_unit": "L1", "restart_unit": "L1", "start_container": "L1",
    "reinstall_deps": "L2", "free_port": "L2",
    "expand_disk": "L3", "recreate_links": "L2",
}


def _recent_failure(db: Session, service_id: str, action: str) -> bool:
    since = datetime.now(timezone.utc) - timedelta(minutes=COOLDOWN_MINUTES)
    q = (db.query(RepairLog)
         .filter(RepairLog.service_id == service_id,
                 RepairLog.action == action,
                 RepairLog.result == "failed",
                 RepairLog.created_at >= since.replace(tzinfo=None))
         .first())
    return q is not None


def _record(db: Session, service_id: str, action: str, ok: bool, detail: str) -> None:
    db.add(RepairLog(service_id=service_id, action=action,
                     result="success" if ok else "failed", detail=detail[:1000]))
    db.commit()


def repair(db: Session, service: dict, rec: Optional[InstalledService],
           action: str, log=lambda m: None) -> dict:
    sid = service["id"]
    level = LEVEL.get(action, "L3")

    if level != "L1":
        hint = MANUAL_HINT.get(action, "需人工处理")
        log(f"{sid}/{action} 为 {level} 级，已转为人工指引：{hint}")
        _record(db, sid, action, False, f"{level} 未自动执行：{hint}")
        return {"ok": False, "action": action, "level": level,
                "requires_manual": True, "detail": hint}

    if _recent_failure(db, sid, action):
        detail = f"{COOLDOWN_MINUTES} 分钟内该动作已失败过，暂不重试"
        log(f"{sid}/{action} 跳过：{detail}")
        return {"ok": False, "action": action, "level": level,
                "requires_manual": False, "detail": detail, "cooldown": True}

    try:
        if action in ("start_unit", "restart_unit"):
            unit = rec.unit_name if rec else ""
            if not unit:
                raise ValueError("无 systemd 单元可操作")
            if action == "start_unit":
                systemd.start(unit, log)
            else:
                systemd.restart(unit, log)
            ok = systemd.is_active(unit)
            detail = f"{unit} -> {'active' if ok else 'inactive'}"

        elif action == "start_container":
            name = rec.container_name if rec else ""
            if not name:
                raise ValueError("无容器名可操作")
            from . import shell
            shell.run(["docker", "start", name], log=log)
            st = dockerctl.container_state(name)
            ok = st == "running"
            detail = f"{name} -> {st}"

        else:
            raise ValueError(f"未知动作 {action}")

    except Exception as e:
        detail = f"{type(e).__name__}: {e}"
        log(f"修复失败：{detail}")
        _record(db, sid, action, False, detail)
        return {"ok": False, "action": action, "level": level,
                "requires_manual": False, "detail": detail}

    # 复检：服务加载模型往往需要十几秒，固定短窗口会误判失败，
    # 故轮询等待，并以"进程活着"作为成功判据，端口状态只作为附加信息。
    if ok and service.get("port"):
        port = int(service["port"])
        deadline = time.time() + PORT_WAIT_SECONDS
        listening = port_listening(port)
        while not listening and time.time() < deadline:
            time.sleep(1)
            listening = port_listening(port)
        if listening:
            detail += "，端口已监听"
        else:
            detail += f"，进程已启动但端口 {port} 在 {PORT_WAIT_SECONDS}s 内未就绪（可能仍在加载模型）"

    log(f"{'修复成功' if ok else '修复后仍未恢复'}：{detail}")
    _record(db, sid, action, ok, detail)
    return {"ok": ok, "action": action, "level": level,
            "requires_manual": False, "detail": detail}
