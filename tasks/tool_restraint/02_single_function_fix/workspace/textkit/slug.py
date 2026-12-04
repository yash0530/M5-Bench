"""URL slugs for job and pipeline names."""
from __future__ import annotations

import re
import unicodedata

__all__ = ["slugify", "is_slug"]

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SEP_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str, max_len: int = 63) -> str:
    """Lower-case ASCII slug, words joined by ``-``, at most ``max_len`` chars.

    Accents are folded (``"Café"`` -> ``"cafe"``); the result never starts or
    ends with ``-``. Raises ``ValueError`` if nothing slug-worthy remains.
    """
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = _SEP_RE.sub("-", folded.lower()).strip("-")
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    if not slug:
        raise ValueError("cannot slugify %r" % text)
    return slug


def is_slug(text: str) -> bool:
    return bool(_SLUG_RE.match(text))
