#!/usr/bin/env bash
# Oracle: run the shared load in its own Task, let callers await it through
# asyncio.shield() (so one caller's cancellation never cancels the load), do
# bookkeeping/caching in a done-callback that is identity-checked against the
# current in-flight entry (so invalidate() can detach a stale load), and add a
# reverse regression test.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

p = Path("src/coalesce/cache.py")
text = p.read_text()


def sub(old: str, new: str) -> None:
    global text
    assert text.count(old) == 1, old
    text = text.replace(old, new)


sub("import asyncio\nimport time\n", "import asyncio\nimport functools\nimport time\n")
sub("        self._inflight: dict[K, asyncio.Future] = {}\n",
    "        self._inflight: dict[K, asyncio.Task] = {}\n")
sub("    def invalidate(self, key: K) -> None:\n        self._entries.pop(key, None)\n",
    "    def invalidate(self, key: K) -> None:\n"
    "        self._entries.pop(key, None)\n"
    "        # Detach any in-flight load: current waiters still get its result, but\n"
    "        # _finish() will not cache it and the next get() starts a fresh load.\n"
    "        self._inflight.pop(key, None)\n")

start = text.index("        pending = self._inflight.get(key)\n")
text = text[:start] + '''        task = self._inflight.get(key)
        if task is not None:
            self.stats.coalesced += 1
        else:
            self.stats.misses += 1
            task = asyncio.ensure_future(self._load(loader))
            self._inflight[key] = task
            task.add_done_callback(functools.partial(self._finish, key))
        # shield(): cancelling this caller must not cancel the shared load.
        return await asyncio.shield(task)

    async def _load(self, loader: Loader) -> V:
        self.stats.loads += 1
        try:
            return await loader()
        except Exception:
            self.stats.errors += 1
            raise

    def _finish(self, key: K, task: asyncio.Task) -> None:
        # Always retrieve the outcome so an unobserved failure isn't logged as
        # "exception was never retrieved" when every caller was cancelled.
        failed = task.cancelled() or task.exception() is not None
        if self._inflight.get(key) is not task:
            return  # detached by invalidate(): never cache a stale result
        del self._inflight[key]
        if not failed:
            self._store(key, task.result())
'''
p.write_text(text)
PYEOF

cat > tests/test_cancellation.py <<'PYEOF'
"""Regression: a caller timing out must not cancel/poison the shared load."""
import asyncio

from coalesce import CoalescingCache


def test_leader_timeout_does_not_fail_followers_and_result_is_cached():
    async def main():
        gate = asyncio.Event()
        calls = 0

        async def loader():
            nonlocal calls
            calls += 1
            await gate.wait()
            return "fresh"

        cache = CoalescingCache(ttl=60)
        leader = asyncio.create_task(asyncio.wait_for(cache.get("tenant", loader), timeout=0.01))
        await asyncio.sleep(0)
        follower = asyncio.create_task(cache.get("tenant", loader))
        try:
            await leader
        except asyncio.TimeoutError:
            pass
        else:
            raise AssertionError("leader should have timed out")
        gate.set()
        assert await follower == "fresh"
        assert await cache.get("tenant", loader) == "fresh"
        assert calls == 1

    asyncio.run(main())


def test_load_completes_and_is_cached_after_all_callers_cancel():
    async def main():
        gate = asyncio.Event()

        async def loader():
            await gate.wait()
            return 42

        cache = CoalescingCache(ttl=60)
        caller = asyncio.create_task(cache.get("k", loader))
        await asyncio.sleep(0)
        caller.cancel()
        await asyncio.gather(caller, return_exceptions=True)
        assert caller.cancelled()
        gate.set()
        for _ in range(5):
            await asyncio.sleep(0)
        assert cache.peek("k") == 42

    asyncio.run(main())
PYEOF
