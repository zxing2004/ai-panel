"""服务更新检测与升级。

版本口径按安装方式区分：

- git 服务：以仓库 HEAD 提交为版本。远端用 `git ls-remote` 取，本地用 `rev-parse`。
  这是唯一不依赖上游发布规范的可靠信号——多数服务不打 tag。
- pip 服务：以虚拟环境内可过期依赖的数量为信号，具体包名与新版本作为明细展示。
- script / docker：暂不自动判定。脚本型无版本元数据；容器需比对 registry 摘要，
  收益与复杂度不匹配，明确标为「不支持自动检查」，避免给出错误结论。
"""
from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ..core.config import settings
from . import shell

GIT_TIMEOUT = 25


def _now():
    return datetime.now(timezone.utc)


def kind_of(service: dict, method: str) -> str:
    """判定更新检查方式。"""
    if method == "docker":
        return "docker"
    native = (service.get("install") or {}).get("native") or {}
    t = native.get("type")
    if t == "git" and native.get("repo"):
        return "git"
    if t == "pip":
        return "pip"
    return "script"


def _repo_dir(rec) -> Optional[Path]:
    p = rec.install_path
    if not p:
        return None
    d = Path(p)
    return d if d.exists() else None


def _git(*args, cwd: Optional[Path] = None, timeout: int = GIT_TIMEOUT) -> Optional[str]:
    try:
        r = subprocess.run(["git", "-c", "safe.directory=*", *args],
                           cwd=str(cwd) if cwd else None,
                           capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip() if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, Exception):
        return None


def _git_state(rec, repo: str) -> dict:
    d = _repo_dir(rec)
    if not d or not (d / ".git").exists():
        return {"supported": True, "error": "未找到 .git 目录，无法判定版本"}

    branch = _git("rev-parse", "--abbrev-ref", "HEAD", cwd=d) or "HEAD"
    local = _git("rev-parse", "HEAD", cwd=d)
    if not local:
        return {"supported": True, "error": "读取本地提交失败"}

    # 远端取对应分支的提交；分支名异常时退化为取 HEAD
    ref = f"refs/heads/{branch}" if branch not in ("HEAD", "") else "HEAD"
    remote_out = _git("ls-remote", repo, ref, timeout=GIT_TIMEOUT)
    if not remote_out:
        return {"supported": True, "current": local[:7],
                "error": "无法访问远端仓库（网络或代理问题），本次跳过"}

    remote = remote_out.split()[0] if remote_out.split() else ""
    if not remote:
        return {"supported": True, "current": local[:7], "error": "远端返回为空"}

    available = remote != local
    return {
        "supported": True,
        "current": local[:7],
        "latest": remote[:7],
        "available": available,
        "detail": f"分支 {branch}",
        "remote_sha": remote,
        "local_sha": local,
    }


def _venv_python(rec) -> Optional[Path]:
    """虚拟环境位置随安装方式不同：有的 install_path 直接指向 venv，
    有的指向应用目录、venv 另存于 <install_root>/venvs/<service_id>。"""
    cands = []
    if rec.install_path:
        cands.append(Path(rec.install_path) / "bin" / "python")
    cands.append(settings.install_root / "venvs" / rec.service_id / "bin" / "python")
    for py in cands:
        if py.exists():
            return py
    return None


OUTDATED_RE = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)")


def _pip_state(rec) -> dict:
    py = _venv_python(rec)
    if not py:
        return {"supported": True, "error": "未找到虚拟环境，无法判定版本"}

    uv = shell.uv_bin()
    if not uv:
        return {"supported": True, "error": "未安装 uv，无法检查依赖版本"}

    try:
        r = subprocess.run([uv, "pip", "list", "--outdated", "--python", str(py)],
                           capture_output=True, text=True, timeout=120)
        out = (r.stdout or "").strip()
    except Exception:
        return {"supported": True, "error": "依赖检查超时"}

    lines = [ln for ln in out.splitlines() if ln.strip()]
    rows = []
    for ln in lines:
        m = OUTDATED_RE.match(ln)
        if m and not m.group(1).startswith("-") and m.group(1) != "Package":
            rows.append(m.group(1))

    if not rows:
        # 无输出可能是环境没有依赖，也可能命令不受支持，按"已是最新"处理
        return {"supported": True, "current": _pkg_count(py), "available": False}

    return {
        "supported": True,
        "current": _pkg_count(py),
        "latest": f"{len(rows)} 个依赖可更新",
        "available": True,
        "detail": "、".join(rows[:3]) + ("…" if len(rows) > 3 else ""),
    }


def _pkg_count(py: Path) -> str:
    uv = shell.uv_bin()
    if not uv:
        return ""
    try:
        r = subprocess.run([uv, "pip", "list", "--python", str(py)],
                           capture_output=True, text=True, timeout=60)
        lines = [ln for ln in (r.stdout or "").splitlines()
                 if ln.strip() and not ln.startswith("Package")]
        return f"{len(lines)} 个依赖"
    except Exception:
        return ""


def check(rec, service: dict) -> dict:
    """检查单个服务是否有更新。返回结构化结果，不抛异常。"""
    kind = kind_of(service, rec.method)
    base = {"service_id": rec.service_id, "kind": kind, "checked_at": _now()}

    if kind == "docker":
        return {**base, "supported": False,
                "detail": "容器镜像需比对仓库摘要，暂不支持自动检查"}
    if kind == "script":
        return {**base, "supported": False,
                "detail": "脚本型安装无版本元数据，暂不支持自动检查"}

    try:
        if kind == "git":
            repo = service["install"]["native"]["repo"]
            res = _git_state(rec, repo)
        else:
            res = _pip_state(rec)
    except Exception as e:
        res = {"supported": True, "error": f"{type(e).__name__}: {e}"}

    return {**base, **res, "available": bool(res.get("available"))}


def seed_version(rec, service: dict) -> str:
    """安装完成时记录本地版本，避免列表里出现空版本。"""
    kind = kind_of(service, rec.method)
    if kind == "git":
        d = _repo_dir(rec)
        sha = _git("rev-parse", "HEAD", cwd=d) if d else None
        return sha[:7] if sha else ""
    if kind == "pip":
        py = _venv_python(rec)
        return _pkg_count(py) if py else ""
    return ""


def persist(db, rec, result: dict) -> None:
    """把检查结果写回记录，供列表直接展示而无需每次实时探测。"""
    if result.get("error") and not result.get("current"):
        # 完全失败时不覆盖已有状态，只更新时间，避免把"未知"显示成"无更新"
        rec.update_checked_at = result["checked_at"]
        db.commit()
        return

    if result.get("current"):
        rec.installed_version = result["current"]
    if result.get("latest"):
        rec.latest_version = result["latest"]
    rec.update_available = "true" if result.get("available") else "false"
    rec.update_checked_at = result["checked_at"]
    db.commit()


# ———————————————— 升级 ————————————————

def upgrade(ctx, rec) -> dict:
    """在任务上下文中执行升级。ctx 提供 log / service。"""
    service = ctx.service
    kind = kind_of(service, rec.method)
    ctx.log(f"开始升级 {rec.service_id}（{kind}）")

    if kind == "git":
        _upgrade_git(ctx, rec, service)
    elif kind == "pip":
        _upgrade_pip(ctx, rec)
    else:
        raise RuntimeError(f"{kind} 类型服务暂不支持自动升级")

    # 重启托管单元，让新代码/依赖生效
    if rec.unit_name:
        ctx.log(f"重启 {rec.unit_name}")
        from . import systemd
        systemd.restart(rec.unit_name, ctx.log)
    elif rec.container_name:
        ctx.log("容器型服务需手动重建容器以应用更新")

    ctx.log("升级完成")
    return {"message": "升级完成"}


def _upgrade_git(ctx, rec, service: dict) -> None:
    d = _repo_dir(rec)
    if not d:
        raise RuntimeError("安装目录不存在")

    repo = service["install"]["native"]["repo"]
    state = _git_state(rec, repo)
    if state.get("error"):
        ctx.log(f"检查更新时提示：{state['error']}")

    from .installer import GIT_PULL_TIMEOUT
    try:
        r = subprocess.run(["git", "-C", str(d), "pull", "--ff-only"],
                           capture_output=True, text=True, timeout=GIT_PULL_TIMEOUT)
        tail = (r.stdout or r.stderr or "").strip().splitlines()[-2:]
        for line in tail:
            ctx.log(line)
        if r.returncode != 0:
            raise RuntimeError(f"git pull 失败（{r.returncode}）：{tail[-1] if tail else ''}")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"git pull 超过 {GIT_PULL_TIMEOUT}s 未完成")

    req = d / "requirements.txt"
    if req.exists():
        from .installer import _pip_install  # 复用依赖安装（含选源与降级）
        py = _venv_python(rec)
        if not py:
            raise RuntimeError("虚拟环境缺失，无法更新依赖")
        ctx.venv_dir = py.parent.parent
        ctx.log("更新依赖")
        _pip_install(ctx, ["-r", str(req)], torch_rocm=False)


def _upgrade_pip(ctx, rec) -> None:
    """pip 型服务以目录中的 package 字段为准；无该字段时退回 requirements.txt。"""
    py = _venv_python(rec)
    if not py:
        raise RuntimeError("虚拟环境缺失，无法升级")

    from .installer import _pip_install
    ctx.venv_dir = py.parent.parent

    native = (ctx.service.get("install") or {}).get("native") or {}
    pkg = (native.get("package") or "").strip()

    if pkg:
        ctx.log(f"升级到最新版本：{pkg}")
        _pip_install(ctx, ["--upgrade", *pkg.split()], torch_rocm="torch" in pkg)
        return

    d = _repo_dir(rec)
    req = (d / "requirements.txt") if d else None
    if req and req.exists():
        ctx.log("升级依赖到最新")
        _pip_install(ctx, ["--upgrade", "-r", str(req)])
        return

    raise RuntimeError("未找到可用的升级目标（无 package 字段与 requirements.txt）")
