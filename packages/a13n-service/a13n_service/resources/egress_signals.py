"""ID-only wakeups; durable credential versions remain the synchronization source."""

import asyncio
import json

from redis.asyncio import Redis
from redis.exceptions import RedisError

CHANNEL = "a13n:egress-credentials"


async def notify(redis: Redis, credential_id: str, version: int) -> None:
    await _publish(redis, {"credential_id": credential_id, "version": version})


async def notify_store(redis: Redis, store_id: str) -> None:
    await _publish(redis, {"store_id": store_id})


async def _publish(redis: Redis, message: dict) -> None:
    try:
        async with asyncio.timeout(0.25):
            await redis.publish(CHANNEL, json.dumps(message))
    except (RedisError, TimeoutError):
        pass  # The active owner's periodic comparison repairs a lost notification.
