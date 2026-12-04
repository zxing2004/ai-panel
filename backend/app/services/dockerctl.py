"""Docker 环境与镜像加速管理。

背景：本机实测 registry-1.docker.io 直连超时，不配置加速器则 Docker 安装方式不可用。
因此加速器配置不是可选项，而是 Docker 路径的前置依赖。
"""
from __future__ import annotations

import json
import subprocess
import time
from typing import Optional

import httpx

from . import shell
from .shell import Logger

DAEMON_JSON = "/etc/docker/daemon.json"

# 候选加速器。国内公共加速器存活期普遍较短，故一律以实测结果为准，不预设可用性。
CANDIDATE_MIRRORS = [
    "https://docker.m.daocloud.io",
    "https://docker.1panel.live",
    "https://hub.rat.dev",
    "https://docker.nju.edu.cn",
    "https://mirror.ccs.tencentyun.com",
    "https://dockerproxy.net",
]


def status() -> dict:
    installed = shell.which("docker") is not None
    version = ""
    running = False
    if installed:
        r = subprocess.run(["docker", "--version"], capture_output=True, text=True)
        version = r.stdout.strip()
        r2 = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                            capture_output=True, text=True)
        running = r2.returncode == 0
    mirrors, storage = [], ""
    try:
        with open(DAEMON_JSON, encoding="utf-8") as f:
            cfg = json.load(f)
        mirrors = cfg.get("registry-mirrors", [])
        storage = cfg.get("data-root", "")
    except (FileNotFoundError, json.JSONDecodeError, PermissionError):
        pass
    return {
        "installed": installed,
        "running": running,
        "version": version,
        "mirrors": mirrors,
        "data_root": storage,
        "accelerated": bool(mirrors),
    }


def test_mirrors(candidates: Optional[list[str]] = None, timeout: float = 4.0) -> list[dict]:
    """并发探测各加速器的 /v2/ 端点。返回按耗时排序的结果。"""
    urls = candidates or CANDIDATE_MIRRORS
    results: list[dict] = []

    def probe(url: str) -> dict:
        t0 = time.time()
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as c:
                r = c.get(url.rstrip("/") + "/v2/")
            ms = int((time.time() - t0) * 1000)
            ok = r.status_code in (200, 401)  # 401 表示服务正常但需鉴权
            return {"url": url, "ok": ok, "status": r.status_code, "ms": ms}
        except Exception as e:
            return {"url": url, "ok": False, "status": 0,
                    "ms": int((time.time() - t0) * 1000), "error": type(e).__name__}

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(urls)) as pool:
        results = list(pool.map(probe, urls))
    return sorted(results, key=lambda x: (not x["ok"], x["ms"]))


def apply_mirrors(mirrors: list[str], log: Logger) -> dict:
    """写入 daemon.json 并重启 docker。保留已有其它配置项。"""
    if not mirrors:
        raise ValueError("加速器列表为空")

    cfg: dict = {}
    try:
        with open(DAEMON_JSON, encoding="utf-8") as f:
            cfg = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, PermissionError):
        cfg = {}

    cfg["registry-mirrors"] = mirrors
    content = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"

    log(f"写入 {DAEMON_JSON}")
    log(content.strip())
    shell.sudo(["mkdir", "-p", "/etc/docker"], log=log, check=False)

    proc = subprocess.run(["sudo", "-n", "tee", DAEMON_JSON],
                          input=content, text=True, capture_output=True)
    if proc.returncode != 0:
        raise PermissionError(f"写入失败：{proc.stderr.strip() or '需要 sudo 权限'}")

    shell.sudo(["systemctl", "daemon-reload"], log=log, check=False)
    rc, _ = shell.sudo(["systemctl", "restart", "docker"], log=log, check=False)
    if rc != 0:
        log("docker 重启失败，配置已写入但需手动重启生效")
        return {"applied": True, "restarted": False, "mirrors": mirrors}
    log("docker 已重启，加速器生效")
    return {"applied": True, "restarted": True, "mirrors": mirrors}


def container_state(name: str) -> str:
    """返回容器状态：running / exited / created / missing / unknown。"""
    if not shell.which("docker"):
        return "unavailable"
    r = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.Status}}", name],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        return "missing"
    return (r.stdout or "unknown").strip() or "unknown"


def list_containers() -> list[dict]:
    """列出所有容器（含已停止），用于发现与纳管。"""
    if not shell.which("docker"):
        return []
    r = subprocess.run(
        ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        return []
    out = []
    for line in (r.stdout or "").strip().splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            out.append({"name": parts[0], "image": parts[1], "status": parts[2],
                        "ports": parts[3] if len(parts) > 3 else ""})
    return out


def install_docker(log: Logger) -> dict:
    """通过 apt 安装 Docker Engine（走国内镜像源）。"""
    if shell.which("docker"):
        log("docker 已存在，跳过安装")
        return {"installed": True, "skipped": True}

    # 安装前确保 apt 源可用且不过慢（失败不影响主流程）
    try:
        from . import aptsrc
        aptsrc.ensure_fast(log)
    except Exception as e:
        log(f"apt 源优化跳过：{type(e).__name__}: {e}")

    log("更新 apt 索引")
    shell.sudo(["apt-get", "update", "-qq"], log=log)

    log("安装 docker.io 与 compose 插件")
    shell.sudo([
        "env", "DEBIAN_FRONTEND=noninteractive",
        "apt-get", "install", "-y", "-qq", "docker.io", "docker-compose-v2",
    ], log=log)

    shell.sudo(["systemctl", "enable", "--now", "docker"], log=log, check=False)
    log("docker 安装完成")
    return {"installed": True, "skipped": False}
