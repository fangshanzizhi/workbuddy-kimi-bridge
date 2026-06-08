import os
from pathlib import Path
from pydantic_settings import BaseSettings


class BridgeApiConfig(BaseSettings):
    host: str = "127.0.0.1"
    port: int = 8742
    core_addr: str = "127.0.0.1:50051"
    persist_path: Path = Path("/tmp/kimi_logs/sessions.json")
    max_concurrent_tasks: int = 5
    redis_url: str = ""
    log_level: str = "INFO"

    class Config:
        env_prefix = "BRIDGE_API_"
        case_sensitive = False
