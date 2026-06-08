# config.py
# 配置中心：环境变量读取、默认值、类型转换与校验

import logging
from pathlib import Path
from typing import Any, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BridgeConfig(BaseSettings):
    """Bridge 全局配置类，自动从环境变量读取"""

    model_config = SettingsConfigDict(
        env_prefix="KIMI_BRIDGE_",
        case_sensitive=False,
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8742
    log_dir: Path = Path("/tmp/kimi_logs")
    default_timeout: int = 600
    output_limit: int = 10485760  # 10MB
    max_concurrent_tasks: int = 5
    kimi_cli_path: str = "kimi"
    kimi_cli_args: list[str] = ["--wire"]
    cli_mode: str = "wire"  # wire | acp | agent
    kimi_agent_path: str = "kimi-agent"
    wire_version: str = "1.10"
    api_token: Optional[str] = None  # HTTP Bearer Token，为空则不启用认证
    log_level: str = "INFO"
    log_max_bytes: int = 10 * 1024 * 1024  # 10MB
    log_backup_count: int = 3
    watchdog_interval: int = 30
    sigkill_delay: int = 5

    @field_validator("log_dir", mode="before")
    @classmethod
    def ensure_path(cls, v: Any) -> Path:
        """确保 log_dir 为 Path 对象"""
        if isinstance(v, str):
            return Path(v)
        if isinstance(v, Path):
            return v
        return Path(str(v))

    @field_validator("host")
    @classmethod
    def validate_host(cls, v: str) -> str:
        """禁止绑定 0.0.0.0"""
        if v == "0.0.0.0":
            raise ValueError("host must not be 0.0.0.0 for security reasons")
        return v

    @property
    def log_file_path(self) -> Path:
        """日志文件完整路径"""
        return self.log_dir / "kimi-bridge.log"

    def setup_logging(self) -> None:
        """初始化日志模块：级别、文件路径、轮转策略"""
        self.log_dir.mkdir(parents=True, exist_ok=True)
        level = getattr(logging, self.log_level.upper(), logging.INFO)

        # 使用 RotatingFileHandler 限制单文件大小
        from logging.handlers import RotatingFileHandler

        file_handler = RotatingFileHandler(
            self.log_file_path,
            maxBytes=self.log_max_bytes,
            backupCount=self.log_backup_count,
            encoding="utf-8",
        )
        console_handler = logging.StreamHandler()

        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        )
        file_handler.setFormatter(formatter)
        console_handler.setFormatter(formatter)

        root_logger = logging.getLogger()
        root_logger.setLevel(level)
        # 避免重复添加 handler
        if not root_logger.handlers:
            root_logger.addHandler(file_handler)
            root_logger.addHandler(console_handler)
