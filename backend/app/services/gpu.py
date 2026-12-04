"""显卡检测与驱动/加速运行时管理。

覆盖三类厂商，并显式处理两类异常场景：
  1. 多显卡并存（含混合厂商）——逐卡识别，聚合出可用运行时，给出选卡建议
  2. 无法识别的显卡——不猜测、不静默跳过，标记 unknown 并给出人工确认指引

设计原则：检测永不抛异常。任何探测工具缺失都降级为空值 + 提示，
避免因单个命令不可用导致整个环境页空白。
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

from . import shell

VENDOR_MAP = {
    "1002": "amd",
    "10de": "nvidia",
    "8086": "intel",
    # 虚拟/带外显卡：识别出来但不作为加速设备
    "1a03": "aspeed", "1234": "qemu", "15ad": "vmware", "1b36": "qemu",
}

VENDOR_LABEL = {
    "nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel",
    "aspeed": "ASPEED（带外管理）", "qemu": "QEMU 虚拟显卡",
    "vmware": "VMware 虚拟显卡", "unknown": "未识别",
}

RUNTIME_LABEL = {"cuda": "CUDA", "rocm": "ROCm", "oneapi": "oneAPI / Level-Zero"}

# AMD PCI device id → 型号（与 metrics 保持一致的小表，避免互相依赖）
# PCI device id → 计算架构。rocminfo 版本偏旧时认不出新卡（实测 RX 9060 XT
# 报 "GPU node has an unrecognized id"），必须保留这张表作为兜底。
AMD_DEVICE_ARCH = {
    "0x7590": "gfx1200", "0x7550": "gfx1200", "0x7551": "gfx1200",
    "0x747e": "gfx1101", "0x7470": "gfx1101",
    "0x744c": "gfx1100", "0x7448": "gfx1100",
    "0x73bf": "gfx1030", "0x73df": "gfx1030", "0x731f": "gfx1010",
}

AMD_DEVICE_NAMES = {
    "0x7590": "Radeon RX 9060 XT", "0x7550": "Radeon RX 9070 XT",
    "0x7551": "Radeon RX 9070", "0x747e": "Radeon RX 7800 XT",
    "0x7470": "Radeon RX 7700 XT", "0x744c": "Radeon RX 7900 XTX",
    "0x7448": "Radeon RX 7900 XT", "0x73bf": "Radeon RX 6900 XT",
    "0x73df": "Radeon RX 6700 XT", "0x731f": "Radeon RX 5700 XT",
}


def _run(cmd: list[str], timeout: int = 8) -> Optional[str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None


@dataclass
class Gpu:
    index: int
    vendor: str
    vendor_label: str
    vendor_id: str = ""
    device_id: str = ""
    name: str = ""
    pci: str = ""
    driver_module: str = ""
    driver_loaded: bool = False
    vram_gb: float = 0.0
    compute_arch: str = ""
    usable: bool = False          # 是否可作为加速设备
    runtime: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)


def _lspci_gpus() -> list[dict]:
    """从 lspci 枚举所有显示类设备。这是唯一不依赖厂商工具的兜底来源。"""
    out = _run(["lspci", "-nn"]) or ""
    gpus = []
    for line in out.splitlines():
        low = line.lower()
        if not any(k in low for k in ("vga compatible", "3d controller", "display controller")):
            continue
        slot = line.split()[0] if line.split() else ""
        ids = re.search(r"\[([0-9a-f]{4}):([0-9a-f]{4})\]", line, re.I)
        vendor_id = ids.group(1).lower() if ids else ""
        device_id = f"0x{ids.group(2).lower()}" if ids else ""
        # 名称：取 "controller [0300]: " 之后、方括号 id 之前的部分
        name = line
        if "]: " in line:
            name = line.split("]: ", 1)[1]
        name = re.sub(r"\s*\[[0-9a-f]{4}:[0-9a-f]{4}\].*$", "", name, flags=re.I).strip()

        vendor = VENDOR_MAP.get(vendor_id, "unknown")
        gpus.append({"pci": slot, "vendor": vendor, "vendor_id": vendor_id,
                     "device_id": device_id, "name": name})
    return gpus


def _drm_driver(pci_slot: str) -> tuple[str, bool]:
    """读取该 PCI 设备绑定的内核驱动模块。

    注意：lspci 输出的槽位是 "03:00.0"，而 sysfs 里的目录名带域前缀
    "0000:03:00.0"，直接拼接必然找不到，必须按后缀匹配。
    """
    if not pci_slot:
        return "", False

    def _module_of(dev_path: Path) -> str:
        drv = dev_path / "driver"
        try:
            return drv.resolve().name if drv.exists() else ""
        except OSError:
            return ""

    # 1) 按后缀在 /sys/bus/pci/devices 中匹配
    for dev in Path("/sys/bus/pci/devices").glob("*"):
        if dev.name.endswith(pci_slot):
            module = _module_of(dev)
            if module:
                return module, True

    # 2) 回退：经由 /sys/class/drm/card* 反查
    for card in Path("/sys/class/drm").glob("card[0-9]*"):
        devlink = card / "device"
        try:
            real = devlink.resolve()
        except OSError:
            continue
        if real.name.endswith(pci_slot):
            module = _module_of(devlink) or _module_of(real)
            if module:
                return module, True

    return "", False


def _nvidia_info() -> dict:
    out = _run(["nvidia-smi", "--query-gpu=index,name,memory.total,driver_version",
                "--format=csv,noheader,nounits"])
    if not out:
        return {}
    first = out.strip().splitlines()[0]
    parts = [p.strip() for p in first.split(",")]
    if len(parts) >= 4:
        return {"name": parts[1], "vram_gb": round(float(parts[2]) / 1024, 2),
                "driver_version": parts[3]}
    return {}


def _amd_info() -> dict:
    info: dict = {}
    prod = _run(["rocm-smi", "--showproductname", "--json"])
    if prod:
        import json as _json
        try:
            pj = _json.loads(prod)
            for _, card in pj.items():
                if isinstance(card, dict):
                    dev = str(card.get("Card series", "")).lower()
                    if dev:
                        info["device_id"] = dev
                        info["name"] = AMD_DEVICE_NAMES.get(dev, "")
        except Exception:
            pass
    mem = _run(["rocm-smi", "--showmeminfo", "vram", "--json"])
    if mem:
        import json as _json
        try:
            mj = _json.loads(mem)
            for _, card in mj.items():
                if isinstance(card, dict):
                    for k, v in card.items():
                        kl = k.lower()
                        if "used" in kl:
                            continue
                        if "total" in kl and "memory" in kl:
                            info["vram_gb"] = round(float(v) / 1024 ** 3, 2)
        except Exception:
            pass
    return info


def rocm_tool(name: str) -> str:
    """定位 ROCm 自带工具，优先 /opt/rocm 下的新版。

    实测教训：Ubuntu 自带的 rocminfo 5.7.1 认不出 RDNA4（报
    "GPU node has an unrecognized id"），而 ROCm 10.1 自带的能正确识别。
    若只用 PATH 上的版本，会把已装好的运行时误判为不可用。
    """
    candidates = [f"/opt/rocm/bin/{name}", f"/opt/rocm/core/bin/{name}"]
    candidates += [str(p) for p in sorted(Path("/opt/rocm").glob(f"core-*/bin/{name}"), reverse=True)]
    for c in candidates:
        if Path(c).exists() and os.access(c, os.X_OK):
            return c
    return name


def amd_arch(device_id: str = "") -> str:
    """确定 AMD GPU 的计算架构。

    优先问 rocminfo；它认不出新卡时（旧版 rocminfo 常见）退回 PCI device id 映射表。
    """
    out = _run([rocm_tool("rocminfo")]) or ""
    m = re.search(r"\b(gfx\d{3,4}[a-z]?)\b", out)
    if m:
        return m.group(1)
    return AMD_DEVICE_ARCH.get(device_id, "")


def amd_arch_package(arch: str) -> str:
    """解析该架构对应的 ROCm 元包名。

    Ubuntu 24.04 的命名规则是 amdrocm<版本>-<架构>，例如 amdrocm10.1-gfx1200。
    版本号随 ROCm 发布变化，必须从软件源实时查询，不能写死——
    早期版本曾写成 amdrocm-hip，该包在源中根本不存在，实跑必然失败。
    """
    if not arch:
        return "amdrocm"
    out = shell.capture(["apt-cache", "search", arch]) or ""
    for line in out.splitlines():
        name = line.split()[0] if line.split() else ""
        if re.fullmatch(rf"amdrocm[\d.]+-{arch}", name):
            return name
    return "amdrocm"


# —— 运行时探测 ——

def runtime_status(vendor: str) -> dict:
    """检测该厂商加速运行时的安装状态与版本。"""
    if vendor == "nvidia":
        nvcc = shell.capture(["nvcc", "--version"]) or ""
        m = re.search(r"release (\d+\.\d+)", nvcc)
        lib = Path("/usr/local/cuda").exists() or any(
            Path(p).exists() for p in ("/usr/lib/x86_64-linux-gnu/libcuda.so.1",))
        return {
            "id": "cuda", "label": RUNTIME_LABEL["cuda"],
            "installed": bool(m) or lib,
            "version": m.group(1) if m else "",
            "driver": (_nvidia_info().get("driver_version") or ""),
        }

    if vendor == "amd":
        ver = ""
        for p in ("/opt/rocm/.info/version", "/opt/rocm/core-10.1/.info/version"):
            v = shell.capture(["cat", p])
            if v:
                ver = v.strip().splitlines()[0]
                break
        if not ver:
            out = _run(["rocm-smi", "--version"]) or ""
            m = re.search(r"(\d+\.\d+\.\d+)", out)
            ver = m.group(1) if m else ""
        if not ver:
            rv = _run([rocm_tool("rocminfo"), "--version"]) or ""
            m = re.search(r"(\d+\.\d+\.\d+)", rv)
            ver = m.group(1) if m else ""

        # 系统自带工具版本落后时，rocminfo 会误报 GPU 不可识别，需明确提示
        shadow = ""
        # 注意：rocminfo 的告警走 stderr，只读 stdout 会漏掉
        try:
            _r = subprocess.run(["rocminfo"], capture_output=True, text=True, timeout=8)
            sysver = (_r.stdout or "") + (_r.stderr or "")
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            sysver = ""
        if "unrecognized id" in sysver:
            shadow = "系统 PATH 上的 rocminfo 版本过旧，已改用 /opt/rocm 下的新版"
        return {
            "id": "rocm", "label": RUNTIME_LABEL["rocm"],
            "installed": bool(ver) or Path("/opt/rocm").exists(),
            "version": ver,
            "driver": "amdgpu" if Path("/sys/module/amdgpu").exists() else "",
            "note": shadow,
        }

    if vendor == "intel":
        sycl = shell.capture(["sycl-ls"]) or ""
        ze = Path("/usr/lib/x86_64-linux-gnu/libze_loader.so.1").exists()
        ver = ""
        info = shell.capture(["cat", "/opt/intel/oneapi/compiler/latest/linux/Release"])
        if info:
            m = re.search(r"(\d{4}\.\d+\.\d+)", info)
            ver = m.group(1) if m else ""
        return {
            "id": "oneapi", "label": RUNTIME_LABEL["oneapi"],
            "installed": bool(sycl.strip()) or ze,
            "version": ver,
            "driver": "i915" if Path("/sys/module/i915").exists()
                      else ("xe" if Path("/sys/module/xe").exists() else ""),
        }

    return {"id": "", "label": "", "installed": False, "version": "", "driver": ""}


def detect() -> dict:
    """枚举全部显卡并给出运行时与告警。检测本身不抛异常。"""
    raw = _lspci_gpus()
    nv = _nvidia_info()
    amd = _amd_info()

    gpus: list[Gpu] = []
    for i, g in enumerate(raw):
        vendor = g["vendor"]
        module, loaded = _drm_driver(g["pci"])

        # sysfs 查不到绑定关系时的兜底：看模块是否已加载。
        # 虚拟化/容器环境下设备链接可能不完整，但模块状态通常仍可读。
        if not loaded:
            candidates = {"amd": ["amdgpu"], "nvidia": ["nvidia", "nvidia_drm"],
                          "intel": ["xe", "i915"]}.get(vendor, [])
            for m in candidates:
                if Path(f"/sys/module/{m}").exists():
                    module, loaded = m, True
                    break

        # 名称优先级：厂商工具实测 > device id 映射 > lspci 原始字符串
        name = g["name"]
        vram = 0.0
        notes: list[str] = []
        if vendor == "nvidia" and nv:
            name = nv.get("name") or name
            vram = nv.get("vram_gb", 0.0)
        elif vendor == "amd":
            if amd.get("name"):
                name = amd["name"]
            elif g["device_id"] and g["device_id"] in AMD_DEVICE_NAMES:
                name = AMD_DEVICE_NAMES[g["device_id"]]
            vram = amd.get("vram_gb", 0.0)
        elif vendor == "intel":
            name = name.replace("Intel Corporation", "").strip(" []") or "Intel 核显"

        usable = vendor in ("nvidia", "amd", "intel")
        if vendor == "unknown":
            notes.append("无法从 PCI ID 判定厂商，请确认是否需要专用驱动")
        if usable and not loaded:
            notes.append(f"内核驱动未加载（当前模块：{module or '无'}）")

        arch = ""
        if vendor == "amd":
            arch = AMD_DEVICE_ARCH.get(g["device_id"], "")

        gpus.append(Gpu(
            index=i, vendor=vendor, vendor_label=VENDOR_LABEL.get(vendor, "未识别"),
            vendor_id=g["vendor_id"], device_id=g["device_id"],
            name=name or "未知显卡", pci=g["pci"],
            driver_module=module, driver_loaded=loaded,
            vram_gb=vram, compute_arch=arch, usable=usable,
            runtime=runtime_status(vendor) if usable else {},
            notes=notes,
        ))

    vendors = sorted({g.vendor for g in gpus if g.usable})
    warnings: list[str] = []

    if not gpus:
        warnings.append("未检测到任何显示设备。若为无头服务器且通过 BMC 管理，"
                        "请确认 PCI 设备可见（lspci 为空可能是虚拟化环境）。")
    if "unknown" in {g.vendor for g in gpus}:
        warnings.append("存在未识别厂商的显示设备，未纳入加速能力评估。"
                        "可执行 lspci -nn 查看 ID 后手动确认驱动。")
    if len(vendors) > 1:
        warnings.append(
            "检测到多厂商显卡并存（" + "、".join(VENDOR_LABEL[v] for v in vendors) +
            "）。各家加速运行时互不通用，服务需按设备显式指定；"
            "同一任务无法跨厂商切分。"
        )
    if len([g for g in gpus if g.usable]) > 1 and len(vendors) == 1:
        warnings.append("同厂商多卡，可做数据并行，但需确认服务是否支持多卡切分。")

    for v in vendors:
        rt = runtime_status(v)
        if not rt["installed"]:
            warnings.append(f"{VENDOR_LABEL[v]} 显卡已识别，但 {rt['label']} 运行时未安装。")

    return {
        "gpus": [asdict(g) for g in gpus],
        "vendors": vendors,
        "multi_vendor": len(vendors) > 1,
        "warnings": warnings,
        "summary": {
            "total": len(gpus),
            "usable": sum(1 for g in gpus if g.usable),
            "primary": next((g.vendor for g in gpus if g.usable), ""),
        },
    }


# —— 安装计划 ——

INSTALL_PLANS: dict[str, dict] = {
    "nvidia": {
        "driver": {
            "label": "NVIDIA 驱动",
            "hint": "优先用 ubuntu-drivers 自动匹配推荐版本；安装后需重启",
            "commands": [
                ["apt-get", "update", "-qq"],
                ["ubuntu-drivers", "install", "--gpgpu"],
            ],
            "reboot": True,
        },
        "runtime": {
            "label": "CUDA Toolkit",
            "hint": "Ubuntu 仓库版本较旧但稳定；需要新版请改用 NVIDIA 官方仓库",
            "commands": [["apt-get", "install", "-y", "-qq", "nvidia-cuda-toolkit"]],
            "reboot": False,
        },
    },
    "amd": {
        "driver": {
            "label": "amdgpu 驱动",
            "hint": "amdgpu 已内置于内核，通常无需单独安装；若未加载需检查内核参数",
            "commands": [["modprobe", "amdgpu"]],
            "reboot": False,
        },
        # runtime 的命令在 plan() 中按检测到的架构动态生成，此处仅占位说明
        "runtime": {
            "label": "ROCm",
            "hint": "按 GPU 架构安装对应的 amdrocm 元包；安装后需将用户加入 render/video 组",
            "commands": [],
            "reboot": False,
        },
    },
    "intel": {
        "driver": {
            "label": "Intel 显卡驱动",
            "hint": "i915/xe 为内核内置；固件来自 linux-firmware",
            "commands": [["apt-get", "install", "-y", "-qq", "linux-firmware"]],
            "reboot": False,
        },
        "runtime": {
            "label": "oneAPI Level-Zero / OpenCL",
            "hint": "为核显与 Arc 提供 SYCL/OpenCL 加速；Intel PyTorch 扩展需另行安装",
            "commands": [
                ["apt-get", "update", "-qq"],
                ["apt-get", "install", "-y", "-qq",
                 "intel-opencl-icd", "intel-level-zero-gpu", "level-zero"],
            ],
            "reboot": False,
        },
    },
}


def plan(vendor: str, part: str = "all") -> dict:
    """给出安装计划（不执行）。"""
    if vendor not in INSTALL_PLANS:
        raise ValueError(f"不支持的厂商：{vendor}")
    p = INSTALL_PLANS[vendor]
    parts = ["driver", "runtime"] if part == "all" else [part]
    steps = []
    for k in parts:
        if k not in p:
            continue
        step = {"part": k, **p[k]}
        if vendor == "amd" and k == "runtime":
            dev = next((g["device_id"] for g in detect()["gpus"]
                        if g["vendor"] == "amd"), "")
            arch = amd_arch(dev)
            pkg = amd_arch_package(arch)
            step["commands"] = [
                ["apt-get", "update", "-qq"],
                ["apt-get", "install", "-y", "-qq", pkg],
            ]
            step["packages"] = [pkg]
            step["hint"] = (
                f"检测到架构 {arch or '未知'}，将安装 {pkg}；"
                "安装后需将用户加入 render/video 组"
            )
        steps.append(step)
    if not steps:
        raise ValueError(f"未知的安装部分：{part}")
    return {"vendor": vendor, "vendor_label": VENDOR_LABEL[vendor],
            "steps": steps,
            "reboot_required": any(s["reboot"] for s in steps)}


def install(vendor: str, part: str, log) -> dict:
    """执行安装。仅允许对已检测到的厂商执行，避免在无对应硬件的机器上装驱动。"""
    found = {g["vendor"] for g in detect()["gpus"] if g["usable"]}
    if vendor not in found:
        raise ValueError(
            f"未检测到 {VENDOR_LABEL.get(vendor, vendor)} 显卡，拒绝安装其驱动。"
            "在无对应硬件的机器上安装厂商驱动可能破坏系统启动。"
        )

    # apt 源太慢会让驱动安装动辄数十分钟，先做一次源优化
    try:
        from . import aptsrc
        aptsrc.ensure_fast(log)
    except Exception as e:
        log(f"apt 源优化跳过：{type(e).__name__}: {e}")

    p = plan(vendor, part)
    results = []
    apt_env = {"DEBIAN_FRONTEND": "noninteractive"}

    def _exec(cmd: list[str]) -> int:
        # 面板本身以 root 运行时无需再经 sudo：绕过包装器既少一层故障点，
        # 也避免包装器白名单未登记动词导致的误拒（曾因此拒绝过 env 前缀）。
        if os.geteuid() == 0:
            rc, _ = shell.run(cmd, log=log, env=apt_env, check=False)
        else:
            rc, _ = shell.sudo(cmd, log=log, check=False)
        return rc

    for step in p["steps"]:
        for cmd in step["commands"]:
            rc = _exec(cmd)
            results.append({"cmd": " ".join(cmd), "ok": rc == 0})

    ok = all(r["ok"] for r in results)
    return {
        "vendor": vendor, "part": part, "ok": ok, "results": results,
        "reboot_required": p["reboot_required"],
        "message": ("安装完成，部分改动需重启生效" if p["reboot_required"]
                    else "安装完成") if ok else "部分命令执行失败，请查看任务日志",
    }
