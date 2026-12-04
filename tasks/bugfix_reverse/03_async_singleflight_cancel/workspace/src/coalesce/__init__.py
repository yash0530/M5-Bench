"""coalesce: single-flight TTL caching for asyncio services."""
from .cache import CoalescingCache
from .stats import CacheStats

__all__ = ["CacheStats", "CoalescingCache"]
__version__ = "1.3.0"
