"""离线验证：注入 yumi-server 实测快照，检验压力分级与推荐逻辑。

用法：.venv/bin/python test_assessment.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from app.services import assessment, metrics


def fake_snapshot(vram_used: float) -> metrics.ResourceSnapshot:
    return metrics.ResourceSnapshot(
        cpu_cores=16, cpu_percent=8.5, load1=0.19, load5=0.09, load15=0.02,
        ram_total_gb=31.0, ram_available_gb=27.4, ram_used_gb=1.4,
        swap_total_gb=8.0, swap_used_gb=0.0,
        disk_total_gb=229.0, disk_free_gb=72.0, disk_used_pct=68.0,
        gpu=metrics.GpuInfo("AMD", "AMD Radeon RX 9060 XT", 15.92, vram_used, "ROCm"),
        os_name="Ubuntu 24.04.5 LTS", kernel="6.8.0-151-generic",
        hostname="yumi-server", uptime_hours=10.5,
    )


CATALOG = Path(__file__).parent / "app" / "catalog" / "services.json"


def run(vram_used: float, running: list, title: str):
    print(f"\n{'=' * 78}\n{title}\n实测显存占用 {vram_used}G / 15.92G，运行中: {running or '无'}\n{'=' * 78}")

    snapshot = fake_snapshot(vram_used)
    metrics.collect = lambda: snapshot

    by_port = {}
    cat = assessment.Catalog(CATALOG)
    for s in cat.services():
        p = s.get("port", 0)
        if p:
            by_port[p] = s["id"]
    metrics.port_listening = lambda port: by_port.get(port) in running
    metrics.systemd_active = lambda unit: unit.replace(".service", "") in running

    # 只有纳管在册的服务才可能被判为运行中
    result = assessment.evaluate(cat, set(running))
    r = result["resources"]
    print(f"余量: VRAM {r['vram']['headroom_gb']}G | RAM {r['ram']['headroom_gb']}G "
          f"| 磁盘 {r['disk']['headroom_gb']}G")
    print(f"基线: {result['baseline']['resident_running']} "
          f"合计 {result['baseline']['vram_gb']}G")
    s = result["summary"]
    print(f"统计: 已装 {s['installed']} / 推荐 {s['recommended']} / "
          f"可用 {s['feasible']} / 不可行 {s['blocked']}")

    print(f"\n{'服务':<25}{'类型':<11}{'固有':<5}{'叠加':<5}{'瓶颈':<6}{'结论':<14}{'需释放'}")
    print("-" * 78)
    for a in result["assessments"]:
        flag = f"{a['release_gb']}G" if a["requires_release"] else "-"
        print(f"{a['name'][:22]:<25}{a['service_class']:<11}"
              f"{a['intrinsic_level']:<5}{a['contextual_level']:<5}"
              f"{a['binding_resource']:<6}{a['verdict_label']:<14}{flag}")

    st = result["recommended_stack"]
    for p in st["profiles"]:
        print(f"\n【{p['label']}】常驻 {p['resident_vram_gb']}G (不可让出 {p['locked_vram_gb']}G)")
        print(f"   与常驻共存: {p['on_demand_coexist']} → 峰值 {p['peak_coexist_gb']}G，"
              f"余量 {p['margin_coexist_gb']}G")
        print(f"   错峰运行  : {p['on_demand_evict']} → 峰值 {p['peak_evict_gb']}G，"
              f"余量 {p['margin_evict_gb']}G")
    return result


if __name__ == "__main__":
    a = run(4.46, ["ollama", "open-webui", "comfyui-sdxl"],
            "场景 A：ollama 加载模型占 4.46G，ComfyUI 空闲挂载")

    # 关键断言：已运行服务必须标为 installed，不得判 blocked
    ids = {x["service_id"]: x for x in a["assessments"]}
    assert ids["ollama"]["verdict"] == "installed", "运行中的 ollama 应标为已安装"
    assert ids["comfyui-sdxl"]["verdict"] == "installed", "运行中的 ComfyUI 应标为已安装"

    b = run(14.8, ["ollama", "open-webui"], "场景 B：显存已被占 14.8G，几乎无余量")
    ids_b = {x["service_id"]: x for x in b["assessments"]}
    assert ids_b["whisper"]["requires_release"] is True, "余量不足 1.5G 时应要求释放"
    assert ids_b["ollama"]["verdict"] == "installed"

    c = run(0.08, [], "场景 C：全新空闲主机")
    ids_c = {x["service_id"]: x for x in c["assessments"]}
    assert ids_c["ace-step"]["verdict"] == "blocked", "ACE-Step 13G 应超出安全容量"
    assert ids_c["comfyui-sdxl"]["verdict"] in ("recommended", "feasible")

    # Agent 服务必须纳入
    assert len(c["summary"]["agent_services"]) == 4, "应有 4 个 Agent 服务参与评估"

    print("\n全部断言通过")
