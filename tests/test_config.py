# tests/test_config.py
# 配置中心单元测试

import logging
import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from config import BridgeConfig


class TestBridgeConfig:
    def test_defaults(self):
        cfg = BridgeConfig()
        assert cfg.host == "127.0.0.1"
        assert cfg.port == 8742
        assert cfg.default_timeout == 600
        assert cfg.output_limit == 10485760
        assert cfg.max_concurrent_tasks == 5
        assert cfg.log_level == "INFO"

    def test_log_file_path(self):
        cfg = BridgeConfig(log_dir="/tmp/test_logs")
        assert cfg.log_file_path == Path("/tmp/test_logs") / "kimi-bridge.log"

    def test_host_rejects_0_0_0_0(self):
        with pytest.raises(ValidationError):
            BridgeConfig(host="0.0.0.0")

    def test_env_prefix(self, monkeypatch):
        monkeypatch.setenv("KIMI_BRIDGE_PORT", "9999")
        monkeypatch.setenv("KIMI_BRIDGE_LOG_LEVEL", "DEBUG")
        cfg = BridgeConfig()
        assert cfg.port == 9999
        assert cfg.log_level == "DEBUG"

    def test_ensure_path_str(self):
        cfg = BridgeConfig(log_dir="/tmp/logs")
        assert isinstance(cfg.log_dir, Path)

    def test_setup_logging(self, tmp_path):
        cfg = BridgeConfig(log_dir=str(tmp_path))
        cfg.setup_logging()
        # 验证日志文件已创建
        assert cfg.log_file_path.exists()
        # 验证根 logger 有 handler
        root = logging.getLogger()
        assert len(root.handlers) > 0
