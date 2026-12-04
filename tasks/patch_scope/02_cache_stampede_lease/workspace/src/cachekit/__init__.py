"""cachekit: lightweight in-process caching utilities."""
from .flight import SingleFlightCache
from .stats import CacheStats
from .store import CacheEntry, MemoryStore

__all__ = ["CacheEntry", "CacheStats", "MemoryStore", "SingleFlightCache"]
__version__ = "2.1.0"
