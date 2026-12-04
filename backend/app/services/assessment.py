"""资源评估引擎：根据当前资源判定可安装性、压力等级与推荐组合。

判定模型（三层）
----------------
1. structural（结构可行性）：服务峰值 vs 整机安全容量。越界 = 永远装不上 → blocked。
2. coexist（与常驻共存）：服务峰值 vs (容量 - 常驻基线)。常驻型服务必须满足。
3. immediate（当前立即可运行）：服务峰值 vs (容量 - 实测占用)。不满足 = 需先释放，标记 requires_release。

压力指数取各资源占用比的 max，而非加权平均——任一资源耗尽都会导致失败。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from . import metrics

# 安全余量
SAFETY_VRAM = 0.92
SAFETY_RAM = 0.85
SAFETY_DISK = 0.90

LEVEL_TABLE = [
    (0.15, "L0", "极轻"),
    (0.35, "L1", "轻载"),
    (0.60, "L2", "中载"),
    (0.85, "L3", "重载"),
    (float("inf"), "L4", "临界"),
]

VERDICT_LABEL = {
    "installed": "已安装运行中",
    "recommended": "推荐安装",
    "feasible": "可以运行",
    "blocked": "不可行",
}


@dataclass
class ServiceAssessment:
    service_id: str
    name: str
    category: str
    service_class: str
    description: str
    state: str
    intrinsic_level: str
    intrinsic_label: str
    intrinsic_ratio: float
    contextual_level: str
    contextual_label: str
    contextual_ratio: float
    binding_resource: str
    verdict: str
    verdict_label: str
    requires_release: bool
    release_gb: float
    blockers: list
    warnings: list
    profile: dict
    pressure: dict
    port: int
    web_path: str
    perf: Optional[dict] = None
    notes: str = ""


def _level(ratio: float) -> tuple[str, str]:
    for upper, code, label in LEVEL_TABLE:
        if ratio <= upper:
            return code, label
    return "L4", "临界"


class Catalog:
    def __init__(self, path: Path):
        self.path = path
        self._data: Optional[dict] = None
        self._mtime: float = 0.0

    def load(self) -> dict:
        mtime = self.path.stat().st_mtime if self.path.exists() else 0.0
        if self._data is None or mtime != self._mtime:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
            self._mtime = mtime
        return self._data

    def services(self) -> list:
        return self.load().get("services", [])

    def get(self, service_id: str) -> Optional[dict]:
        for s in self.services():
            if s["id"] == service_id:
                return s
        return None


def runtime_state(service: dict) -> str:
    """running / absent。"""
    port = service.get("port", 0)
    if port and metrics.port_listening(port):
        return "running"
    unit = service.get("systemd_unit") or f"{service['id']}.service"
    if metrics.systemd_active(unit):
        return "running"
    return "absent"


def compute_baseline(services: list, states: dict) -> dict:
    """常驻服务基线，处理 depends_on 的显存重叠（复用同一 LLM 不重复计数）。"""
    running = [s for s in services
               if s.get("class") == "resident" and states.get(s["id"]) == "running"]
    by_id = {s["id"]: s for s in running}

    total_vram = 0.0
    contributions = {}
    for s in running:
        vram = float(s["resources"].get("vram_peak_gb", 0))
        overlap = sum(
            float(by_id[d]["resources"].get("vram_peak_gb", 0))
            for d in (s.get("depends_on") or []) if d in by_id
        )
        contrib = max(0.0, vram - overlap) if overlap else vram
        contributions[s["id"]] = contrib
        total_vram += contrib

    return {
        "resident_running": [s["id"] for s in running],
        "vram_gb": round(total_vram, 2),
        "ram_gb": round(sum(float(s["resources"].get("ram_gb", 0))
                            for s in running), 2),
        "contributions": {k: round(v, 2) for k, v in contributions.items()},
    }


def assess(service: dict, snap: metrics.ResourceSnapshot, baseline: dict,
           states: dict, services_by_id: dict) -> ServiceAssessment:
    prof = service["resources"]
    peak_vram = float(prof.get("vram_peak_gb", 0))
    need_ram = float(prof.get("ram_gb", 0))
    need_disk = float(prof.get("disk_gb", 0))
    need_cpu = int(prof.get("cpu_cores", 1))
    cls = service["class"]
    state = states.get(service["id"], "absent")
    is_running = state == "running"

    cap_vram = snap.gpu.vram_total_gb * SAFETY_VRAM if snap.gpu.vram_total_gb else 0.0
    cap_ram = snap.ram_total_gb * SAFETY_RAM
    head_ram = snap.ram_available_gb * 0.95
    head_disk = snap.disk_free_gb * SAFETY_DISK

    # 常驻型若复用已运行的依赖（如 Agent 复用 ollama），显存增量按差值计
    overlap = 0.0
    if cls == "resident":
        for d in (service.get("depends_on") or []):
            dep = services_by_id.get(d)
            if dep and states.get(d) == "running":
                overlap += float(dep["resources"].get("vram_peak_gb", 0))
    eff_vram = max(0.0, peak_vram - overlap)

    # 与常驻共存的余量（扣除基线中属于自身的部分）
    own = baseline["contributions"].get(service["id"], 0.0) if is_running else 0.0
    coexist_vram = max(0.0, cap_vram - (baseline["vram_gb"] - own))
    # 当前立即可用余量
    measured = snap.gpu.vram_used_gb if snap.gpu.vram_total_gb else 0.0
    now_vram = max(0.0, cap_vram - measured)

    blockers: list = []
    warnings: list = []
    requires_release = False
    release_gb = 0.0

    if eff_vram > 0:
        if snap.gpu.vram_total_gb <= 0:
            blockers.append("未检测到可用 GPU，该服务需要显存")
        elif is_running:
            pass  # 已在运行，不再判余量
        elif cls == "resident":
            # 常驻必须与现有基线长期共存
            if eff_vram > coexist_vram:
                blockers.append(
                    f"常驻占用 {eff_vram:.1f}G，与现有基线共存后余量仅 {coexist_vram:.1f}G"
                )
        else:
            # 按需服务：结构上只需独占装得下，运行时常驻可让出显存
            if eff_vram > cap_vram:
                blockers.append(f"显存峰值 {eff_vram:.1f}G 超出整机安全容量 {cap_vram:.1f}G")
            elif eff_vram > coexist_vram:
                warnings.append(
                    f"运行前需停止常驻服务：峰值 {eff_vram:.1f}G，"
                    f"与常驻共存余量仅 {coexist_vram:.1f}G"
                )
            if eff_vram > now_vram:
                requires_release = True
                release_gb = round(eff_vram - now_vram, 2)
                if not any("停止常驻" in w for w in warnings):
                    warnings.append(f"当前实测余量 {now_vram:.1f}G 不足，需释放约 {release_gb:.1f}G 显存")

    if need_ram > head_ram:
        blockers.append(f"内存峰值 {need_ram:.1f}G 超出可用 {head_ram:.1f}G")
    if need_disk > head_disk:
        blockers.append(f"磁盘需求 {need_disk:.0f}G 超出安全余量 {head_disk:.0f}G")

    # 未纳管但端口已被占用：说明该端口上有别的实例在跑，安装后会冲突
    if not is_running and service.get("port") and metrics.port_listening(int(service["port"])):
        warnings.append(f"端口 {service['port']} 已被占用（可能是未纳管的同端口服务），安装后会冲突")

    def ratio(need: float, head: float) -> float:
        if need <= 0:
            return 0.0
        return round(need / head, 3) if head > 0 else 9.99

    # 压力指数基准：按需型用整机容量（独占视角），常驻型用共存余量
    denom_vram = cap_vram if cls == "on_demand" else coexist_vram
    p_vram = ratio(eff_vram, denom_vram)
    p_ram = ratio(need_ram, head_ram)
    p_disk = ratio(need_disk, head_disk)
    p_cpu = ratio(need_cpu, snap.cpu_cores)

    contextual_ratio = max(p_vram, p_ram, p_disk, p_cpu)
    binding = max(
        [("vram", p_vram), ("ram", p_ram), ("disk", p_disk), ("cpu", p_cpu)],
        key=lambda x: x[1],
    )[0]

    i_vram = round(eff_vram / cap_vram, 3) if cap_vram else 0.0
    intrinsic_ratio = max(i_vram, round(need_ram / cap_ram, 3),
                          round(need_disk / max(snap.disk_total_gb * SAFETY_DISK, 1e-9), 3),
                          round(need_cpu / snap.cpu_cores, 3))

    if blockers:
        contextual_ratio = 9.99
        contextual_level, contextual_label = "L4", "临界"
        # 已判定不可行时，"需释放显存"无意义，避免给出误导性建议
        requires_release = False
        release_gb = 0.0
    else:
        contextual_level, contextual_label = _level(contextual_ratio)
    intrinsic_level, intrinsic_label = _level(intrinsic_ratio)

    if is_running:
        verdict = "installed"
    elif blockers:
        verdict = "blocked"
    elif contextual_level in ("L0", "L1", "L2"):
        verdict = "recommended"
    elif contextual_level == "L3":
        verdict = "feasible"
    else:
        verdict = "blocked"

    return ServiceAssessment(
        service_id=service["id"], name=service["name"],
        category=service["category"], service_class=cls,
        description=service.get("description", ""), state=state,
        intrinsic_level=intrinsic_level, intrinsic_label=intrinsic_label,
        intrinsic_ratio=intrinsic_ratio,
        contextual_level=contextual_level, contextual_label=contextual_label,
        contextual_ratio=contextual_ratio, binding_resource=binding,
        verdict=verdict, verdict_label=VERDICT_LABEL[verdict],
        requires_release=requires_release, release_gb=release_gb,
        blockers=blockers, warnings=warnings,
        profile={"vram_peak_gb": eff_vram, "vram_peak_raw_gb": peak_vram,
                 "ram_gb": need_ram, "disk_gb": need_disk, "cpu_cores": need_cpu},
        pressure={"vram": p_vram, "ram": p_ram, "disk": p_disk, "cpu": p_cpu},
        port=service.get("port", 0), web_path=service.get("web_path", ""),
        perf=service.get("perf"), notes=service.get("notes", ""),
    )


# 常驻服务中，模型推理类可在生成任务前被停止以腾出显存；界面/存储类不能
EVICTABLE_CATEGORIES = {"llm", "agent"}


def _build_stack(services: list, by_id: dict, cap_vram: float, cap_ram: float,
                 baseline: dict, base_ids: list, label: str,
                 allow_evict: bool) -> dict:
    """按给定常驻基座构造一套方案。

    allow_evict=True 时，按需服务可与常驻模型错峰：运行生成任务前停止 llm/agent，
    此时可用显存 = 容量 - 不可让出的常驻部分（界面、向量库等）。
    """
    prio = {s["id"]: s.get("priority", 0) for s in services}
    cat = {s["id"]: s.get("category", "") for s in services}

    resident = list(baseline["resident_running"])
    used_vram = baseline["vram_gb"]
    used_ram = baseline["ram_gb"]

    for sid in base_ids:
        r = by_id.get(sid)
        if not r or r.verdict == "blocked" or sid in resident:
            continue
        need = r.profile["vram_peak_gb"]
        if used_vram + need <= cap_vram and used_ram + r.profile["ram_gb"] <= cap_ram:
            resident.append(sid)
            used_vram += need
            used_ram += r.profile["ram_gb"]

    evictable = sum(by_id[s].profile["vram_peak_gb"] for s in resident
                    if s in by_id and cat.get(s) in EVICTABLE_CATEGORIES)
    locked = max(0.0, used_vram - evictable)

    # 常驻全在时能跑什么
    head_coexist = max(0.0, cap_vram - used_vram)
    # 允许错峰后能跑什么
    head_evict = max(0.0, cap_vram - locked) if allow_evict else head_coexist

    coexist_list, coexist_peak = [], 0.0
    evict_list, evict_peak = [], 0.0
    for r in sorted(by_id.values(), key=lambda x: -prio.get(x.service_id, 0)):
        if r.service_class != "on_demand" or r.verdict == "blocked":
            continue
        need = r.profile["vram_peak_gb"]
        if need <= head_coexist:
            coexist_list.append(r.service_id)
            coexist_peak = max(coexist_peak, need)
        if need <= head_evict:
            evict_list.append(r.service_id)
            evict_peak = max(evict_peak, need)

    peak_coexist = used_vram + coexist_peak
    peak_evict = locked + evict_peak

    return {
        "id": label,
        "label": {"agent_first": "Agent 优先", "generation_first": "生成优先"}.get(label, label),
        "resident": resident,
        "on_demand_coexist": coexist_list,
        "on_demand_evict": evict_list,
        "resident_vram_gb": round(used_vram, 2),
        "locked_vram_gb": round(locked, 2),
        "peak_coexist_gb": round(peak_coexist, 2),
        "peak_evict_gb": round(peak_evict, 2),
        "margin_coexist_gb": round(cap_vram - peak_coexist, 2),
        "margin_evict_gb": round(cap_vram - peak_evict, 2),
        "allow_evict": allow_evict,
    }


def recommend_stack(services: list, results: list, snap, baseline: dict) -> dict:
    """并列给出两套取向不同的方案，交由用户按用途选择。"""
    cap_vram = snap.gpu.vram_total_gb * SAFETY_VRAM if snap.gpu.vram_total_gb else 0.0
    cap_ram = snap.ram_total_gb * SAFETY_RAM
    by_id = {r.service_id: r for r in results}

    agent_first = _build_stack(
        services, by_id, cap_vram, cap_ram, baseline,
        ["ollama", "open-webui", "agent-lite", "agent-rag", "agent-coder"],
        "agent_first", allow_evict=False,
    )
    generation_first = _build_stack(
        services, by_id, cap_vram, cap_ram, baseline,
        ["ollama", "open-webui"],
        "generation_first", allow_evict=True,
    )

    return {
        "capacity_vram_gb": round(cap_vram, 2),
        "profiles": [agent_first, generation_first],
        "note": (
            "Agent 优先：常驻基座全开，生成类只能与常驻共存，受剩余显存限制。"
            "生成优先：保留最小基座，运行生成任务前停止 ollama/agent 释放显存，"
            "此时可用容量接近整机上限。两套方案的 on_demand 列表分别对应「共存」与「错峰」两种运行方式。"
        ),
    }


def evaluate(catalog: Catalog, registered: Optional[set] = None) -> dict:
    snap = metrics.collect()
    services = catalog.services()
    services_by_id = {s["id"]: s for s in services}
    registered = registered or set()

    # 只有已纳管（登记在册）的服务才能判为"运行中"。
    # 否则共享同一端口的多个变体会被同时误判为已安装
    # （例如 ComfyUI 系的 sdxl / flux / ltx / wan 都监听 8188）。
    states = {}
    for s in services:
        sid = s["id"]
        if sid not in registered:
            states[sid] = "absent"
            continue
        unit = s.get("systemd_unit") or f"{sid}.service"
        if s.get("port") and metrics.port_listening(s["port"]):
            states[sid] = "running"
        elif metrics.systemd_active(unit):
            states[sid] = "running"
        else:
            states[sid] = "absent"

    baseline = compute_baseline(services, states)
    results = [assess(s, snap, baseline, states, services_by_id) for s in services]

    order = {"installed": 0, "recommended": 1, "feasible": 2, "blocked": 3}
    results.sort(key=lambda r: (order[r.verdict], r.contextual_ratio))

    counts = {"installed": 0, "recommended": 0, "feasible": 0, "blocked": 0}
    for r in results:
        counts[r.verdict] += 1

    by_cat: dict = {}
    for r in results:
        if r.verdict in ("installed", "recommended", "feasible"):
            by_cat.setdefault(r.category, []).append(r.service_id)

    return {
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "resources": {
            "vram": {
                "total_gb": snap.gpu.vram_total_gb,
                "used_gb": snap.gpu.vram_used_gb,
                "headroom_gb": round(max(0.0, snap.gpu.vram_total_gb * SAFETY_VRAM
                                         - snap.gpu.vram_used_gb), 2),
                "gpu": snap.gpu.name, "vendor": snap.gpu.vendor, "binding": True,
            },
            "ram": {
                "total_gb": snap.ram_total_gb,
                "available_gb": snap.ram_available_gb,
                "headroom_gb": round(snap.ram_available_gb * 0.95, 2),
                "swap_used_gb": snap.swap_used_gb,
            },
            "disk": {
                "total_gb": snap.disk_total_gb,
                "free_gb": snap.disk_free_gb,
                "headroom_gb": round(snap.disk_free_gb * SAFETY_DISK, 2),
                "used_pct": snap.disk_used_pct,
            },
            "cpu": {
                "cores": snap.cpu_cores, "load1": round(snap.load1, 2),
                "load5": round(snap.load5, 2), "percent": snap.cpu_percent,
            },
        },
        "host": {
            "hostname": snap.hostname, "os": snap.os_name,
            "kernel": snap.kernel, "uptime_hours": snap.uptime_hours,
        },
        "baseline": baseline,
        "summary": {
            "total": len(results),
            **counts,
            "available_by_category": by_cat,
            "agent_services": [r.service_id for r in results if r.category == "agent"],
        },
        "assessments": [asdict(r) for r in results],
        "recommended_stack": recommend_stack(services, results, snap, baseline),
        "methodology": {
            "safety_margins": {"vram": SAFETY_VRAM, "ram": SAFETY_RAM, "disk": SAFETY_DISK},
            "levels": [
                {"code": c, "label": l, "max_ratio": (None if u == float("inf") else u)}
                for u, c, l in LEVEL_TABLE
            ],
            "note": "压力指数取 VRAM/RAM/磁盘/CPU 占用比的最大值。按需型以整机安全容量为基准"
                    "（独占运行，常驻可让出显存）；常驻型以与现有基线共存后的余量为基准。"
                    "intrinsic 相对整机容量，contextual 相对上述基准。",
        },
    }
