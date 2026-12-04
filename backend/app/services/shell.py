"""命令执行：统一日志、超时、sudo 封装与错误上抛。"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional, Sequence

from ..core.config import settings

Logger = Callable[[str], None]


class CommandError(RuntimeError):
    def __init__(self, cmd: Sequence[str], rc: int, tail: str = ""):
        self.cmd = list(cmd)
        self.rc = rc
        self.tail = tail
        super().__init__(f"命令失败 (rc={rc}): {' '.join(self.cmd)}" + (f"\n{tail}" if tail else ""))


def run(
    cmd: Sequence[str],
    log: Optional[Logger] = None,
    cwd: Optional[str] = None,
    env: Optional[dict] = None,
    timeout: int = 1800,
    check: bool = True,
    shell: bool = False,
) -> tuple[int, str]:
    """执行命令并逐行回调日志。返回 (rc, 合并输出)。"""
    full_env = os.environ.copy()
    if env:
        full_env.update(env)

    display = cmd if isinstance(cmd, str) else " ".join(cmd)
    if log:
        log(f"$ {display}")

    if settings.dry_run:
        if log:
            log("[dry-run] 已跳过执行")
        return 0, ""

    proc = subprocess.Popen(
        cmd, cwd=cwd, env=full_env, shell=shell,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    lines: list[str] = []
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\n")
            lines.append(line)
            if log:
                log(line)
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = 124
        if log:
            log(f"[超时] 超过 {timeout}s 已终止")
    out = "\n".join(lines)
    if check and rc != 0:
        raise CommandError(cmd, rc, "\n".join(lines[-15:]))
    return rc, out


def sudo(cmd: Sequence[str], log: Optional[Logger] = None, **kw) -> tuple[int, str]:
    """以非交互 sudo 执行。失败时给出可操作的提示。

    面板本身以 root 运行时直接执行：再套一层 sudo 既多余，又会被特权包装器的
    动词白名单拒绝（实测 `env apt-get ...` 会报"未知动作 'env'"）。
    """
    if os.geteuid() == 0:
        return run(list(cmd), log=log, **kw)

    wrapper = settings.sudo_wrapper
    if wrapper.exists() and os.access(wrapper, os.X_OK):
        full = ["sudo", "-n", str(wrapper), *cmd]
    else:
        full = ["sudo", "-n", *cmd]

    try:
        return run(full, log=log, **kw)
    except CommandError as e:
        if "password is required" in e.tail or "sudo: a password" in e.tail:
            raise PermissionError(
                "sudo 需要密码或未配置免密。请按 docs/deploy.md 配置 /etc/sudoers.d/ai-panel"
            ) from e
        raise


def which(name: str) -> Optional[str]:
    return shutil.which(name)


def capture(cmd: Sequence[str], timeout: int = 10) -> Optional[str]:
    """执行并只返回 stdout（失败返回 None）。用于探测类调用，不抛异常。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None


def uv_bin() -> Optional[str]:
    """定位 uv。systemd 环境下 PATH 常不含 ~/.local/bin，需显式回退查找。"""
    found = shutil.which("uv")
    if found:
        return found
    for cand in (Path.home() / ".local" / "bin" / "uv",
                 Path("/usr/local/bin/uv"),
                 Path("/usr/bin/uv")):
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path
