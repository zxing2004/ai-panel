"""下载源注册表与探速选源。

设计要点
--------
1. 每个下载域（pypi / torch / hf / git / docker）维护一组候选源，带探测地址。
2. 探测指标同时取 TTFB 与有效带宽：
   - TTFB 决定"很多小文件"场景（pip 解析依赖）的体感
   - 带宽决定"单个大文件"场景（torch wheel、模型权重）的总时长
   两者归一化后加权，避免只看延迟选到"响应快但拉不动"的源。
3. 结果缓存 10 分钟，避免每次安装都重新探测。
4. mode=auto 自动选最优；mode=fixed 严格使用配置项（可复现性优先）。
"""
from __future__ import annotations

import threading
import time
from typing import Optional

import httpx

from ..core.config import settings

# 探测时最多读取的字节数，用于估算有效带宽
SAMPLE_BYTES = 512 * 1024
DEFAULT_TIMEOUT = 6.0
CACHE_TTL = 600

# ————————————————— 候选源 —————————————————
# probe 为该源的探测地址（尽量选体量适中的真实文件/索引页）

PYPI_SOURCES = [
    {"id": "aliyun", "label": "阿里云", "url": "https://mirrors.aliyun.com/pypi/simple/",
     "probe": "https://mirrors.aliyun.com/pypi/simple/pip/"},
    {"id": "tsinghua", "label": "清华 TUNA", "url": "https://pypi.tuna.tsinghua.edu.cn/simple/",
     "probe": "https://pypi.tuna.tsinghua.edu.cn/simple/pip/"},
    {"id": "ustc", "label": "中科大", "url": "https://mirrors.ustc.edu.cn/pypi/simple/",
     "probe": "https://mirrors.ustc.edu.cn/pypi/simple/pip/"},
    {"id": "official", "label": "PyPI 官方", "url": "https://pypi.org/simple/",
     "probe": "https://pypi.org/simple/pip/"},
]

TORCH_SOURCES = [
    {"id": "aliyun-wheels", "label": "阿里云 PyTorch Wheels",
     "url": "https://mirrors.aliyun.com/pytorch-wheels/rocm7.2",
     "probe": "https://mirrors.aliyun.com/pytorch-wheels/rocm7.2/"},
    {"id": "official", "label": "PyTorch 官方",
     "url": "https://download.pytorch.org/whl/rocm7.2",
     "probe": "https://download.pytorch.org/whl/rocm7.2/"},
]

HF_SOURCES = [
    {"id": "hf-mirror", "label": "HF 镜像", "url": "https://hf-mirror.com",
     "probe": "https://hf-mirror.com/api/models?limit=1"},
    {"id": "official", "label": "HuggingFace 官方", "url": "https://huggingface.co",
     "probe": "https://huggingface.co/api/models?limit=1"},
]

# git 用前缀方式加速：prefix 为空表示直连。
# 探测统一用仓库页面而非智能协议端点——实测部分网络会重置
# info/refs 请求，但页面可正常访问，用协议端点会把可用源误判为不可用。
GIT_PROBE_REPO = "https://github.com/Comfy-Org/ComfyUI"
GIT_SOURCES = [
    {"id": "direct", "label": "GitHub 直连", "prefix": "",
     "probe": GIT_PROBE_REPO},
    {"id": "ghproxy", "label": "gh-proxy 代理", "prefix": "https://gh-proxy.com/",
     "probe": f"https://gh-proxy.com/{GIT_PROBE_REPO}"},
    {"id": "ghfast", "label": "ghfast 代理", "prefix": "https://ghfast.top/",
     "probe": f"https://ghfast.top/{GIT_PROBE_REPO}"},
]

DOMAINS = {
    "pypi": PYPI_SOURCES,
    "torch": TORCH_SOURCES,
    "hf": HF_SOURCES,
    "git": GIT_SOURCES,
}

_cache: dict[str, tuple[float, list[dict]]] = {}
_lock = threading.Lock()


def _probe_one(src: dict, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """探测单个源：记录 TTFB 与采样带宽。"""
    out = {**src, "ok": False, "ttfb_ms": 0, "kbps": 0, "status": 0, "error": ""}
    t0 = time.time()
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": "pip/24.0"}) as c:
            with c.stream("GET", src["probe"]) as r:
                out["status"] = r.status_code
                if r.status_code >= 400:
                    out["error"] = f"HTTP {r.status_code}"
                    return out
                first = time.time()
                out["ttfb_ms"] = int((first - t0) * 1000)

                got = 0
                for chunk in r.iter_bytes(64 * 1024):
                    got += len(chunk)
                    if got >= SAMPLE_BYTES:
                        break
                elapsed = max(time.time() - first, 0.001)
                out["kbps"] = int(got / elapsed / 1024)
                out["ok"] = True
    except Exception as e:
        out["error"] = type(e).__name__
        out["ttfb_ms"] = int((time.time() - t0) * 1000)
    return out


def _score(results: list[dict]) -> list[dict]:
    """按 TTFB(40%) + 带宽(60%) 归一化打分，越小越好。

    带宽权重更高：大文件（torch wheel、模型）才是真正的耗时大头，
    只看延迟容易选到"握手快但拉不动"的源。
    """
    oks = [r for r in results if r["ok"]]
    if not oks:
        return results

    ttfb_max = max((r["ttfb_ms"] for r in oks), default=1) or 1
    kbps_max = max((r["kbps"] for r in oks), default=1) or 1

    for r in results:
        if not r["ok"]:
            r["score"] = 9.99
            continue
        t = r["ttfb_ms"] / ttfb_max
        b = 1 - (r["kbps"] / kbps_max)
        r["score"] = round(0.4 * t + 0.6 * b, 4)
    return sorted(results, key=lambda x: x["score"])


def measure_candidates(items: list[dict], timeout: float = DEFAULT_TIMEOUT,
                       cache_key: str = "", force: bool = False) -> list[dict]:
    """对任意候选列表做并发探测与评分，可选按 key 缓存。

    供 apt 等需要按发行版动态生成候选的域复用。
    """
    if cache_key:
        with _lock:
            hit = _cache.get(cache_key)
            if hit and not force and time.time() - hit[0] < CACHE_TTL:
                return hit[1]

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, len(items))) as pool:
        results = list(pool.map(lambda c: _probe_one(c, timeout), items))
    results = _score(results)

    if cache_key:
        with _lock:
            _cache[cache_key] = (time.time(), results)
    return results


def measure(domain: str, force: bool = False) -> list[dict]:
    """并发探测某域全部候选，带缓存。"""
    if domain not in DOMAINS:
        raise ValueError(f"未知下载域：{domain}")

    with _lock:
        hit = _cache.get(domain)
        if hit and not force and time.time() - hit[0] < CACHE_TTL:
            return hit[1]

    from concurrent.futures import ThreadPoolExecutor
    cands = DOMAINS[domain]
    timeout = 12.0 if domain == "git" else DEFAULT_TIMEOUT
    with ThreadPoolExecutor(max_workers=len(cands)) as pool:
        results = list(pool.map(lambda c: _probe_one(c, timeout), cands))
    results = _score(results)

    with _lock:
        _cache[domain] = (time.time(), results)
    return results


def _fixed_url(domain: str) -> str:
    """fixed 模式下各域的固定源。"""
    return {
        "pypi": settings.pypi_mirror,
        "torch": settings.rocm_index,
        "hf": settings.hf_endpoint,
        "git": "",
    }.get(domain, "")


def pick(domain: str, log=None) -> dict:
    """返回该域当前应使用的源。

    mode=fixed 时直接用配置项；mode=auto 时取探测得分最高者，
    全部不可用时回退到配置项并记录告警。
    """
    mode = (settings.source_mode or "auto").lower()

    if mode == "fixed":
        url = _fixed_url(domain)
        if domain == "git":
            return {"id": "direct", "label": "GitHub 直连", "prefix": "", "url": "",
                    "mode": "fixed"}
        if log:
            log(f"[源] {domain} 使用固定源：{url}（mode=fixed）")
        return {"id": "fixed", "label": "固定源", "url": url, "prefix": "", "mode": "fixed"}

    try:
        results = measure(domain)
    except Exception as e:
        url = _fixed_url(domain)
        if log:
            log(f"[源] {domain} 探测异常（{type(e).__name__}），回退固定源 {url}")
        return {"id": "fallback", "label": "固定源", "url": url, "prefix": "", "mode": "auto"}

    oks = [r for r in results if r["ok"]]
    if not oks:
        url = _fixed_url(domain)
        if log:
            bad = "、".join(f"{r['label']}({r['error'] or r['status']})" for r in results)
            log(f"[源] {domain} 全部候选不可用（{bad}），回退固定源 {url}")
        return {"id": "fallback", "label": "固定源", "url": url, "prefix": "", "mode": "auto"}

    best = oks[0]
    if log:
        detail = "，".join(f"{r['label']} {r['ttfb_ms']}ms/{r['kbps']}KB/s" for r in results)
        log(f"[源] {domain} 选用 {best['label']}（{detail}）")

    return {
        "id": best["id"], "label": best["label"],
        "url": best.get("url", ""), "prefix": best.get("prefix", ""),
        "ttfb_ms": best["ttfb_ms"], "kbps": best["kbps"], "mode": "auto",
    }


def candidates_for(domain: str) -> list[dict]:
    """供安装失败时按得分顺序逐个重试。"""
    try:
        return [r for r in measure(domain) if r["ok"]]
    except Exception:
        return []


def git_candidates() -> list[dict]:
    """按探测得分排序的 git 候选（含直连）。探测仅用于排序，不作为可用性结论。"""
    try:
        results = measure("git")
        ordered = [r for r in results if r["ok"]]
        # 把直连补进来：即使探测超时，实际克隆仍可能成功
        for r in results:
            if not r["ok"] and r["id"] == "direct":
                ordered.append(r)
        if ordered:
            return ordered
    except Exception:
        pass
    return list(GIT_SOURCES)


def git_url(repo: str, log=None) -> str:
    """按选中的前缀拼出实际 clone 地址。"""
    src = pick("git", log=log)
    prefix = src.get("prefix") or ""
    return f"{prefix}{repo}" if prefix else repo


def status() -> dict:
    """各域候选与最近一次实测结果，供界面展示。"""
    out = {"mode": settings.source_mode, "ttl_seconds": CACHE_TTL, "domains": {}}
    for domain, cands in DOMAINS.items():
        with _lock:
            hit = _cache.get(domain)
        measured = hit[1] if hit else []
        age = int(time.time() - hit[0]) if hit else None
        out["domains"][domain] = {
            "candidates": cands,
            "measured": measured,
            "cache_age_seconds": age,
        }
    return out
