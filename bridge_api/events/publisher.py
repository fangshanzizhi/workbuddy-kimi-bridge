import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class EventPublisher:
    """
    将事件发布到 Redis（如果配置了）。
    如果没有 Redis，事件仅内部处理，不报错。
    """

    def __init__(self, redis_url: Optional[str] = None):
        self.redis_url = redis_url
        self._redis = None
        if redis_url:
            try:
                import redis as redis_lib

                self._redis = redis_lib.from_url(redis_url)
                self._redis.ping()
                logger.info("Redis publisher connected: %s", redis_url)
            except Exception as e:
                logger.warning("Redis connection failed: %s", e)
                self._redis = None

    async def publish(self, event_type: str, payload: dict) -> bool:
        if self._redis is None:
            return False
        try:
            message = json.dumps({"type": event_type, **payload})
            self._redis.publish("bridge:events", message)
            return True
        except Exception as e:
            logger.warning("Redis publish failed: %s", e)
            return False
