"""nfaregex: Guaranteed linear-time Thompson NFA regex matcher."""

from .matcher import Pattern, RegexSyntaxError, compile_regex, fullmatch, match, search

__all__ = [
    "Pattern",
    "RegexSyntaxError",
    "compile_regex",
    "fullmatch",
    "match",
    "search",
]
