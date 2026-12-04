"""运行环境调优：面向 AI 负载的内核与硬件参数。

调优项分三类
-----------
1. 内核参数（sysctl）：可持久化到 /etc/sysctl.d/，重启保留。
2. 硬件运行态（CPU governor / AMD GPU 性能级别）：立即生效但不持久，重启后回默认。
3. 文件描述符与内存映射上限：影响大模型加载与并发下载。

所有写入均需 root。面板非 root 运行时，这些接口会明确失败而不是静默降级。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

SYSCTL_DIR = Path("/etc/sysctl.d")
SYSCTL_FILE = SYSCTL_DIR / "99-aipanel-tuning.conf"
STATE_FILE = Path("/var/lib/aipanel/tuning-baseline.json")


def _read_file(path: str) -> Optional[str]:
    try:
        return Path(path).read_text().strip()
    except (FileNotFoundError, PermissionError, OSError):
        return None


def _write_file(path: str, value: str) -> tuple[bool, str]:
    try:
        Path(path).write_text(value)
        return True, "ok"
    except PermissionError:
        return False, "权限不足（需要 root）"
    except OSError as e:
        return False, str(e)


def _sysctl_get(key: str) -> Optional[str]:
    path = "/proc/sys/" + key.replace(".", "/")
    return _read_file(path)


def _sysctl_set(key: str, value: str) -> tuple[bool, str]:
    path = "/proc/sys/" + key.replace(".", "/")
    return _write_file(path, value + "\n")


def _cpu_governor() -> Optional[str]:
    out = _read_file("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    return out


def _set_cpu_governor(value: str) -> tuple[bool, str]:
    """对所有 policy 设置调速器。"""
    policies = sorted(Path("/sys/devices/system/cpu").glob("cpu*/cpufreq/scaling_governor"))
    if not policies:
        return False, "未找到 cpufreq 接口（可能是虚拟机或驱动不支持）"
    avail = _read_file(str(policies[0].parent / "scaling_available_governors")) or ""
    if value not in avail.split():
        return False, f"不支持的调速器 {value}，可用：{avail}"
    errs = []
    for p in policies:
        ok, msg = _write_file(str(p), value)
        if not ok:
            errs.append(msg)
    return (not errs), (errs[0] if errs else f"已设置 {len(policies)} 个 CPU")


def _thp() -> Optional[str]:
    raw = _read_file("/sys/kernel/mm/transparent_hugepage/enabled")
    if not raw:
        return None
    m = re.search(r"\[(\w+)\]", raw)
    return m.group(1) if m else raw


def _set_thp(value: str) -> tuple[bool, str]:
    return _write_file("/sys/kernel/mm/transparent_hugepage/enabled", value)


def _gpu_perf() -> dict:
    """读取 AMD GPU 性能级别与当前频率。"""
    info: dict[str, Any] = {"level": None, "gfx_clock": None, "available": False}
    try:
        out = subprocess.run(["rocm-smi", "--showperflevel"], capture_output=True,
                             text=True, timeout=8).stdout
        m = re.search(r"Performance Level:\s*(\w+)", out or "")
        if m:
            info["level"] = m.group(1).lower()
            info["available"] = True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    try:
        out = subprocess.run(["rocm-smi", "--showclocks"], capture_output=True,
                             text=True, timeout=8).stdout
        m = re.search(r"sclk\s*:\s*(\d+)Mhz", out or "", re.I)
        if m:
            info["gfx_clock"] = int(m.group(1))
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return info


def _set_gpu_perf(level: str) -> tuple[bool, str]:
    try:
        r = subprocess.run(["rocm-smi", f"--setperflevel={level}"],
                           capture_output=True, text=True, timeout=15)
        ok = r.returncode == 0
        return ok, (r.stdout or r.stderr).strip()[:200] or ("ok" if ok else "未知错误")
    except FileNotFoundError:
        return False, "rocm-smi 未安装"
    except subprocess.TimeoutExpired:
        return False, "设置超时"


# —— 调优项定义 ——
# kind: sysctl | governor | thp | gpu   persist: 是否重启后保留
ITEMS: dict[str, dict] = {
    "vm.swappiness": {
        "label": "内存换出倾向", "kind": "sysctl", "persist": True,
        "why": "AI 推理常驻内存，换出会导致首 token 延迟骤增。默认 60 偏高。",
        "recommend": "10", "risk": "低",
        "direction": "lower_better",
    },
    "vm.max_map_count": {
        "label": "内存映射区上限", "kind": "sysctl", "persist": True,
        "why": "加载大模型权重时映射区数量巨大，默认 65530 常触发 mmap 失败。",
        "recommend": "1048576", "risk": "低",
        "direction": "higher_better",
    },
    "vm.overcommit_memory": {
        "label": "内存超额分配策略", "kind": "sysctl", "persist": True,
        "why": "设为 1 允许模型预留大于当前可用量的虚拟内存，避免 mmap 阶段被拒。",
        "recommend": "1", "risk": "中",
        "direction": "target",
    },
    "fs.file-max": {
        "label": "系统级文件句柄上限", "kind": "sysctl", "persist": True,
        "why": "多服务并发下载与日志写入会消耗大量句柄。",
        "recommend": "2097152", "risk": "低",
        "direction": "higher_better",
    },
    "fs.inotify.max_user_watches": {
        "label": "文件监视上限", "kind": "sysctl", "persist": True,
        "why": "ComfyUI 等工具会监视模型目录，上限过低会报 inotify 错误。",
        "recommend": "524288", "risk": "低",
        "direction": "higher_better",
    },
    "net.core.rmem_max": {
        "label": "网络接收缓冲上限", "kind": "sysctl", "persist": True,
        "why": "模型下载吞吐受此限制，高带宽链路下提升明显。",
        "recommend": "134217728", "risk": "低",
        "direction": "higher_better",
    },
    "net.core.wmem_max": {
        "label": "网络发送缓冲上限", "kind": "sysctl", "persist": True,
        "why": "同上，影响上行与 API 响应。",
        "recommend": "134217728", "risk": "低",
        "direction": "higher_better",
    },
    "cpu.governor": {
        "label": "CPU 调速器", "kind": "governor", "persist": False,
        "why": "performance 恒定高频，降低推理抖动；代价是功耗与温度上升。",
        "recommend": "performance", "risk": "中",
        "direction": "target",
    },
    "mm.thp": {
        "label": "透明大页策略", "kind": "thp", "persist": False,
        "why": "madvise 由程序自行决定，always 可能引入分配抖动。",
        "recommend": "madvise", "risk": "低",
        "direction": "target",
    },
    "gpu.perflevel": {
        "label": "AMD GPU 性能级别", "kind": "gpu", "persist": False,
        "why": "high 锁定高性能档位，减少频率爬升延迟；auto 更省电。",
        "recommend": "high", "risk": "中",
        "direction": "target",
    },
}

PROFILES: dict[str, dict] = {
    "inference": {
        "label": "推理优先",
        "desc": "低延迟、稳定吞吐。适合 LLM 对话、Agent 常驻。",
        "items": {
            "vm.swappiness": "10",
            "vm.max_map_count": "1048576",
            "fs.inotify.max_user_watches": "524288",
            "cpu.governor": "performance",
            "mm.thp": "madvise",
        },
    },
    "generation": {
        "label": "生成优先",
        "desc": "压制换出、放宽映射，最大化显存与批处理效率。适合出图/视频/音乐。",
        "items": {
            "vm.swappiness": "10",
            "vm.max_map_count": "1048576",
            "vm.overcommit_memory": "1",
            "fs.file-max": "2097152",
            "gpu.perflevel": "high",
        },
    },
    "throughput": {
        "label": "下载优先",
        "desc": "放宽网络缓冲与句柄上限，适合批量拉取模型权重。",
        "items": {
            "net.core.rmem_max": "134217728",
            "net.core.wmem_max": "134217728",
            "fs.file-max": "2097152",
            "vm.max_map_count": "1048576",
        },
    },
}


def _read_item(item_id: str) -> dict:
    spec = ITEMS[item_id]
    kind = spec["kind"]
    if kind == "sysctl":
        cur = _sysctl_get(item_id)
    elif kind == "governor":
        cur = _cpu_governor()
    elif kind == "thp":
        cur = _thp()
    elif kind == "gpu":
        g = _gpu_perf()
        cur = g.get("level")
        return {**spec, "id": item_id, "current": cur,
                "satisfied": _satisfied(item_id, cur, spec.get("recommend", "")),
                "gfx_clock": g.get("gfx_clock"), "available": g.get("available")}
    else:
        cur = None
    return {**spec, "id": item_id, "current": cur,
            "satisfied": _satisfied(item_id, cur, spec.get("recommend", ""))}


def inspect() -> dict:
    items = [_read_item(i) for i in ITEMS]
    gpu = _gpu_perf()
    return {
        "is_root": os.geteuid() == 0,
        "items": items,
        "gpu": gpu,
        "profiles": [{"id": k, **v} for k, v in PROFILES.items()],
        "sysctl_conf": str(SYSCTL_FILE),
        "sysctl_conf_exists": SYSCTL_FILE.exists(),
    }


def _satisfied(item_id: str, current, recommend: str) -> bool:
    """判断当前值是否已达到或优于推荐值。

    必要性：部分内核参数的默认值可能已优于"推荐值"（例如 fs.file-max 默认接近
    无符号长整型上限）。若不比较方向就写入，会把系统调到更差的状态。
    """
    if current is None:
        return False
    direction = ITEMS.get(item_id, {}).get("direction", "target")
    try:
        cur_i, rec_i = int(current), int(recommend)
    except (TypeError, ValueError):
        return str(current).strip() == str(recommend).strip()

    if direction == "higher_better":
        return cur_i >= rec_i
    if direction == "lower_better":
        return cur_i <= rec_i
    return cur_i == rec_i


def _apply_one(item_id: str, value: str) -> dict:
    spec = ITEMS.get(item_id)
    if not spec:
        return {"id": item_id, "ok": False, "detail": "未知调优项"}

    current = _read_item(item_id).get("current")
    if _satisfied(item_id, current, value):
        return {"id": item_id, "label": spec["label"], "value": value,
                "ok": True, "skipped": True, "persist": spec["persist"],
                "detail": f"当前值 {current} 已达标，未修改"}

    kind = spec["kind"]
    if kind == "sysctl":
        ok, detail = _sysctl_set(item_id, value)
    elif kind == "governor":
        ok, detail = _set_cpu_governor(value)
    elif kind == "thp":
        ok, detail = _set_thp(value)
    elif kind == "gpu":
        ok, detail = _set_gpu_perf(value)
    else:
        ok, detail = False, "未实现"
    return {"id": item_id, "label": spec["label"], "value": value,
            "ok": ok, "skipped": False, "persist": spec["persist"], "detail": detail}


def apply(profile: Optional[str] = None,
          items: Optional[dict] = None) -> dict:
    """应用调优。profile 与 items 二选一，items 优先（用于单项精细调整）。"""
    if os.geteuid() != 0:
        raise PermissionError(
            "调优需要 root 权限。请以 root 运行面板（systemd 单元 User=root）"
        )

    targets: dict[str, str] = {}
    if items:
        targets = dict(items)
    elif profile:
        if profile not in PROFILES:
            raise ValueError(f"未知预设 {profile}")
        targets = dict(PROFILES[profile]["items"])
    else:
        raise ValueError("需指定 profile 或 items")

    before = {i: _read_item(i)["current"] for i in targets}
    results = [_apply_one(i, v) for i, v in targets.items()]
    after = {i: _read_item(i)["current"] for i in targets}

    # 仅持久化"实际写入且成功"的项；已达标而被跳过的项不写入，
    # 否则重启时会把用户的更优默认值覆盖成我们的推荐值。
    to_persist = {
        r["id"]: r["value"] for r in results
        if r["ok"] and not r.get("skipped") and ITEMS.get(r["id"], {}).get("persist")
    }
    persisted = _persist(to_persist)

    return {
        "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "profile": profile,
        "results": results,
        "before": before,
        "after": after,
        "persisted": persisted,
        "skipped": [r["id"] for r in results if r.get("skipped")],
        "non_persistent": [k for k in targets
                           if not ITEMS.get(k, {}).get("persist")],
        "ok": all(r["ok"] for r in results),
    }


def _persist(sysctls: dict) -> dict:
    """写入 /etc/sysctl.d/99-aipanel-tuning.conf，与已有条目合并。"""
    if not sysctls:
        return {"written": False, "detail": "无可持久化项"}

    existing: dict[str, str] = {}
    if SYSCTL_FILE.exists():
        for line in SYSCTL_FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()

    existing.update({k: str(v) for k, v in sysctls.items()})
    body = ["# 由 AI 服务面板生成，请勿手工编辑", "# 生成时间："
            + datetime.now().strftime("%Y-%m-%d %H:%M:%S")]
    body += [f"{k} = {v}" for k, v in sorted(existing.items())]
    content = "\n".join(body) + "\n"

    try:
        SYSCTL_DIR.mkdir(parents=True, exist_ok=True)
        SYSCTL_FILE.write_text(content)
        return {"written": True, "path": str(SYSCTL_FILE), "detail": "重启后保留"}
    except (PermissionError, OSError) as e:
        return {"written": False, "detail": f"写入失败：{e}"}
