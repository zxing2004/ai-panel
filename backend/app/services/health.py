"""服务自检引擎。

检查维度固定为五项，任何一项失败都会落到明确的状态与可修复动作：
  1. 路径完整性  2. systemd 单元  3. 容器状态  4. 端口监听  5. HTTP 响应
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional

import httpx

from ..core.config import settings
from ..models.installed import InstalledService
from . import dockerctl, systemd
from .metrics import port_listening

# 库/工具类服务没有独立进程与端口，不能按端口未监听判为降级
LIBRARY_ONLY = {"whisper", "kokoro-tts", "musicgen", "ltx-video", "wan-video",
                "agent-lite", "agent-local", "agent-rag"}

REPAIR_LEVEL = {
    "start_unit": "L1",
    "restart_unit": "L1",
    "start_container": "L1",
    "recreate_links": "L1",
    "reinstall_deps": "L2",
    "free_port": "L2",
    "expand_disk": "L3",
    "none": "L3",
}

STATE_LABEL = {
    "healthy": "正常",
    "degraded": "降级",
    "stopped": "已停止",
    "broken": "异常",
    "external": "外部进程",
    "unknown": "未知",
}


@dataclass
class Check:
    name: str
    status: str          # ok / warn / fail / skip
    detail: str


@dataclass
class HealthResult:
    service_id: str
    name: str
    state: str
    state_label: str
    score: int
    checks: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    repair_actions: list = field(default_factory=list)
    checked_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _http_probe(port: int, path: str = "/", timeout: float = 3.0) -> tuple[bool, str]:
    url = f"http://127.0.0.1:{port}{path or '/'}"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as c:
            r = c.get(url)
        # 401/403 说明服务在跑但需要鉴权，视为健康
        ok = r.status_code < 500
        return ok, f"HTTP {r.status_code}"
    except httpx.ConnectError:
        return False, "连接被拒绝"
    except httpx.TimeoutException:
        return False, "响应超时"
    except Exception as e:
        return False, type(e).__name__


def check(service: dict, rec: Optional[InstalledService],
          auto_repair_enabled: bool = False) -> HealthResult:
    sid = service["id"]
    name = service.get("name", sid)
    port = int(service.get("port") or (rec.port if rec else 0) or 0)
    checks: list[Check] = []
    issues: list[str] = []
    actions: list[str] = []

    installed = rec is not None
    method = rec.method if rec else ""

    # 1. 路径完整性
    if installed and method == "native" and rec.install_path:
        from pathlib import Path
        p = Path(rec.install_path)
        if p.exists():
            checks.append(Check("路径完整性", "ok", rec.install_path))
        else:
            checks.append(Check("路径完整性", "fail", f"路径不存在：{rec.install_path}"))
            issues.append("安装路径丢失")
            actions.append("reinstall_deps")
    else:
        checks.append(Check("路径完整性", "skip", "非原生安装或无路径记录"))

    # 2. systemd 单元
    unit = rec.unit_name if rec else ""
    unit_active = False
    if unit:
        unit_active = systemd.is_active(unit)
        checks.append(Check("systemd 单元", "ok" if unit_active else "fail",
                            f"{unit} {'active' if unit_active else 'inactive'}"))
        if not unit_active:
            issues.append(f"单元 {unit} 未运行")
            actions.append("restart_unit" if installed else "start_unit")
    else:
        checks.append(Check("systemd 单元", "skip", "未托管"))

    # 3. 容器状态
    container_running = False
    if rec and method == "docker" and rec.container_name:
        st = dockerctl.container_state(rec.container_name)
        container_running = st == "running"
        checks.append(Check("容器状态", "ok" if container_running else "fail",
                            f"{rec.container_name}: {st}"))
        if not container_running:
            issues.append(f"容器状态为 {st}")
            actions.append("start_container")
    else:
        checks.append(Check("容器状态", "skip", "非容器部署"))

    # 4. 端口监听
    library = sid in LIBRARY_ONLY
    listening = port_listening(port) if port and not library else False
    if library:
        checks.append(Check("端口监听", "skip", "库/工具类服务，无独立监听端口"))
    elif port:
        checks.append(Check("端口监听", "ok" if listening else ("warn" if installed else "skip"),
                            f":{port} {'listening' if listening else 'not listening'}"))
        if installed and not listening:
            issues.append(f"端口 {port} 未监听")
            if unit_active:
                actions.append("restart_unit")
            elif container_running:
                actions.append("start_container")
    else:
        checks.append(Check("端口监听", "skip", "无端口（库/工具类）"))

    # 5. HTTP 响应
    http_ok = None
    if library:
        checks.append(Check("HTTP 响应", "skip", "库/工具类服务，无 HTTP 端点"))
    elif port and listening:
        http_ok, detail = _http_probe(port, service.get("web_path", "/"))
        checks.append(Check("HTTP 响应", "ok" if http_ok else "warn", detail))
        if not http_ok:
            issues.append(f"HTTP 探测失败：{detail}")
    else:
        checks.append(Check("HTTP 响应", "skip", "跳过"))

    # —— 状态判定 ——
    failed = [c for c in checks if c.status == "fail"]
    warns = [c for c in checks if c.status == "warn"]

    if not installed:
        if listening:
            state = "external"
            issues.append("检测到端口在监听但未纳管")
        else:
            state = "unknown"
    elif any(c.status == "fail" for c in checks if c.name == "路径完整性"):
        state = "broken"
    elif unit and not unit_active:
        state = "stopped"
    elif method == "docker" and not container_running:
        state = "stopped"
    elif failed:
        state = "broken"
    elif warns:
        state = "degraded"
    elif port and not listening and not library:
        state = "degraded"
    else:
        state = "healthy"

    score = max(0, 100 - 25 * len(failed) - 10 * len(warns))

    # 去重并保持顺序
    seen, uniq = set(), []
    for a in actions:
        if a not in seen:
            seen.add(a)
            uniq.append(a)

    return HealthResult(
        service_id=sid, name=name, state=state,
        state_label=STATE_LABEL.get(state, state),
        score=score,
        checks=[asdict(c) for c in checks],
        issues=issues,
        repair_actions=[{"action": a, "level": REPAIR_LEVEL.get(a, "L3")} for a in uniq],
        checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def summary(results: list[HealthResult]) -> dict:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.state] = counts.get(r.state, 0) + 1
    return {
        "total": len(results),
        "by_state": counts,
        "unhealthy": sum(1 for r in results if r.state in ("stopped", "broken", "degraded")),
        "repairable": sum(1 for r in results if r.repair_actions),
    }
