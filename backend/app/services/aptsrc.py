"""Ubuntu apt 源检测与切换。

风险极高：改错 sources 会让系统装不了任何软件包。因此遵守三条硬约束：

1. 只改 Ubuntu 归档相关条目，绝不动厂商源（ROCm / NVIDIA / Intel）。
2. 每次修改前完整备份，修改后用 `apt-get update` 校验；
   校验失败立即回滚并重新 update，保证系统回到可用状态。
3. 仅在当前源明显更差（慢 3 倍以上或不可用）时才切换，避免频繁改写。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

from ..core.config import settings
from . import sources

SOURCES_DIR = Path("/etc/apt/sources.list.d")
LIST_FILE = Path("/etc/apt/sources.list")
BACKUP_ROOT = Path("/var/lib/aipanel/apt-backup")

# 国内镜像候选。base 末尾不带斜杠，拼 dists/{codename}/Release 用于探测
MIRRORS = [
    {"id": "aliyun", "label": "阿里云", "base": "https://mirrors.aliyun.com/ubuntu"},
    {"id": "tsinghua", "label": "清华 TUNA", "base": "https://mirrors.tuna.tsinghua.edu.cn/ubuntu"},
    {"id": "ustc", "label": "中科大", "base": "https://mirrors.ustc.edu.cn/ubuntu"},
    {"id": "huawei", "label": "华为云", "base": "https://mirrors.huaweicloud.com/ubuntu"},
    {"id": "official", "label": "Ubuntu 官方", "base": "http://archive.ubuntu.com/ubuntu"},
]

VENDOR_PATTERNS = {
    "rocm": ("ROCm", re.compile(r"repo\.radeon\.com|rocm", re.I)),
    "nvidia": ("NVIDIA CUDA", re.compile(r"developer\.download\.nvidia\.com|nvidia", re.I)),
    "intel": ("Intel oneAPI", re.compile(r"apt\.repos\.intel\.com|intel", re.I)),
}

# 切换门槛：当前源比最优慢 3 倍以上才动
SWITCH_RATIO = 3.0


def _read_os_release() -> dict:
    out = {}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k] = v.strip().strip('"')
    except OSError:
        pass
    return out


def detect() -> dict:
    """识别发行版、sources 格式、Ubuntu 条目与厂商源。"""
    rel = _read_os_release()
    codename = rel.get("VERSION_CODENAME", "")
    distro = rel.get("ID", "")

    ubuntu_files: list[dict] = []
    vendor_files: list[dict] = []
    current_uris: list[str] = []

    # deb822 格式
    for f in sorted(SOURCES_DIR.glob("*.sources")):
        try:
            text = f.read_text()
        except OSError:
            continue
        blocks = [b for b in text.split("\n\n") if b.strip()]
        is_ubuntu = "ubuntu-archive-keyring" in text or (codename and codename in text)
        if is_ubuntu:
            uris = re.findall(r"^URIs:\s*(.+)$", text, re.M)
            flat = [u.strip() for line in uris for u in line.split()]
            current_uris.extend(flat)
            ubuntu_files.append({"path": str(f), "format": "deb822", "uris": flat,
                                 "blocks": len(blocks)})
        else:
            for vid, (label, pat) in VENDOR_PATTERNS.items():
                if pat.search(text):
                    vendor_files.append({"id": vid, "label": label, "path": str(f),
                                         "key": f"{vid}:{f.name}", "format": "deb822"})
                    break

    # 传统单行格式
    if LIST_FILE.exists():
        try:
            lines = [ln.strip() for ln in LIST_FILE.read_text().splitlines()
                     if ln.strip().startswith("deb ")]
        except OSError:
            lines = []
        ubuntu_lines = [ln for ln in lines if codename and codename in ln]
        if ubuntu_lines:
            uris = []
            for ln in ubuntu_lines:
                m = re.match(r"deb\s+(?:\[[^\]]*\]\s+)?(\S+)", ln)
                if m:
                    uris.append(m.group(1))
            current_uris.extend(uris)
            ubuntu_files.append({"path": str(LIST_FILE), "format": "one-line",
                                 "uris": uris, "blocks": len(ubuntu_lines)})

    # 单行格式的厂商源
    for f in sorted(SOURCES_DIR.glob("*.list")):
        try:
            text = f.read_text()
        except OSError:
            continue
        for vid, (label, pat) in VENDOR_PATTERNS.items():
            if pat.search(text):
                vendor_files.append({"id": vid, "label": label, "path": str(f),
                                     "key": f"{vid}:{f.name}", "format": "one-line"})
                break

    return {
        "distro": distro,
        "codename": codename,
        "pretty": rel.get("PRETTY_NAME", ""),
        "files": ubuntu_files,
        "current_uris": current_uris,
        "current_host": _host_of(current_uris[0]) if current_uris else "",
        "vendor": vendor_files,
    }


def _host_of(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url)
    return m.group(1) if m else ""


def candidates(codename: str) -> list[dict]:
    """生成带探测地址的候选镜像。"""
    out = []
    for m in MIRRORS:
        out.append({
            **m,
            "probe": f"{m['base']}/dists/{codename}/Release",
        })
    return out


def probe(codename: str = "", force: bool = False) -> list[dict]:
    info = detect()
    codename = codename or info["codename"]
    if not codename:
        raise ValueError("无法识别发行版代号，暂不支持该系统的 apt 源切换")
    return sources.measure_candidates(
        candidates(codename), timeout=8.0,
        cache_key=f"apt:{codename}", force=force)


def _backup(paths: list[str]) -> Path:
    ts = time.strftime("%Y%m%d-%H%M%S")
    dest = BACKUP_ROOT / ts
    dest.mkdir(parents=True, exist_ok=True)
    for p in paths:
        src = Path(p)
        if src.exists():
            shutil.copy2(src, dest / src.name)
    return dest


def _rewrite_deb822(path: Path, new_base: str, codename: str) -> str:
    text = path.read_text()
    new_base = new_base.rstrip("/")
    # 只替换包含本发行版代号的 block 里的 URIs 行
    blocks = text.split("\n\n")
    out = []
    for b in blocks:
        if codename and codename in b and "URIs:" in b:
            b = re.sub(r"^URIs:.*$", f"URIs: {new_base}", b, flags=re.M)
        out.append(b)
    new_text = "\n\n".join(out)
    path.write_text(new_text)
    return new_text


def _rewrite_one_line(path: Path, new_base: str, codename: str) -> None:
    new_base = new_base.rstrip("/")
    lines = path.read_text().splitlines()
    out = []
    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("deb ") and codename and codename in stripped:
            ln = re.sub(r"(deb\s+(?:\[[^\]]*\]\s+)?)(https?://\S+?)/?(?=\s)",
                        lambda m: f"{m.group(1)}{new_base}", ln)
        out.append(ln)
    path.write_text("\n".join(out) + "\n")


FAIL_MARKERS = (
    "Failed to fetch", "Some index files failed", "Could not resolve",
    "Unable to connect", "Temporary failure resolving", "E: ",
)


def _apt_update(log) -> tuple[bool, str]:
    """执行 apt-get update 并判断是否真的成功。

    关键：apt-get update 在源不可达时**仍然返回 0**，只在输出里留
    "W: Failed to fetch" 警告。只看退出码会把坏源判成好源（已实测踩到，
    曾把一个无效域名写成有效配置），因此必须同时检查输出内容。
    """
    try:
        r = subprocess.run(
            ["apt-get", "update", "-o", "Acquire::Retries=1",
             "-o", "Acquire::http::Timeout=15"],
            capture_output=True, text=True, timeout=180)
        out = (r.stdout or "") + "\n" + (r.stderr or "")
        bad = [m for m in FAIL_MARKERS if m in out]
        ok = r.returncode == 0 and not bad

        for line in out.strip().splitlines()[-4:]:
            log(line)
        if bad:
            log(f"检测到索引获取失败标记：{'、'.join(bad)}")
        return ok, out[-800:]
    except subprocess.TimeoutExpired:
        log("apt-get update 超时")
        return False, "timeout"


def apply(base_url: str, log=print, validate: bool = True) -> dict:
    """切换 Ubuntu 归档源。失败自动回滚。"""
    info = detect()
    if not info["files"]:
        raise ValueError("未找到 Ubuntu 归档源配置，可能不是 Debian 系系统")

    codename = info["codename"]
    paths = [f["path"] for f in info["files"]]
    backup = _backup(paths)
    log(f"[apt] 已备份到 {backup}")

    try:
        for f in info["files"]:
            p = Path(f["path"])
            if f["format"] == "deb822":
                _rewrite_deb822(p, base_url, codename)
            else:
                _rewrite_one_line(p, base_url, codename)
        log(f"[apt] 已将 Ubuntu 源切换为 {base_url}")
    except Exception as e:
        _restore(backup, paths, log)
        raise RuntimeError(f"写入失败已回滚：{e}")

    if validate:
        log("[apt] 校验：执行 apt-get update")
        ok, _tail = _apt_update(log)
        if not ok:
            log("[apt] 校验失败，开始回滚")
            _restore(backup, paths, log)
            _apt_update(log)
            raise RuntimeError("新源不可用，已回滚到切换前配置")

    log("[apt] 切换完成并通过校验")
    return {"ok": True, "base": base_url, "backup": str(backup),
            "files": paths, "codename": codename}


def _restore(backup: Path, paths: list[str], log) -> None:
    for p in paths:
        src = backup / Path(p).name
        if src.exists():
            shutil.copy2(src, p)
            log(f"[apt] 已恢复 {p}")


def ensure_fast(log=print, force: bool = False) -> dict:
    """安装前调用：当前源明显更差时自动切换，否则保持不动。"""
    if (settings.source_mode or "auto").lower() == "fixed":
        return {"action": "skipped", "reason": "source_mode=fixed"}

    try:
        info = detect()
        if not info["codename"] or not info["files"]:
            return {"action": "skipped", "reason": "无法识别发行版或无归档源"}

        results = probe(info["codename"], force=force)
        usable = [r for r in results if r["ok"]]
        if not usable:
            log("[apt] 所有候选源均不可用，保持现状")
            return {"action": "kept", "reason": "无可用候选"}

        best = usable[0]
        cur_host = info["current_host"]
        cur = next((r for r in results if _host_of(r["base"]) == cur_host), None)

        if cur and cur["ok"] and cur["kbps"] >= best["kbps"] / SWITCH_RATIO:
            log(f"[apt] 当前源 {cur_host} 可用（{cur['kbps']}KB/s），无需切换")
            return {"action": "kept", "current": cur_host}

        if cur is None:
            log(f"[apt] 当前源 {cur_host or '未知'} 不在候选内，按探测结果评估")

        log(f"[apt] 切换到更优源 {best['label']}（{best['ttfb_ms']}ms/{best['kbps']}KB/s）")
        out = apply(best["base"], log=log)
        return {"action": "switched", **out}
    except Exception as e:
        log(f"[apt] 源优化跳过：{type(e).__name__}: {e}")
        return {"action": "error", "reason": str(e)}


# ————————————————— 厂商源 —————————————————

def _parse_list_entry(path: Path) -> Optional[dict]:
    """从单行格式源文件中取出 URI / suite / components。"""
    try:
        for ln in path.read_text().splitlines():
            ln = ln.strip()
            if not ln.startswith("deb "):
                continue
            m = re.match(r"deb\s+(?:\[[^\]]*\]\s+)?(\S+)\s+(\S+)\s*(.*)$", ln)
            if m:
                return {"uri": m.group(1).rstrip("/"), "suite": m.group(2),
                        "components": m.group(3).strip(), "raw": ln}
    except OSError:
        pass
    return None


def vendor_status(force: bool = False) -> list[dict]:
    """探测各厂商源的可用性与速度。

    说明：经实测（阿里云 / 清华 / 中科大 / 南大），ROCm 与 NVIDIA CUDA 的 apt
    仓库**没有**国内镜像可用，因此这里不做"自动切换到国内镜像"，
    只做健康度测量，并支持用户自行填写镜像（校验通过才落地）。
    """
    info = detect()
    out = []
    for v in info["vendor"]:
        entry = _parse_list_entry(Path(v["path"]))
        item = {**v, "entry": entry, "ok": False, "ttfb_ms": 0, "kbps": 0}
        if entry:
            probe_url = f"{entry['uri']}/dists/{entry['suite']}/Release"
            item["probe"] = probe_url
            try:
                r = sources.measure_candidates(
                    [{"id": v["id"], "label": v["label"], "probe": probe_url}],
                    timeout=10.0, cache_key=f"vendor:{v.get('key')}:{entry['uri']}",
                    force=force)
                if r:
                    item.update({k: r[0][k] for k in ("ok", "ttfb_ms", "kbps", "status", "error")})
            except Exception as e:
                item["error"] = type(e).__name__
        out.append(item)
    return out


def apply_vendor(vendor_id: str, base_url: str, log=print, validate: bool = True) -> dict:
    """替换某厂商源的仓库地址。

    用于接入自建镜像 / 代理。切换前会先确认目标地址存在有效的 Release 元数据，
    避免把源指到一个 404 地址上（这类错误 apt-get update 不会报错，只会静默失败）。
    """
    info = detect()
    target = next((v for v in info["vendor"]
                   if v.get("key") == vendor_id or v["id"] == vendor_id), None)
    if not target:
        raise ValueError(f"未检测到 {vendor_id} 源")

    entry = _parse_list_entry(Path(target["path"]))
    if not entry:
        raise ValueError("无法解析该源文件的仓库地址")

    base = base_url.rstrip("/")
    probe_url = f"{base}/dists/{entry['suite']}/Release"
    log(f"[apt] 校验目标镜像元数据：{probe_url}")
    code = sources.measure_candidates(
        [{"id": "check", "label": "check", "probe": probe_url}], timeout=10.0)
    if not code or not code[0]["ok"]:
        raise ValueError(f"目标地址不可用或缺少 dists/{entry['suite']}/Release，已拒绝切换")

    path = Path(target["path"])
    backup = _backup([str(path)])
    log(f"[apt] 已备份到 {backup}")

    try:
        text = path.read_text()
        path.write_text(text.replace(entry["uri"], base))
    except Exception as e:
        _restore(backup, [str(path)], log)
        raise RuntimeError(f"写入失败已回滚：{e}")

    if validate:
        ok, _ = _apt_update(log)
        if not ok:
            log("[apt] 校验失败，回滚厂商源")
            _restore(backup, [str(path)], log)
            _apt_update(log)
            raise RuntimeError("新镜像不可用，已回滚")

    log(f"[apt] {target['label']} 源已切换为 {base}")
    return {"ok": True, "vendor": target.get("key", vendor_id),
            "base": base, "file": str(path), "backup": str(backup)}


def status() -> dict:
    """供界面展示：当前配置 + 候选实测 + 厂商源清单。"""
    info = detect()
    measured: list[dict] = []
    try:
        if info["codename"]:
            measured = probe(info["codename"])
    except Exception:
        pass

    cur_host = info["current_host"]
    current = next((r for r in measured if _host_of(r["base"]) == cur_host), None)

    return {
        **info,
        "measured": measured,
        "current_label": current["label"] if current else (cur_host or "未知"),
        "best": next((r for r in measured if r["ok"]), None),
        "switch_ratio": SWITCH_RATIO,
    }
