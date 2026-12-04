# AI 服务整合面板

面向 Ubuntu Server 的 AI 服务管理面板：安装 / 卸载、服务跳转、系统状态、资源评估、Docker 镜像加速。

## 功能

| 模块 | 能力 |
|---|---|
| 概览 | CPU / 内存 / 磁盘 / GPU 实时状态；服务压力等级与可安装性；双取向推荐组合 |
| **服务商店** | 全部可装服务，**不按本机配置过滤**；每项标注运行可行性（与概览同一评估接口，同源同口径）、资源需求与实测性能 |
| **我的服务** | 已安装/已纳管的实例：运行状态、跳转入口、启停与卸载 |
| 自检与纳管 | 五项健康检查、L1 自动修复、四路扫描 + 安装痕迹识别，发现「装过没跑」的服务并接管 |
| **环境配置** | 三厂商显卡检测与驱动安装；下载源实测选优（PyPI / torch / HF / git 四域，失败自动降级） |
| 环境调优 | 10 项 AI 性能相关内核/硬件参数，三套预设，方向感知避免调劣 |
| 任务中心 | 任务列表、增量日志拉取、状态轮询 |
| Docker 环境 | 引擎状态、加速器实测选优、daemon.json 写入与重启 |

> **角色**：`admin` 全权限；`viewer` 只读（可浏览商店、查看机器性能、跳转使用已装服务，
> 无安装/卸载/启停/调优/任务日志权限）。初始只读账号 `guest`，密码见部署文档。

> **必须以 root 运行**：调优写 `/proc/sys`、服务托管写 `/etc/systemd/system`、容器管理写 `/etc/docker`。
> 非 root 部署会导致调优全部 403、服务无法开机自启、Docker 路径不可用。详见 `docs/deploy.md` 第一节。

## 技术栈

- **后端**：FastAPI + SQLAlchemy + SQLite，认证基于标准库 `scrypt` + HMAC 签名令牌（无 bcrypt / cryptography 依赖）
- **前端**：Vue 3 + Vite，手写设计令牌，无 UI 框架依赖
- **服务托管**：systemd 单元生成 + 特权白名单包装器

## 目录结构

```
ai-panel/
├── backend/
│   ├── app/
│   │   ├── api/          # auth / system / services / docker 路由
│   │   ├── core/         # 配置、数据库、安全
│   │   ├── models/       # User / Task / InstalledService
│   │   ├── services/     # metrics / assessment / installer / systemd / dockerctl / runner
│   │   ├── catalog/      # services.json 服务目录
│   │   └── static/       # 前端构建产物
│   ├── scripts/privileged.sh
│   └── test_assessment.py
├── frontend/
│   └── src/{views,styles}
└── docs/
    ├── deploy.md
    ├── gpu-support.md
    ├── sources.md
    ├── gpu-support.md
    ├── sources.md
    └── assessment-design.md
```

## 本地开发

```bash
# 后端
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
AIPANEL_DRY_RUN=true .venv/bin/uvicorn app.main:app --port 8090 --reload

# 前端（代理到 8090）
cd frontend
npm install && npm run dev        # http://localhost:5173
```

`AIPANEL_DRY_RUN=true` 时所有命令只打印不执行，便于在非目标机上调试流程。

## 资源评估

判定模型见 `docs/assessment-design.md`。核心是区分两类占用：

- **常驻型**（ollama、Agent、WebUI）：计入基线，长期抬高压力底噪
- **按需型**（ComfyUI、视频、音乐）：计入瞬时峰值，运行时可要求常驻让出显存

压力等级取 VRAM / RAM / 磁盘 / CPU 占用比的最大值——任一资源耗尽都会失败，加权会稀释致命项。

```bash
cd backend && .venv/bin/python test_assessment.py
```

## 接口

启动后访问 `/docs` 查看 OpenAPI。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/login` | 登录（写入 HttpOnly Cookie） |
| GET | `/api/system/status` | 系统基础状态 |
| GET | `/api/system/assessment` | 资源评估与推荐 |
| GET | `/api/services` | 目录 + 安装状态 + 跳转链接 |
| POST | `/api/services/{id}/install` | 提交安装任务 |
| POST | `/api/services/{id}/uninstall` | 提交卸载任务 |
| POST | `/api/services/{id}/action` | start / stop / restart |
| GET | `/api/tasks/{id}/log?offset=` | 增量日志 |
| GET | `/api/docker/status` | Docker 状态 |
| GET | `/api/docker/mirrors/test` | 加速器实测 |
| POST | `/api/docker/mirrors/apply` | 写入并重启 |

## 设计令牌

配色对齐 riceknow 系列产品：暖纸底 `#f3f2ec`、玉石绿 `#6bd1a8` / `#146b57`、深墨 `#0e1210`。见 `frontend/src/styles/tokens.css`。

## 部署

见 `docs/deploy.md`。
