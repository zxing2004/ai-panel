"""系统资源采集：CPU / 内存 / 磁盘 / GPU（AMD ROCm 与 NVIDIA 双支持）。"""
from __future__ import annotations

import json
import platform
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass, asdict, field
from typing import Optional

import psutil


def _run(cmd: list[str], timeout: int = 6) -> Optional[str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


@dataclass
class GpuInfo:
    vendor: str = "unknown"
    name: str = "未检测到 GPU"
    vram_total_gb: float = 0.0
    vram_used_gb: float = 0.0
    driver: str = ""


@dataclass
class ResourceSnapshot:
    cpu_cores: int
    cpu_percent: float
    load1: float
    load5: float
    load15: float
    ram_total_gb: float
    ram_available_gb: float
    ram_used_gb: float
    swap_total_gb: float
    swap_used_gb: float
    disk_total_gb: float
    disk_free_gb: float
    disk_used_pct: float
    gpu: GpuInfo = field(default_factory=GpuInfo)
    os_name: str = ""
    kernel: str = ""
    arch: str = ""
    hostname: str = ""
    uptime_hours: float = 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


# AMD PCI device id → 市场型号。rocm-smi 的 productname 只返回十六进制 ID，
# 直接展示对用户无意义，故维护一张小表并保留优雅降级。
AMD_DEVICE_NAMES = {
    "0x7590": "Radeon RX 9060 XT",
    "0x7550": "Radeon RX 9070 XT",
    "0x7551": "Radeon RX 9070",
    "0x747e": "Radeon RX 7800 XT",
    "0x7470": "Radeon RX 7700 XT",
    "0x744c": "Radeon RX 7900 XTX",
    "0x7448": "Radeon RX 7900 XT",
    "0x73bf": "Radeon RX 6900 XT",
    "0x73df": "Radeon RX 6700 XT",
    "0x731f": "Radeon RX 5700 XT",
    "0x1586": "Radeon RX 6800 XT",
}


def _gpu_amd() -> Optional[GpuInfo]:
    if not shutil.which("rocm-smi"):
        return None

    # GPU 高负载时 rocm-smi 可能超时。单次失败若直接判定"无 GPU"，
    # 会让整张资源评估表全部失效，故做短重试。
    raw = None
    for attempt in range(3):
        raw = _run(["rocm-smi", "--showmeminfo", "vram", "--json"], timeout=10)
        if raw:
            break
        if attempt < 2:
            time.sleep(0.4)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None

    for _, card in data.items():
        if not isinstance(card, dict):
            continue
        total = used = 0.0
        for k, v in card.items():
            kl = k.lower()
            try:
                val = float(v)
            except (TypeError, ValueError):
                continue
            # 注意："VRAM Total Used Memory (B)" 同时含 total 与 used，
            # 必须先判 used，否则会把已用量当成总量。
            if "used" in kl:
                used = val / 1024 ** 3
            elif "total" in kl and ("vram" in kl or "memory" in kl):
                total = val / 1024 ** 3
        if total <= 0:
            continue

        dev_id, name = "", "AMD Radeon GPU"
        prod = _run(["rocm-smi", "--showproductname", "--json"])
        if prod:
            try:
                pj = json.loads(prod)
                for _, pc in pj.items():
                    if isinstance(pc, dict):
                        dev_id = str(pc.get("Card series", "")).lower()
            except (json.JSONDecodeError, AttributeError):
                pass
        if dev_id in AMD_DEVICE_NAMES:
            name = AMD_DEVICE_NAMES[dev_id]
        elif dev_id:
            name = f"AMD Radeon GPU ({dev_id})"

        return GpuInfo("AMD", name, round(total, 2), round(used, 2), "ROCm")
    return None


def _gpu_nvidia() -> Optional[GpuInfo]:
    if not shutil.which("nvidia-smi"):
        return None
    raw = _run([
        "nvidia-smi",
        "--query-gpu=name,memory.total,memory.used,driver_version",
        "--format=csv,noheader,nounits",
    ])
    if not raw:
        return None
    line = raw.strip().splitlines()[0]
    parts = [p.strip() for p in line.split(",")]
    if len(parts) >= 4:
        return GpuInfo(
            "NVIDIA", parts[0],
            round(float(parts[1]) / 1024, 2),
            round(float(parts[2]) / 1024, 2),
            f"NVIDIA {parts[3]}",
        )
    return None


def collect() -> ResourceSnapshot:
    vm = psutil.virtual_memory()
    sm = psutil.swap_memory()
    du = psutil.disk_usage("/")
    try:
        os_name = _read_os_name()
    except Exception:
        # 非 Linux 环境（如本地调试）退回平台名，避免一律显示 Linux
        os_name = platform.system() or "Unknown"

    gpu = _gpu_nvidia() or _gpu_amd() or GpuInfo()

    return ResourceSnapshot(
        cpu_cores=psutil.cpu_count(logical=True) or 1,
        cpu_percent=psutil.cpu_percent(interval=0.3),
        load1=psutil.getloadavg()[0],
        load5=psutil.getloadavg()[1],
        load15=psutil.getloadavg()[2],
        ram_total_gb=round(vm.total / 1024**3, 2),
        ram_available_gb=round(vm.available / 1024**3, 2),
        ram_used_gb=round(vm.used / 1024**3, 2),
        swap_total_gb=round(sm.total / 1024**3, 2),
        swap_used_gb=round(sm.used / 1024**3, 2),
        disk_total_gb=round(du.total / 1024**3, 2),
        disk_free_gb=round(du.free / 1024**3, 2),
        disk_used_pct=round(du.percent, 1),
        gpu=gpu,
        os_name=os_name,
        kernel=_run(["uname", "-r"]) or "",
        arch=platform.machine(),
        hostname=socket.gethostname(),
        uptime_hours=round((__import__("time").time() - psutil.boot_time()) / 3600, 1),
    )


def _read_os_name() -> str:
    with open("/etc/os-release") as f:
        for line in f:
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    return "Linux"


def port_listening(port: int) -> bool:
    """检测端口是否处于监听状态。"""
    if port <= 0:
        return False
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port:
                return True
    except (psutil.AccessDenied, PermissionError):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.256)
        try:
            return sock.connect_ex(("127.0.0.1", port)) == 0
        finally:
            sock.close()
    return False


def systemd_active(unit: str) -> bool:
    out = _run(["systemctl", "is-active", unit], timeout=3)
    return bool(out and out.strip() == "active")
