import logging
import redis.asyncio as aioredis
from app.config import settings

logger = logging.getLogger(__name__)

_redis: aioredis.Redis | None = None


async def get_redis() -> aioredis.Redis | None:
    global _redis
    if _redis is None:
        try:
            client = aioredis.from_url(settings.REDIS_URL, decode_responses=True,
                                        socket_connect_timeout=1, socket_timeout=1)
            await client.ping()
            _redis = client
        except Exception:
            logger.warning("Redis unavailable — rate limiting and caching disabled")
            return None
    return _redis


async def close_redis():
    global _redis
    if _redis:
        try:
            await _redis.close()
        except Exception:
            pass
        _redis = None


async def check_rate_limit(user_id: int, action: str = "request") -> bool:
    """Returns True if allowed. Falls back to True (allow all) when Redis is down."""
    r = await get_redis()
    if r is None:
        return True
    try:
        key = f"rl:{user_id}:{action}"
        current = await r.incr(key)
        if current == 1:
            await r.expire(key, settings.RATE_LIMIT_WINDOW)
        return current <= settings.RATE_LIMIT_REQUESTS
    except Exception:
        return True


async def cache_set(key: str, value: str, ttl: int = 300):
    r = await get_redis()
    if r is None:
        return
    try:
        await r.setex(key, ttl, value)
    except Exception:
        pass


async def cache_get(key: str) -> str | None:
    r = await get_redis()
    if r is None:
        return None
    try:
        return await r.get(key)
    except Exception:
        return None


async def cache_delete(key: str):
    r = await get_redis()
    if r is None:
        return
    try:
        await r.delete(key)
    except Exception:
        pass
