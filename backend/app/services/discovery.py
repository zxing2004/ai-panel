"""存量服务发现与纳管。

四路扫描：systemd 单元 / 裸进程 / Docker 容器 / 监听端口。
按特征库匹配到目录服务，未匹配的也保留为候选，允许人工判断。

纳管两种模式：
- external：仅登记，面板可看状态与跳转，不做启停（适用于不想改动现有部署的场景）
- systemd：据现有命令行生成单元，停止原进程后由 systemd 接管（会短暂中断服务）
"""
from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import Optional

import psutil
from sqlalchemy.orm import Session

from ..core.config import settings
from ..models.installed import InstalledService
from . import dockerctl, shell, systemd

# 特征库：关键词命中即视为候选。越具体的词放前面。
KEYWORDS: dict[str, list[str]] = {
    "ollama": ["ollama"],
    "open-webui": ["open-webui", "open_webui", "openwebui"],
    "comfyui-sdxl": ["comfyui"],
    "agent-lite": ["dify", "langgraph"],
    "agent-local": ["openhands"],
    "agent-rag": ["qdrant"],
    "agent-coder": ["openhands-sandbox", "code-server"],
    "whisper": ["whisper"],
    "kokoro-tts": ["kokoro"],
    "musicgen": ["musicgen"],
    "ltx-video": ["ltx-video", "ltx_video"],
    "ace-step": ["ace-step", "ace_step"],
    "sd-webui": ["stable-diffusion-webui", "launch.py", "webui.sh"],
    "wan-video": ["wan2", "wan-video"],
}

PORT_HINT: dict[int, str] = {
    11434: "ollama", 8080: "open-webui", 8188: "comfyui-sdxl",
    7860: "sd-webui", 3000: "agent-coder", 6333: "agent-rag", 5001: "agent-lite",
}

# 明确排除的系统进程，避免把基础服务当候选
IGNORE_KEYWORDS = [
    "systemd", "dbus", "ssh", "cron", "polkit", "udev", "journald",
    "aipanel", "uvicorn app.main", "networkd", "resolved", "snapd",
    "containerd", "dockerd", "rsyslog", "agetty", "multipathd",
    "fwupd", "ModemManager", "thermald", "udisksd", "upowerd",
    "unattended-upgrade", "packagekit", "irqbalance", "accounts-daemon",
]

# 未精确匹配时，仍可能属于 AI 负载的线索。命中才保留为「未匹配候选」，
# 否则系统守护进程会淹没结果。
AI_HINTS = ["python", "conda", "venv", "torch", "cuda", "rocm", "hip",
            "model", "llm", "diffus", "gradio", "vllm", "llama", "whisper"]


# 目录名与目录服务 id 的别名映射。历史上手工部署的目录名常与 id 不一致
# （例如 Open WebUI 的虚拟环境叫 webui），只按 id 查找会漏掉。
ALIASES: dict[str, list[str]] = {
    "open-webui": ["webui", "open_webui", "openwebui"],
    "comfyui-sdxl": ["comfyui", "ComfyUI"],
    "comfyui-flux": ["comfyui", "ComfyUI"],
    "llama-server": ["llama.cpp", "llama_cpp", "llamacpp"],
    "nginx-proxy-manager": ["nginx-proxy-manager", "npm"],
    "gpt-sovits": ["gpt-sovits", "GPT-SoVITS"],
    "kokoro-tts": ["kokoro"],
    "ltx-video": ["ltx-video", "ltx_video"],
    "wan-video": ["wan2.1", "Wan2.1"],
    "sd-webui": ["stable-diffusion-webui", "sd-webui"],
}


def install_markers(sid: str) -> dict:
    """返回该服务的「已安装痕迹」清单。任一存在即视为已安装。"""
    names = [sid] + ALIASES.get(sid, [])
    venvs, apps, units = [], [], []
    for n in names:
        venvs.append(settings.venvs_dir / n)
        apps.append(settings.apps_dir / n)
    units.append(systemd.unit_name(sid))
    units.append(f"{sid}.service")
    return {"venvs": venvs, "apps": apps, "units": units}


def marker_hits(sid: str) -> list[str]:
    """实际命中的安装痕迹（人类可读）。"""
    m = install_markers(sid)
    hits: list[str] = []
    for p in m["venvs"]:
        if p.exists():
            hits.append(f"venv:{p}")
            break
    for p in m["apps"]:
        if p.exists():
            hits.append(f"app:{p}")
            break
    for u in m["units"]:
        if Path(f"/etc/systemd/system/{u}").exists() or Path(f"/lib/systemd/system/{u}").exists():
            hits.append(f"unit:{u}")
            break
    return hits


def _scan_installed(services: list, found_ids: set, registered: set) -> list[dict]:
    """补充「已安装但未运行」的候选。

    这一步是整套发现能力的关键补丁：仅扫运行态会漏掉大量
    「装过、配过、但当前没起」的服务，而它们恰恰最需要被纳管。
    """
    items = []
    claimed: set[str] = set()   # 同一安装目录只能归属一个服务
    # 已在运行的服务先占位，避免其同目录的变体被重复认定为「已安装」
    for s in services:
        if s["id"] in found_ids:
            claimed |= {h.split(":", 1)[1] for h in marker_hits(s["id"])
                        if h.split(":", 1)[0] in ("venv", "app")}

    for s in services:
        sid = s["id"]
        if sid in found_ids:
            continue
        hits = marker_hits(sid)
        if not hits:
            continue

        # ComfyUI 系多个变体共用同一应用目录，若不去重会一次性冒出 4 个
        # 「已安装」条目，全部指向同一个目录，反而制造噪声。
        paths = {h.split(":", 1)[1] for h in hits
                 if h.split(":", 1)[0] in ("venv", "app")}
        if paths & claimed:
            continue
        claimed |= paths

        items.append({
            "source": "installed",
            "service_id": sid,
            "confidence": "medium",
            "unit": next((h.split(":", 1)[1] for h in hits if h.startswith("unit:")), ""),
            "pid": 0,
            "port": int(s.get("port") or 0),
            "cmdline": "；".join(hits),
            "label": s.get("name", sid),
            "state": "stopped",
            "registered": sid in registered,
            "adoptable": sid not in registered,
            "suggest": "adopt_external",
        })
    return items


def _match(text: str) -> tuple[str, str]:
    """返回 (service_id, confidence)。"""
    low = text.lower()
    for sid, words in KEYWORDS.items():
        for w in words:
            if w in low:
                return sid, "high"
    return "", "low"


def _port_of(pid: int) -> Optional[int]:
    try:
        p = psutil.Process(pid)
        for c in p.net_connections(kind="inet"):
            if c.status == psutil.CONN_LISTEN and c.laddr:
                return c.laddr.port
    except (psutil.NoSuchProcess, psutil.AccessDenied, PermissionError):
        pass
    return None


def scan(services: list, registered: set[str]) -> list[dict]:
    candidates: dict[str, dict] = {}

    def add(key: str, item: dict) -> None:
        if key in candidates:
            # 已有条目时保留信息更全的那个
            if len(item.get("cmdline", "")) > len(candidates[key].get("cmdline", "")):
                candidates[key]["cmdline"] = item["cmdline"]
            return
        candidates[key] = item

    # 1. systemd 单元
    out = shell.capture(["systemctl", "list-units", "--type=service",
                      "--state=running", "--no-legend", "--plain"]) or ""
    for line in out.strip().splitlines():
        parts = line.split()
        if not parts:
            continue
        unit = parts[0]
        if any(k in unit.lower() for k in IGNORE_KEYWORDS):
            continue
        execstart = shell.capture(["systemctl", "show", "-p", "ExecStart", "--value", unit]) or ""
        text = f"{unit} {execstart}"
        sid, conf = _match(text)
        if not sid:
            # 未匹配的单元仅在命令行含 AI 线索时保留，否则视为系统服务噪声
            if not any(h in execstart.lower() for h in AI_HINTS):
                continue
        add(f"unit:{unit}", {
            "source": "systemd", "service_id": sid, "confidence": conf,
            "unit": unit, "pid": 0, "port": 0,
            "cmdline": execstart.strip()[:300],
            "label": unit,
        })

    # 2. 裸进程
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
            if not cmd:
                continue
            if any(k in cmd.lower() for k in IGNORE_KEYWORDS):
                continue

            # 仅凭 argv 往往不够：常见启动方式为 `python main.py`，
            # 目录信息只存在于 cwd / exe 中，需一并纳入匹配。
            extra = ""
            try:
                p = psutil.Process(proc.info["pid"])
                extra = f"{p.cwd()} {p.exe()}"
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass

            port = _port_of(proc.info["pid"]) or 0
            sid, conf = _match(f"{cmd} {extra}")
            if not sid and port in PORT_HINT:
                sid, conf = PORT_HINT[port], "medium"
            if not sid:
                continue

            add(f"proc:{proc.info['pid']}", {
                "source": "process", "service_id": sid, "confidence": conf,
                "unit": "", "pid": proc.info["pid"], "port": port,
                "cmdline": cmd[:300],
                "label": proc.info.get("name") or f"pid {proc.info['pid']}",
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    # 3. Docker 容器
    for c in dockerctl.list_containers():
        text = f"{c['name']} {c['image']}"
        if "aipanel" in text.lower():
            continue
        sid, conf = _match(text)
        if not sid:
            continue
        port = 0
        for seg in c.get("ports", "").split(","):
            seg = seg.strip()
            if "->" in seg:
                try:
                    port = int(seg.split("->")[0].rsplit(":", 1)[-1])
                    break
                except ValueError:
                    continue
        add(f"docker:{c['name']}", {
            "source": "docker", "service_id": sid, "confidence": conf,
            "unit": "", "pid": 0, "port": port,
            "cmdline": c["image"], "container": c["name"],
            "label": c["name"], "status": c["status"],
        })

    # 4. 监听端口补充（进程无权限读取时的兜底）
    try:
        for conn in psutil.net_connections(kind="inet"):
            if conn.status != psutil.CONN_LISTEN or not conn.laddr:
                continue
            port = conn.laddr.port
            sid = PORT_HINT.get(port, "")
            if not sid:
                continue
            add(f"port:{port}", {
                "source": "port", "service_id": sid,
                "confidence": "medium", "unit": "", "pid": conn.pid or 0,
                "port": port, "cmdline": "", "label": f":{port}",
            })
    except (psutil.AccessDenied, PermissionError):
        pass

    # 归一：同 service_id 只保留置信度最高的一个
    best: dict[str, dict] = {}
    order = {"high": 3, "medium": 2, "low": 1}
    for item in candidates.values():
        item["state"] = "running"
        item["registered"] = item["service_id"] in registered if item["service_id"] else False
        item["adoptable"] = bool(item["service_id"]) and not item["registered"]
        item["suggest"] = ("convert_systemd" if item["source"] == "process" and item["pid"]
                           else "adopt_external")
        sid = item["service_id"] or item["label"]
        prev = best.get(sid)
        if not prev or order[item["confidence"]] > order[prev["confidence"]]:
            best[sid] = item

    # 追加「已安装但未运行」候选：仅扫运行态会漏掉装过却没启动的服务
    extra = _scan_installed(services, set(best.keys()), registered)
    for item in extra:
        best[item["service_id"]] = item

    return sorted(best.values(),
                  key=lambda x: (-order[x["confidence"]], x["service_id"] or "zzz"))


def adopt(db: Session, service: dict, item: dict, mode: str = "external") -> dict:
    """把已存在的服务登记进面板。

    mode=external 仅登记；mode=systemd 生成单元并接管（会终止原进程）。
    """
    sid = service["id"]
    if db.query(InstalledService).filter_by(service_id=sid).first():
        raise ValueError("该服务已纳管")

    if mode == "external":
        rec = InstalledService(
            service_id=sid, method="external",
            install_path=item.get("cmdline", "")[:400],
            unit_name=item.get("unit", ""),
            container_name=item.get("container", ""),
            port=int(item.get("port") or service.get("port") or 0),
            enabled="false",
        )
        db.add(rec)
        db.commit()
        return {"adopted": True, "mode": "external", "service_id": sid}

    if mode != "systemd":
        raise ValueError(f"不支持的纳管方式 {mode}")

    if mode == "systemd" and item.get("source") == "installed":
        # 已安装但未运行：没有现成进程可抄命令行，改用目录服务登记的启动规格重建单元。
        # 这是把「装过就废」的残余安装救回为可管理服务的关键路径。
        from .installer import START_SPEC

        spec = START_SPEC.get(sid)
        if not spec:
            raise ValueError("该服务缺少启动规格，请先以「仅登记」方式接入，或手动启动")

        hits = marker_hits(sid)
        venv = next((h.split(":", 1)[1] for h in hits if h.startswith("venv:")), "")
        app = next((h.split(":", 1)[1] for h in hits if h.startswith("app:")), "")
        if not venv:
            raise ValueError("未找到该服务的虚拟环境，无法生成启动命令")

        port = int(item.get("port") or service.get("port") or 0)
        mapping = {"venv": venv, "app": app or venv, "port": str(port),
                   "root": str(settings.install_root)}
        argv = [a.format(**mapping) for a in spec["argv"]]
        env = {k: v.format(**mapping) for k, v in spec.get("env", {}).items()}
        workdir = app or venv

        name = systemd.unit_name(sid)
        content = systemd.render({**service, "run_as": "root"},
                                 " ".join(shlex.quote(a) for a in argv), workdir, env)
        systemd.write_unit(name, content, lambda m: None)
        systemd.daemon_reload(lambda m: None)
        systemd.enable(name, lambda m: None)
        systemd.start(name, lambda m: None)

        db.merge(InstalledService(
            service_id=sid, method="native", install_path=workdir,
            unit_name=name, port=port, enabled="true",
        ))
        db.commit()
        return {"adopted": True, "mode": "systemd", "service_id": sid,
                "unit": name, "started": True}

    if item.get("source") not in ("process", "port") or not item.get("pid"):
        raise ValueError("仅裸进程或已安装未运行的服务可转为 systemd 托管")

    cmdline = item.get("cmdline", "")
    argv = shlex.split(cmdline) if cmdline else []
    if not argv:
        raise ValueError("无法解析该进程的命令行")

    # 进程的工作目录与真实可执行文件只能从 /proc 取，
    # 直接用 argv 会得到相对路径，单元启动必然失败。
    try:
        proc = psutil.Process(item["pid"])
        workdir = proc.cwd()
        exe = proc.exe()
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError) as e:
        raise ValueError(f"无法读取进程信息：{e}")

    # argv[0] 若是绝对路径且在，则必须原样保留：venv 的 python 通常是符号链接，
    # 用 psutil.exe() 会被解析成系统 python，导致虚拟环境内的依赖全部丢失。
    first = argv[0]
    if not os.path.isabs(first) or not os.path.exists(first):
        first = exe or first
    argv[0] = first
    for idx in range(1, len(argv)):
        arg = argv[idx]
        if not arg.startswith("/") and (arg.endswith(".py") or "/" in arg):
            argv[idx] = os.path.join(workdir, arg)

    service = dict(service)
    service["run_as"] = "root"
    name = systemd.unit_name(sid)
    content = systemd.render(service, " ".join(shlex.quote(a) for a in argv),
                             workdir, {})
    systemd.write_unit(name, content, lambda m: None)
    systemd.daemon_reload(lambda m: None)
    systemd.enable(name, lambda m: None)

    # 终止原进程，交由 systemd 拉起
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except (psutil.NoSuchProcess, psutil.TimeoutExpired, psutil.AccessDenied):
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    systemd.start(name, lambda m: None)

    rec = InstalledService(
        service_id=sid, method="native", install_path=workdir,
        unit_name=name, port=int(item.get("port") or service.get("port") or 0),
        enabled="true",
    )
    db.add(rec)
    db.commit()
    return {"adopted": True, "mode": "systemd", "service_id": sid, "unit": name}
