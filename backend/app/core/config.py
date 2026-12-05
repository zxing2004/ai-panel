"""应用配置。"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="AIPANEL_", extra="ignore")

    # —— 安全 ——
    secret_key: str = "change-me-in-production-please"
    access_token_expire_minutes: int = 60 * 12
    # 初始管理员（首次启动时创建，登录后应立即改密）
    admin_user: str = "admin"
    admin_password: str = "admin123"
    # 初始只读账号（可浏览服务与性能，无安装权限）
    viewer_user: str = "guest"
    viewer_password: str = "guest123"

    # —— 监听 ——
    host: str = "0.0.0.0"
    port: int = 8090

    # —— 存储 ——
    database_url: str = f"sqlite:///{BASE_DIR / 'data' / 'aipanel.db'}"
    runtime_dir: Path = BASE_DIR / "runtime"
    catalog_dir: Path = BASE_DIR / "app" / "catalog"

    # —— 安装根目录（应用、虚拟环境、模型） ——
    install_root: Path = Path.home() / "ai"

    # —— 特权执行 ——
    sudo_wrapper: Path = BASE_DIR / "scripts" / "privileged.sh"
    # dry_run=True 时只打印命令不执行，用于本地开发与演练
    dry_run: bool = False

    # —— 网络加速 ——
    # source_mode=auto：安装前实测各源，自动选最快（默认）
    # source_mode=fixed：严格使用下面的固定源，保证可复现
    source_mode: str = "auto"
    pypi_mirror: str = "https://mirrors.aliyun.com/pypi/simple/"
    rocm_index: str = "https://download.pytorch.org/whl/rocm7.2"
    hf_endpoint: str = "https://hf-mirror.com"
    # 选源结果缓存时长（秒），避免每次安装都重新探测
    source_cache_ttl: int = 600

    # —— 更新检查 ——
    update_check_interval_minutes: int = 360   # 后台检查周期
    auto_upgrade: bool = False                 # 全局开关：是否允许按服务配置自动升级

    # —— 自检与修复 ——
    health_interval_minutes: int = 5
    auto_repair: bool = False

    @property
    def apps_dir(self) -> Path:
        return self.install_root / "apps"

    @property
    def venvs_dir(self) -> Path:
        return self.install_root / "venvs"

    @property
    def models_dir(self) -> Path:
        return self.install_root / "models"

    @property
    def logs_dir(self) -> Path:
        return self.runtime_dir / "logs"


settings = Settings()
