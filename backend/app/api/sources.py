"""下载源探测接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from ..core.config import settings
from ..models.user import User
from ..services import aptsrc, sources
from .auth import require_admin

router = APIRouter(prefix="/api/sources", tags=["sources"])


@router.get("/status")
def status(_: User = Depends(require_admin)):
    """各域候选源与最近一次实测结果（含缓存年龄）。"""
    return sources.status()


@router.post("/probe")
def probe(domain: str = Query("pypi"), force: bool = Query(False),
          _: User = Depends(require_admin)):
    """实测某个下载域的全部候选源。force=true 时忽略缓存。"""
    if domain not in sources.DOMAINS:
        raise HTTPException(400, f"未知下载域，可选：{sorted(sources.DOMAINS)}")
    try:
        results = sources.measure(domain, force=force)
    except Exception as e:
        raise HTTPException(500, f"探测失败：{type(e).__name__}: {e}")
    return {
        "domain": domain,
        "mode": settings.source_mode,
        "results": results,
        "best": next((r["id"] for r in results if r["ok"]), None),
    }


@router.get("/apt")
def apt_status(_: User = Depends(require_admin)):
    """Ubuntu 归档源现状、候选实测与厂商源清单。"""
    try:
        return aptsrc.status()
    except Exception as e:
        raise HTTPException(500, f"读取 apt 源失败：{type(e).__name__}: {e}")


@router.post("/apt/apply")
def apt_apply(base: str = Query("", description="留空则自动选择实测最优源"),
              _: User = Depends(require_admin)):
    """切换 Ubuntu 归档源。带备份与 apt-get update 校验，失败自动回滚。"""
    try:
        target = base
        if not target:
            info = aptsrc.detect()
            results = aptsrc.probe(info["codename"], force=True)
            best = next((r for r in results if r["ok"]), None)
            if not best:
                raise HTTPException(400, "无可用镜像源，取消切换")
            target = best["base"]
        return aptsrc.apply(target, log=lambda m: None)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"切换失败：{type(e).__name__}: {e}")


@router.get("/vendor")
def vendor_status(force: bool = Query(False), _: User = Depends(require_admin)):
    """厂商源（ROCm / NVIDIA / Intel）实测状态。

    注意：经核验，这些仓库在国内主流镜像站没有可用副本，
    因此这里只做健康度测量，并提供自定义镜像入口。
    """
    try:
        return {"items": aptsrc.vendor_status(force=force)}
    except Exception as e:
        raise HTTPException(500, f"读取厂商源失败：{type(e).__name__}: {e}")


@router.post("/vendor/apply")
def vendor_apply(vendor: str = Query(...), base: str = Query(...),
                 _: User = Depends(require_admin)):
    """把某个厂商源切换到指定地址（自建镜像/代理）。先校验元数据再落地。"""
    try:
        return aptsrc.apply_vendor(vendor, base, log=lambda m: None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"切换失败：{type(e).__name__}: {e}")


@router.post("/probe-all")
def probe_all(force: bool = Query(True), _: User = Depends(require_admin)):
    """一次性实测全部下载域，供环境配置页「重新测速」。

    各域并发探测：串行时总耗时等于各域超时之和（git 单域即可达 12 秒），
    并发后收敛到最慢的那个域。
    """
    from concurrent.futures import ThreadPoolExecutor

    def probe(domain: str):
        try:
            return domain, sources.measure(domain, force=force)
        except Exception as e:
            return domain, [{"ok": False, "error": type(e).__name__}]

    with ThreadPoolExecutor(max_workers=len(sources.DOMAINS)) as pool:
        out = dict(pool.map(probe, sources.DOMAINS))
    return {"mode": settings.source_mode, "domains": out}
