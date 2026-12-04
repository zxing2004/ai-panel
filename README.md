# AI 服务整合面板

面向 Ubuntu Server 的 AI 服务管理面板：以「服务商店」的方式浏览与安装，以 systemd 托管运行，并在安装前自动完成显卡、下载源与系统参数的就绪判断。

> 当前版本 **0.3.0** ｜ 许可证 [Apache-2.0](LICENSE)

---

## 特性

### 服务生命周期

| 能力 | 说明 |
|---|---|
| 服务商店 | 收录全部可装服务（21 项），**不按本机配置过滤**；标注资源需求、实测性能与运行可行性 |
| 我的服务 | 已安装实例的运行状态、跳转入口、启停与卸载 |
| 双路径安装 | 原生（独立虚拟环境 + systemd 单元）或 Docker 容器 |
| 存量纳管 | 四路扫描（systemd / 裸进程 / 容器 / 安装痕迹）识别环境已有服务，支持「转了没跑」的服务一键接管 |

### 运行环境

| 能力 | 说明 |
|---|---|
| 资源评估 | VRAM / RAM / 磁盘 / CPU 四维占用比取最紧项定级，区分常驻与按需两类占用 |
| 显卡支持 | NVIDIA / AMD / Intel 三厂商检测，驱动与加速运行时（CUDA / ROCm / oneAPI）安装；多卡与未知卡降级处理 |
| 下载源选优 | PyPI / torch / HF / git / apt 五域实测选源，失败自动降级；apt 切换带备份与回滚 |
| 系统调优 | 10 项 AI 相关内核与硬件参数，三套预设，方向感知避免把系统调劣 |

### 可观测与运维

| 能力 | 说明 |
|---|---|
| 健康自检 | 五项检查（路径 / 单元 / 容器 / 端口 / HTTP），0–100 评分，库类服务免端口判定 |
| 自动修复 | L1 自动执行（重启、拉起、启动容器），L2/L3 转人工指引；同动作 10 分钟冷却 |
| 任务中心 | 异步任务与增量日志，安装过程实时可查 |
| Docker 环境 | 引擎状态、加速器并发测速、`daemon.json` 写入与重启 |

---

## 权限模型

| 角色 | 可见范围 | 可执行 |
|---|---|---|
| `admin` | 全部模块 | 安装 / 卸载 / 启停、自检修复、调优、显卡与环境配置、任务日志、账号管理 |
| `viewer` | 概览、服务商店、我的服务 | 仅浏览与跳转使用已装服务 |

只读账号访问管理页时前端回落到商店；写操作接口返回 403 并给出明确原因。初始账号见部署文档，登录后应立即改密。

> **必须以 root 运行。** 调优需写 `/proc/sys` 与 `/sys`，服务托管需写 `/etc/systemd/system`，容器管理需写 `/etc/docker`。
> 非 root 部署会导致调优全部 403、服务无法开机自启、Docker 路径不可用。原因与影响链详见 [docs/deploy.md](docs/deploy.md) 第一节。

---

## 快速开始

### 环境要求

- Ubuntu Server 22.04 / 24.04
- Python 3.12、[uv](https://github.com/astral-sh/uv)
- Node.js 18+（仅重新构建前端时需要）
- AMD 显卡需 ROCm，NVIDIA 需 CUDA（面板可代为安装）

### 部署

```bash
# 1. 依赖
cd ai-panel/backend
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt

# 2. 前端（仓库已含构建产物，可跳过）
cd ../frontend && npm install && npm run build

# 3. 以 root 注册为 systemd 服务
#    完整单元文件见 docs/deploy.md 第二节
sudo systemctl daemon-reload && sudo systemctl enable --now aipanel
```

### 验证

```bash
systemctl is-active aipanel                                  # active
curl -s localhost:8090/health                                # {"status":"ok","is_root":true}
```

浏览器访问 `http://<服务器IP>:8090`。

---

## 架构

### 技术栈

- **后端**：FastAPI + SQLAlchemy + SQLite；认证基于标准库 `scrypt` 与 HMAC 签名令牌，无 bcrypt / cryptography 依赖
- **前端**：Vue 3 + Vite，手写设计令牌，无 UI 框架依赖
- **托管**：生成 systemd 单元 + 特权命令白名单包装器

### 目录结构

```
ai-panel/
├── backend/
│   ├── app/
│   │   ├── api/         # auth / services / store / system / health / discovery
│   │   │                # docker / tuning / environment / sources
│   │   ├── core/        # 配置、数据库、安全
│   │   ├── models/      # User / Task / InstalledService / ServiceHealth
│   │   ├── services/    # metrics  assessment  installer  systemd  dockerctl
│   │   │                # runner  health  repair  discovery  tuning  gpu
│   │   │                # sources  aptsrc
│   │   ├── catalog/     # services.json 服务目录
│   │   └── static/      # 前端构建产物
│   ├── scripts/privileged.sh
│   └── test_assessment.py
├── frontend/
│   ├── public/logos/    # 服务 logo
│   └── src/{views,components,styles}
└── docs/
    ├── deploy.md            # 部署与 root 必要性分析
    ├── assessment-design.md # 资源评估模型
    ├── gpu-support.md       # 三厂商显卡支持
    ├── sources.md           # 下载源选优
    └── logo-spec.md         # logo 来源与外观规范
```

### 资源评估

判定模型见 [docs/assessment-design.md](docs/assessment-design.md)。核心是区分两类占用：

- **常驻型**（ollama、Agent、WebUI）：计入基线，长期抬高压力底噪
- **按需型**（ComfyUI、视频、音乐）：计入瞬时峰值，运行时可要求常驻让出显存

压力等级取 VRAM / RAM / 磁盘 / CPU 占用比的**最大值**——任一资源耗尽都会失败，加权会稀释致命项。

服务商店与概览使用**同一个评估函数**，不另算一份，因此两处口径与数值天然一致。

### 下载源选优

见 [docs/sources.md](docs/sources.md)。默认 `auto`：安装前实测各源，按 `TTFB 40% + 带宽 60%` 评分选最优，失败降级。

git 域是例外——页面探测无法预测 git 协议吞吐，改为**限时克隆 + 分级重试**。apt 域切换带备份与 `apt-get update` 校验，失败自动回滚。

---

## API 概览

启动后访问 `/docs` 查看完整 OpenAPI。

### 认证与账号

| 方法 | 路径 | 权限 |
|---|---|---|
| POST | `/api/auth/login` / `logout` | 公开 |
| GET | `/api/auth/me` | 登录 |
| POST | `/api/auth/password` | 登录 |
| GET/POST/DELETE | `/api/auth/users` | admin |

### 服务与商店

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/store` | 商店全量目录 + 运行可行性（与概览同源） |
| GET | `/api/services` | 已安装实例 |
| POST | `/api/services/{id}/install` \| `uninstall` \| `action` | 安装 / 卸载 / 启停（admin） |
| GET | `/api/tasks` \| `/api/tasks/{id}/log` | 任务与增量日志（admin） |

### 环境与运维

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/system/status` \| `/api/system/assessment` | 系统状态 / 资源评估 |
| GET | `/api/env/gpu` \| `/api/env/gpu/plan` | 显卡检测 / 安装计划 |
| POST | `/api/env/gpu/install` | 安装驱动或运行时（admin） |
| GET/POST | `/api/sources/*` | 选源状态、测速、apt 与厂商源切换（admin） |
| GET/POST | `/api/tuning/inspect` \| `apply` | 调优现状与应用（admin） |
| GET | `/api/health/check` · POST `/api/health/{id}/repair` | 自检与修复（admin） |
| POST | `/api/discovery/scan` \| `adopt` | 扫描与纳管（admin） |
| GET/POST | `/api/docker/*` | Docker 状态、加速器测速与应用（admin） |

---

## 配置

所有配置通过 `AIPANEL_` 前缀的环境变量覆盖，也可写入 `backend/.env`。

| 变量 | 默认 | 说明 |
|---|---|---|
| `AIPANEL_SECRET_KEY` | 内置弱值 | 令牌签名密钥，**生产必须覆盖** |
| `AIPANEL_ADMIN_USER` / `_PASSWORD` | admin / admin123 | 初始管理员 |
| `AIPANEL_VIEWER_USER` / `_PASSWORD` | guest / guest123 | 初始只读账号 |
| `AIPANEL_PORT` | 8090 | 监听端口 |
| `AIPANEL_INSTALL_ROOT` | `~/ai` | 应用、虚拟环境、模型根目录 |
| `AIPANEL_DRY_RUN` | false | 只打印命令不执行，用于演练 |
| `AIPANEL_SOURCE_MODE` | auto | `auto` 选优 / `fixed` 固定源 |
| `AIPANEL_SOURCE_CACHE_TTL` | 600 | 选源结果缓存秒数 |
| `AIPANEL_AUTO_REPAIR` | false | 周期自检时是否自动执行 L1 修复 |
| `AIPANEL_HEALTH_INTERVAL_MINUTES` | 5 | 自检周期 |

---

## 开发与测试

```bash
# 后端（dry-run 模式下所有命令只打印不执行）
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
AIPANEL_DRY_RUN=true .venv/bin/uvicorn app.main:app --port 8090 --reload

# 前端（代理到 8090）
cd frontend && npm install && npm run dev     # http://localhost:5173

# 评估模型回归测试
cd backend && .venv/bin/python test_assessment.py
```

设计令牌：暖纸底 `#f3f2ec`、玉石绿 `#6bd1a8` / `#146b57`、深墨 `#0e1210`，见 `frontend/src/styles/tokens.css`。

---

## 文档

| 文档 | 内容 |
|---|---|
| [docs/deploy.md](docs/deploy.md) | 部署步骤、root 必要性分析、非 root 影响矩阵 |
| [docs/assessment-design.md](docs/assessment-design.md) | 资源评估：占用分类、压力定级、推荐组合 |
| [docs/gpu-support.md](docs/gpu-support.md) | 三厂商检测逻辑、运行时映射、多卡与未知卡处理 |
| [docs/sources.md](docs/sources.md) | 五域选源机制、评分公式、实测数据与已知限制 |
| [docs/logo-spec.md](docs/logo-spec.md) | 服务 logo 的来源、缺失说明与外观规范 |

---

## 许可证

本项目采用 **Apache License 2.0** 许可，完整协议文本见 [LICENSE](LICENSE)。

```
Copyright 2026 AI Panel contributors

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

### 版权说明

- 如需以个人或组织名义声明版权，请将上述 `Copyright` 行替换为 `Copyright 2026 <你的名称>`，并同步修改 [NOTICE](NOTICE)。
- 分发本软件或其衍生作品时，须保留 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)，并在修改过的文件中标注变更。
- Apache 2.0 附带专利授权条款，同时要求使用者不得暗示获得商标许可。

### 第三方组件

本面板在安装服务时会下载第三方软件，其许可证由各自项目决定，不受本项目许可证约束。服务目录中的每一项均标注了上游仓库地址，使用前请自行确认其许可条款。
