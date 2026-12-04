"""textkit — small text utilities shared by the platform's ops tooling."""
from .durations import UNIT_SECONDS, format_duration, humanize, parse_duration
from .slug import is_slug, slugify
from .wrap import wrap_paragraphs

__version__ = "2.7.3"
__all__ = [
    "UNIT_SECONDS",
    "format_duration",
    "humanize",
    "is_slug",
    "parse_duration",
    "slugify",
    "wrap_paragraphs",
]
