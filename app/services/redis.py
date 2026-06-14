import redis.asyncio as aioredis
from app.config import settings

_redis: aioredis.Redis | None = None


async def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis


async def close_redis():
    global _redis
    if _redis:
        await _redis.close()
        _redis = None


async def check_rate_limit(user_id: int, action: str = "request") -> bool:
    """Returns True if allowed, False if rate limited."""
    r = await get_redis()
    key = f"rl:{user_id}:{action}"
    current = await r.incr(key)
    if current == 1:
        await r.expire(key, settings.RATE_LIMIT_WINDOW)
    return current <= settings.RATE_LIMIT_REQUESTS


async def cache_set(key: str, value: str, ttl: int = 300):
    r = await get_redis()
    await r.setex(key, ttl, value)


async def cache_get(key: str) -> str | None:
    r = await get_redis()
    return await r.get(key)


async def cache_delete(key: str):
    r = await get_redis()
    await r.delete(key)
