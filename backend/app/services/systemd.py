"""systemd 单元生成与生命周期管理。

面板以普通用户运行，写单元文件与 systemctl 操作统一经 sudo 非交互执行。
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from . import shell
from .shell import Logger

UNIT_DIR = Path("/etc/systemd/system")
TEMPLATE = """[Unit]
Description={description}
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User={user}
WorkingDirectory={workdir}
Environment={env_lines}
ExecStart={exec_start}
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
"""


def unit_name(service_id: str) -> str:
    return f"aipanel-{service_id}.service"


def render(service: dict, exec_start: str, workdir: str, env: dict) -> str:
    env_lines = " ".join(f'"{k}={v}"' for k, v in env.items()) or '"PATH=/usr/local/bin:/usr/bin:/bin"'
    return TEMPLATE.format(
        description=service.get("description") or service["name"],
        user=service.get("run_as", "root") if isinstance(service.get("run_as"), str) else "root",
        workdir=workdir,
        env_lines=env_lines,
        exec_start=exec_start,
    )


def write_unit(name: str, content: str, log: Logger) -> None:
    """写入单元文件。优先经特权包装器（限定 aipanel- 前缀），否则回退到 tee。"""
    target = UNIT_DIR / name
    from ..core.config import settings

    wrapper = settings.sudo_wrapper
    if wrapper.exists() and os.access(wrapper, os.X_OK):
        cmd = ["sudo", "-n", str(wrapper), "write-unit", name]
    else:
        cmd = ["sudo", "-n", "tee", str(target)]

    proc = subprocess.run(cmd, input=content, text=True, capture_output=True)
    if proc.returncode != 0:
        raise PermissionError(
            f"写入 {target} 失败：{proc.stderr.strip() or '需要 sudo 权限'}"
        )
    log(f"已写入单元文件 {target}")


def daemon_reload(log: Logger) -> None:
    shell.sudo(["systemctl", "daemon-reload"], log=log)


def enable(name: str, log: Logger) -> None:
    shell.sudo(["systemctl", "enable", name], log=log)


def disable(name: str, log: Logger) -> None:
    shell.sudo(["systemctl", "disable", name], log=log, check=False)


def start(name: str, log: Logger) -> None:
    shell.sudo(["systemctl", "start", name], log=log)


def stop(name: str, log: Logger) -> None:
    shell.sudo(["systemctl", "stop", name], log=log, check=False)


def restart(name: str, log: Logger) -> None:
    shell.sudo(["systemctl", "restart", name], log=log)


def remove_unit(name: str, log: Logger) -> None:
    stop(name, log)
    disable(name, log)
    from ..core.config import settings

    wrapper = settings.sudo_wrapper
    if wrapper.exists() and os.access(wrapper, os.X_OK):
        cmd = ["sudo", "-n", str(wrapper), "remove-unit", name]
    else:
        cmd = ["sudo", "-n", "rm", "-f", str(UNIT_DIR / name)]
    rc, _ = shell.run(cmd, log=log, check=False)
    if rc != 0:
        log("单元文件移除失败，请手动检查 /etc/systemd/system/")
    daemon_reload(log)


def is_active(name: str) -> bool:
    r = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True)
    return r.stdout.strip() == "active"


def journal_tail(name: str, lines: int = 60) -> str:
    r = subprocess.run(
        ["journalctl", "-u", name, "-n", str(lines), "--no-pager", "-o", "cat"],
        capture_output=True, text=True,
    )
    return r.stdout
