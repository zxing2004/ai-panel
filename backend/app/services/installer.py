"""安装/卸载执行器：原生与 Docker 双路径。

设计约束
--------
1. 所有路径必须落在 settings.install_root 之下，卸载时做前缀校验，杜绝误删。
2. 命令一律以参数列表传递，不拼接 shell 字符串，避免注入。
3. 需要特权的操作统一走 sudo 非交互；失败时给出可操作的补救说明。
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ..core.config import settings
from . import dockerctl, shell, sources, systemd
from .shell import CommandError, Logger

# 可作为常驻服务托管的启动规格。占位符：{venv} {app} {port}
START_SPEC: dict[str, dict] = {
    "open-webui": {
        "argv": ["{venv}/bin/open-webui", "serve", "--host", "0.0.0.0", "--port", "{port}"],
        "env": {"HF_ENDPOINT": "https://hf-mirror.com", "HF_HOME": "{root}/hf"},
    },
    "comfyui-sdxl": {
        "argv": ["{venv}/bin/python", "{app}/main.py", "--listen", "0.0.0.0",
                 "--port", "{port}", "--use-split-cross-attention"],
        "env": {"HF_ENDPOINT": "https://hf-mirror.com"},
    },
    "comfyui-flux": {
        "argv": ["{venv}/bin/python", "{app}/main.py", "--listen", "0.0.0.0", "--port", "{port}"],
        "env": {"HF_ENDPOINT": "https://hf-mirror.com"},
    },
    "sd-webui": {
        "argv": ["{venv}/bin/python", "{app}/launch.py", "--listen", "--port", "{port}"],
        "env": {},
    },
    "ace-step": {
        "argv": ["{venv}/bin/python", "{app}/app.py", "--server_port", "{port}"],
        "env": {"HF_ENDPOINT": "https://hf-mirror.com"},
    },
    "ollama": {
        "argv": ["{venv}/bin/ollama", "serve"],
        "env": {},
    },
}

# 需要确认后才执行的脚本型安装（下载远程脚本有供应链风险）
SCRIPT_INSTALLS: dict[str, list[str]] = {
    "ollama": ["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
}

LIBRARY_ONLY = {"whisper", "kokoro-tts", "musicgen", "ltx-video", "wan-video",
                "agent-lite", "agent-local", "agent-rag"}


class InstallError(RuntimeError):
    pass


@dataclass
class Ctx:
    service: dict
    method: str
    log: Logger
    app_dir: Optional[Path] = None
    venv_dir: Optional[Path] = None
    meta: dict = field(default_factory=dict)

    @property
    def sid(self) -> str:
        return self.service["id"]

    @property
    def port(self) -> int:
        return int(self.service.get("port") or 0)


def _guard_path(p: Path) -> Path:
    """确保路径位于 install_root 内，防止误删系统目录。"""
    root = settings.install_root.resolve()
    target = p.resolve()
    if root != target and root not in target.parents:
        raise InstallError(f"拒绝操作 install_root 之外的路径: {target}")
    return target


def docker_available() -> bool:
    return shell.which("docker") is not None


def uv_available() -> bool:
    return shell.uv_bin() is not None


# —— 基础步骤 ——

def _ensure_venv(ctx: Ctx) -> Path:
    venv = settings.venvs_dir / ctx.sid
    shell.ensure_dir(venv.parent)
    if (venv / "bin" / "python").exists():
        ctx.log(f"复用已有虚拟环境 {venv}")
        return venv
    uv = shell.uv_bin()
    if uv:
        shell.run([uv, "venv", str(venv), "--python", "3.12", "--allow-existing"], log=ctx.log)
    else:
        shell.run(["python3", "-m", "venv", str(venv)], log=ctx.log)
    return venv


def _pip_install(ctx: Ctx, packages: list[str], torch_rocm: bool = False) -> None:
    """安装依赖。

    source_mode=auto 时先实测各源再选用；失败自动降级到次优源（最多 2 个）。
    torch 单独处理：必须走 PyTorch 专用索引（否则会装到 CUDA 版），
    且该索引文件体积巨大，选源时应更看重带宽而非延迟。
    """
    py = ctx.venv_dir / "bin" / "python"
    hf = sources.pick("hf", log=ctx.log).get("url") or settings.hf_endpoint
    base_env = {"HF_ENDPOINT": hf, "HF_HOME": str(settings.install_root / "hf")}
    uv = shell.uv_bin()

    if torch_rocm:
        _install_torch(ctx, py, base_env, uv)

    cands = sources.candidates_for("pypi")
    if not cands:
        cands = [{"id": "config", "label": "配置源", "url": settings.pypi_mirror}]
    else:
        ctx.log(f"[源] pypi 选用 {cands[0]['label']}"
                f"（{cands[0]['ttfb_ms']}ms/{cands[0]['kbps']}KB/s）")

    last_rc = 0
    for src in cands[:2]:
        index = src["url"]
        env = {**base_env, "UV_DEFAULT_INDEX": index, "PIP_INDEX_URL": index}
        if uv:
            last_rc, _ = shell.run(
                [uv, "pip", "install", "--python", str(py),
                 "--index-url", index, *packages],
                log=ctx.log, env=env, check=False)
        else:
            shell.run([str(py), "-m", "pip", "install", "--upgrade", "pip"],
                      log=ctx.log, check=False)
            last_rc, _ = shell.run(
                [str(py), "-m", "pip", "install", "--timeout", "120",
                 "--index-url", index, *packages],
                log=ctx.log, env=env, check=False)
        if last_rc == 0:
            return
        ctx.log(f"[源] {src['label']} 安装失败（rc={last_rc}），尝试下一个源")

    raise InstallError(f"依赖安装失败，已尝试 {len(cands[:2])} 个源")


def _install_torch(ctx: Ctx, py: Path, base_env: dict, uv: Optional[str]) -> None:
    cands = sources.candidates_for("torch")
    if not cands:
        cands = [{"id": "config", "label": "配置源", "url": settings.rocm_index}]

    tried = []
    for src in cands:
        ctx.log(f"[源] torch 使用 {src['label']}（{src['url']}）")
        if uv:
            # 必须清空三个索引变量，否则会被 PyPI 的 CUDA 版覆盖
            rc, _ = shell.run(
                ["env", "-u", "UV_DEFAULT_INDEX", "-u", "UV_INDEX_URL", "-u", "PIP_INDEX_URL",
                 uv, "pip", "install", "--python", str(py),
                 "--index-url", src["url"], "torch", "torchvision"],
                log=ctx.log, env=base_env, check=False)
        else:
            rc, _ = shell.run(
                [str(py), "-m", "pip", "install", "--timeout", "300",
                 "--index-url", src["url"], "torch", "torchvision"],
                log=ctx.log, env={**base_env, "PIP_INDEX_URL": src["url"]}, check=False)
        if rc == 0:
            return
        tried.append(f"{src['label']}(rc={rc})")
    raise InstallError(f"torch 安装失败，已尝试：{'、'.join(tried)}")


def _install_unit(ctx: Ctx, app_dir: Path, venv_dir: Path) -> str:
    """为可托管服务生成并启用 systemd 单元，返回单元名（不需要则空串）。"""
    spec = START_SPEC.get(ctx.sid)
    if not spec or not ctx.port:
        ctx.log(f"{ctx.sid} 属于库/工具类，不生成常驻单元")
        return ""

    mapping = {"venv": str(venv_dir), "app": str(app_dir),
               "port": str(ctx.port), "root": str(settings.install_root)}
    argv = [a.format(**mapping) for a in spec["argv"]]
    env = {k: v.format(**mapping) for k, v in spec.get("env", {}).items()}
    # 运行时同样用实测最优的 HF 端点，而非写死值
    if "HF_ENDPOINT" in env:
        env["HF_ENDPOINT"] = sources.pick("hf", log=ctx.log).get("url") or settings.hf_endpoint

    name = systemd.unit_name(ctx.sid)
    content = systemd.render(ctx.service, " ".join(argv), str(app_dir), env)
    systemd.write_unit(name, content, ctx.log)
    systemd.daemon_reload(ctx.log)
    systemd.enable(name, ctx.log)
    systemd.start(name, ctx.log)
    ctx.log(f"单元 {name} 已启动")
    return name


# —— 安装 ——

def install_native(ctx: Ctx, confirm_script: bool = False) -> dict:
    spec = ctx.service.get("install", {}).get("native", {})
    kind = spec.get("type", "pip")
    app_dir = settings.apps_dir / ctx.sid

    if kind == "script":
        if ctx.sid not in SCRIPT_INSTALLS:
            raise InstallError(f"{ctx.sid} 未登记脚本型安装")
        if not confirm_script:
            raise InstallError("脚本型安装需显式确认（会执行远程下载的安装脚本）")
        ctx.log("⚠ 正在执行远程安装脚本，请确认来源可信")
        shell.run(SCRIPT_INSTALLS[ctx.sid], log=ctx.log, shell=False)
        return {"method": "native", "unit_name": "ollama.service", "install_path": "",
                "library_only": False}

    if kind == "git":
        repo = spec.get("repo")
        if not repo:
            raise InstallError("缺少仓库地址")
        shell.ensure_dir(settings.apps_dir)
        if (app_dir / ".git").exists():
            ctx.log("仓库已存在，执行 git pull")
            _git_pull(ctx, app_dir)
        else:
            _clone_with_fallback(ctx, repo, app_dir)
        ctx.venv_dir = _ensure_venv(ctx)
        req = app_dir / "requirements.txt"
        if req.exists():
            _pip_install(ctx, ["-r", str(req)], torch_rocm=True)
        else:
            ctx.log("未发现 requirements.txt，跳过依赖安装")

    elif kind == "pip":
        pkg = spec.get("package", ctx.sid)
        ctx.venv_dir = _ensure_venv(ctx)
        _pip_install(ctx, pkg.split(), torch_rocm="torch" in pkg)
    else:
        raise InstallError(f"未知安装类型: {kind}")

    unit = ""
    if ctx.venv_dir:
        unit = _install_unit(ctx, app_dir if kind == "git" else ctx.venv_dir, ctx.venv_dir)

    return {
        "method": "native",
        "unit_name": unit,
        "install_path": str(app_dir) if kind == "git" else str(ctx.venv_dir),
        "library_only": ctx.sid in LIBRARY_ONLY,
    }


def install_docker(ctx: Ctx) -> dict:
    if not docker_available():
        raise InstallError("未检测到 docker，请先在内置「Docker 环境」页安装并配置加速器")
    spec = ctx.service.get("install", {}).get("docker", {})
    image = spec.get("image")
    if not image:
        raise InstallError("该服务未提供 Docker 镜像")
    args = spec.get("args", [])
    name = f"aipanel-{ctx.sid}"

    # 未配置加速器时先测速并写入最优项，否则 docker run 会直连 Hub 超时
    _ensure_docker_mirror(ctx)

    shell.run(["docker", "rm", "-f", name], log=ctx.log, check=False)
    cmd = ["docker", "run", "-d", "--name", name, "--restart", "unless-stopped", *args, image]
    shell.run(cmd, log=ctx.log)
    ctx.log(f"容器 {name} 已启动")
    return {"method": "docker", "unit_name": "", "install_path": "", "container_name": name,
            "library_only": False}


GIT_CLONE_TIMEOUT = 90
GIT_PULL_TIMEOUT = 30


def _git_pull(ctx: Ctx, app_dir: Path) -> None:
    """限时拉取。超时不视为失败——沿用现有代码继续安装，避免任务无声挂起。"""
    try:
        r = subprocess.run(
            ["git", "-C", str(app_dir), "pull", "--ff-only"],
            capture_output=True, text=True, timeout=GIT_PULL_TIMEOUT,
        )
        tail = (r.stdout or r.stderr or "").strip().splitlines()[-2:]
        for line in tail:
            ctx.log(line)
        if r.returncode != 0:
            ctx.log(f"git pull 返回 {r.returncode}，继续使用现有代码")
    except subprocess.TimeoutExpired:
        ctx.log(f"git pull 超过 {GIT_PULL_TIMEOUT}s 未完成，跳过更新继续安装")
    except Exception as e:
        ctx.log(f"git pull 异常（{type(e).__name__}），继续使用现有代码")


def _clone_once(url: str, dest: Path, timeout: int, log) -> int:
    """单次克隆，带超时。超时视为失败，交由上层切换源。"""
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--progress", url, str(dest)],
            capture_output=True, text=True, timeout=timeout,
        )
        for line in (proc.stderr or "").strip().splitlines()[-4:]:
            log(line)
        return proc.returncode
    except subprocess.TimeoutExpired:
        log(f"克隆超过 {timeout}s 未完成，判定该源不可用")
        return 124
    except Exception as e:
        log(f"克隆异常：{type(e).__name__}: {e}")
        return 1


def _clone_with_fallback(ctx: Ctx, repo: str, app_dir: Path) -> None:
    """按序尝试各 git 源。

    这里不信任测速结果：实测代理站点页面响应很快，但 git 协议实际吞吐可能极低
    （ComfyUI 浅克隆经代理 180s 仅 1.1MB）。因此以「限时克隆是否成功」为唯一判据，
    失败即切换下一个源，避免把一个慢源当成可用源死等。
    """
    tried = []
    for c in sources.git_candidates():
        prefix = c.get("prefix") or ""
        url = f"{prefix}{repo}" if prefix else repo
        ctx.log(f"[源] git 尝试 {c['label']}（{url}）")
        rc = _clone_once(url, app_dir, GIT_CLONE_TIMEOUT, ctx.log)
        if rc == 0:
            ctx.log(f"[源] 克隆成功，使用 {c['label']}")
            return
        tried.append(c["label"])
        shutil.rmtree(app_dir, ignore_errors=True)

    raise InstallError(f"仓库克隆失败，已尝试：{'、'.join(tried)}")


def _ensure_docker_mirror(ctx: Ctx) -> None:
    """确保 daemon.json 至少有一个可用加速器。已配置则不动。"""
    try:
        st = dockerctl.status()
    except Exception as e:
        ctx.log(f"[源] Docker 状态读取失败（{type(e).__name__}），跳过加速器检查")
        return

    if st.get("mirrors"):
        ctx.log(f"[源] 已配置 Docker 加速器 {len(st['mirrors'])} 个，沿用")
        return

    ctx.log("[源] 未配置 Docker 加速器，开始测速选择")
    results = dockerctl.test_mirrors()
    usable = [r["url"] for r in results if r["ok"]][:2]
    if not usable:
        ctx.log("[源] 无可用加速器，将直连 Docker Hub（可能很慢）")
        return
    try:
        dockerctl.apply_mirrors(usable, ctx.log)
        ctx.log(f"[源] 已启用加速器：{'、'.join(usable)}")
    except Exception as e:
        ctx.log(f"[源] 加速器写入失败（{type(e).__name__}: {e}），继续直连拉取")


def install(ctx: Ctx, confirm_script: bool = False) -> dict:
    if ctx.method == "docker":
        return install_docker(ctx)
    return install_native(ctx, confirm_script=confirm_script)


# —— 卸载 ——

def uninstall(ctx: Ctx, meta: dict) -> dict:
    method = meta.get("method", "native")
    if method == "docker":
        name = meta.get("container_name") or f"aipanel-{ctx.sid}"
        if docker_available():
            shell.run(["docker", "rm", "-f", name], log=ctx.log, check=False)
            ctx.log(f"已移除容器 {name}（镜像保留，可用 docker rmi 清理）")
        return {"removed": [name]}

    removed: list[str] = []
    unit = meta.get("unit_name")
    if unit:
        systemd.remove_unit(unit, ctx.log)
        removed.append(unit)

    for p in (settings.apps_dir / ctx.sid, settings.venvs_dir / ctx.sid):
        if p.exists():
            target = _guard_path(p)
            shell.run(["rm", "-rf", str(target)], log=ctx.log)
            removed.append(str(target))
    return {"removed": removed}
