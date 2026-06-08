import Redis from 'ioredis';

const REDIS_URL = process.env.REDIS_URL || 'redis://localhost:6379';

export function createRedisSubscriber() {
  const redis = new Redis(REDIS_URL);

  redis.on('error', (err) => {
    console.error('[redis] error:', err.message);
  });

  redis.on('connect', () => {
    console.log('[redis] subscriber connected');
  });

  return redis;
}
