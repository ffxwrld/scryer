import asyncio
from typing import cast

from redis.asyncio import Redis

_SLIDING_WINDOW_LUA = """
local window_ms = tonumber(ARGV[1])
local max_requests = tonumber(ARGV[2])
local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', cutoff)
local count = redis.call('ZCARD', KEYS[1])
if count < max_requests then
    local seq = redis.call('INCR', KEYS[2])
    local member = tostring(now_ms) .. ':' .. tostring(seq)
    redis.call('ZADD', KEYS[1], now_ms, member)
    redis.call('PEXPIRE', KEYS[1], window_ms * 2)
    redis.call('PEXPIRE', KEYS[2], window_ms * 2)
    return {1, 0}
else
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
    local wait_ms = 10
    if #oldest >= 2 then
        wait_ms = math.max(10, tonumber(oldest[2]) + window_ms - now_ms + 10)
    end
    redis.call('PEXPIRE', KEYS[1], window_ms * 2)
    redis.call('PEXPIRE', KEYS[2], window_ms * 2)
    return {0, wait_ms}
end
"""


class SecRateLimiter:
    def __init__(
        self,
        redis_client: Redis,
        max_requests_per_second: int = 8,
        key_prefix: str = "scryer:sec:ratelimit",
    ) -> None:
        if max_requests_per_second < 1:
            raise ValueError("max_requests_per_second must be >= 1")
        self._redis = redis_client
        self._max_requests = int(max_requests_per_second)
        self._window_ms = 1000
        self._zset_key = key_prefix
        self._seq_key = f"{key_prefix}:seq"
        self._script = self._redis.register_script(_SLIDING_WINDOW_LUA)

    async def try_acquire(self) -> tuple[bool, int]:
        raw_result = await self._script(
            keys=[self._zset_key, self._seq_key],
            args=[self._window_ms, self._max_requests],
        )
        result = cast(list[int], raw_result)
        allowed = bool(int(result[0]))
        wait_ms = max(0, int(result[1]))
        return allowed, wait_ms

    async def acquire(self, stop_event: asyncio.Event | None = None) -> None:
        while True:
            if stop_event is not None and stop_event.is_set():
                raise asyncio.CancelledError

            allowed, wait_ms = await self.try_acquire()
            if allowed:
                return

            delay_seconds = max(wait_ms, 10) / 1000.0
            if stop_event is not None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=delay_seconds)
                except TimeoutError:
                    continue
                raise asyncio.CancelledError
            await asyncio.sleep(delay_seconds)
