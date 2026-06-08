#!/usr/bin/env python3
# kimi-bridge.py
# 入口脚本：解析配置并启动 uvicorn

import uvicorn
from config import BridgeConfig
from main import create_app


def main() -> None:
    config = BridgeConfig()
    app = create_app(config)
    uvicorn.run(
        app,
        host=config.host,
        port=config.port,
        log_level=config.log_level.lower(),
    )


if __name__ == "__main__":
    main()
