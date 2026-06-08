# tests/conftest.py
# pytest 共享 fixtures

import asyncio
import pytest
import pytest_asyncio

# 设置默认的 asyncio 模式（pytest-asyncio >=0.21）
pytest_plugins = ("pytest_asyncio",)


def pytest_configure(config):
    config.option.asyncio_mode = "auto"


@pytest.fixture
def event_loop():
    """为每个测试创建新的事件循环"""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()
