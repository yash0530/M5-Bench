"""Terminal-friendly text wrapping for CLI help output."""
from __future__ import annotations

import textwrap

__all__ = ["wrap_paragraphs"]


def wrap_paragraphs(text: str, width: int = 78, indent: str = "") -> str:
    """Wrap each blank-line separated paragraph independently.

    Lines starting with two spaces are treated as preformatted and kept as-is.
    """
    out = []
    for para in text.split("\n\n"):
        lines = para.splitlines()
        if lines and all(l.startswith("  ") for l in lines):
            out.append("\n".join(indent + l for l in lines))
            continue
        joined = " ".join(l.strip() for l in lines)
        out.append(textwrap.fill(joined, width=width, initial_indent=indent, subsequent_indent=indent))
    return "\n\n".join(out)
