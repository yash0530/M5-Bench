"""npm-style version ranges.

Grammar (subset of node-semver)::

    range     ::= set ( '||' set )*
    set       ::= hyphen | simple ( ' ' simple )*
    hyphen    ::= partial ' - ' partial
    simple    ::= ( '<' | '<=' | '>' | '>=' | '=' | '^' | '~' )? partial
    partial   ::= '*' | 'x' | N ( '.' (N|x) ( '.' (N|x) pre? )? )?

Pre-release gating (same as npm): a version with a pre-release tag satisfies a
comparator set only if some comparator in that set has a version with the same
``major.minor.patch`` *and* a pre-release tag — unless
``include_prerelease=True``. So ``>=1.0.0-rc.2 <1.0.0`` matches
``1.0.0-rc.3`` but ``^1.0.0`` never matches ``1.1.0-beta``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .version import InvalidVersion, Version

_PARTIAL = re.compile(
    r"^v?(?P<major>\*|x|X|\d+)"
    r"(?:\.(?P<minor>\*|x|X|\d+)"
    r"(?:\.(?P<patch>\*|x|X|\d+)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)?)?$"
)
_SIMPLE = re.compile(r"^(?P<op><=|>=|<|>|=|\^|~)?\s*(?P<rest>.+)$")


class InvalidRange(ValueError):
    pass


def _cmp(a: Version, b: Version) -> int:
    """Three-way precedence comparison (hot path: avoids building sort keys)."""
    if a.core != b.core:
        return -1 if a.core < b.core else 1
    if a.prerelease == b.prerelease:
        return 0
    if not a.prerelease:
        return 1
    if not b.prerelease:
        return -1
    for x, y in zip(a.prerelease, b.prerelease):
        if x != y:
            return -1 if x < y else 1
    return -1 if len(a.prerelease) < len(b.prerelease) else 1


@dataclass(frozen=True)
class Comparator:
    op: str  # one of < <= > >= =
    version: Version

    def test(self, v: Version) -> bool:
        c = _cmp(v, self.version)
        return {
            "<": c < 0,
            "<=": c <= 0,
            ">": c > 0,
            ">=": c >= 0,
            "=": c == 0,
        }[self.op]

    def __str__(self) -> str:
        return f"{'' if self.op == '=' else self.op}{self.version}"


ANY = (Comparator(">=", Version(0, 0, 0)),)


def _is_x(part: str | None) -> bool:
    return part is None or part in {"*", "x", "X"}


def _partial(text: str):
    m = _PARTIAL.match(text)
    if not m:
        raise InvalidRange(f"bad version in range: {text!r}")
    major, minor, patch = m["major"], m["minor"], m["patch"]
    pre = tuple(m["pre"].split(".")) if m["pre"] else ()
    nums = []
    for part in (major, minor, patch):
        if _is_x(part):
            break
        nums.append(int(part))
    if pre and len(nums) < 3:
        raise InvalidRange(f"pre-release requires a full version: {text!r}")
    return nums, pre


def _lower(nums: list[int], pre: tuple[str, ...]) -> Version:
    padded = (nums + [0, 0, 0])[:3]
    return Version(*padded, pre)


def _upper_exclusive(nums: list[int]) -> Version:
    """Smallest version above an x-range like ``1.2.x`` (as ``<V-0``)."""
    if len(nums) == 1:
        return Version(nums[0] + 1, 0, 0, ("0",))
    return Version(nums[0], nums[1] + 1, 0, ("0",))


def _simple(token: str) -> tuple[Comparator, ...]:
    m = _SIMPLE.match(token)
    if not m:
        raise InvalidRange(f"bad comparator: {token!r}")
    op, rest = m["op"] or "", m["rest"].strip()
    nums, pre = _partial(rest)

    if not nums:  # '*' / 'x'
        return ANY if op in ("", "=", ">=", "^", "~", "<=") else (Comparator("<", Version(0, 0, 0, ("0",))),)

    full = len(nums) == 3
    lo = _lower(nums, pre)

    if op == "^":
        if nums[0] > 0 or len(nums) == 1:
            hi = Version(nums[0] + 1, 0, 0, ("0",))
        elif len(nums) == 2 or nums[1] > 0:
            hi = Version(0, nums[1] + 1, 0, ("0",))
        else:
            hi = Version(0, 0, nums[2] + 1, ("0",))
        return (Comparator(">=", lo), Comparator("<", hi))
    if op == "~":
        if len(nums) == 1:
            hi = Version(nums[0] + 1, 0, 0, ("0",))
        else:
            hi = Version(nums[0], nums[1] + 1, 0, ("0",))
        return (Comparator(">=", lo), Comparator("<", hi))
    if not full:
        hi = _upper_exclusive(nums)
        if op in ("", "="):
            return (Comparator(">=", lo), Comparator("<", hi))
        if op == ">":
            return (Comparator(">=", hi),)
        if op == "<=":
            return (Comparator("<", hi),)
        return (Comparator(op, lo),)  # >= and < use the padded lower bound
    return (Comparator(op or "=", lo),)


def _hyphen(left: str, right: str) -> tuple[Comparator, ...]:
    lnums, lpre = _partial(left)
    rnums, rpre = _partial(right)
    lo = Comparator(">=", _lower(lnums, lpre))
    if len(rnums) == 3:
        hi = Comparator("<=", _lower(rnums, rpre))
    elif rnums:
        hi = Comparator("<", _upper_exclusive(rnums))
    else:
        return (lo,)
    return (lo, hi)


@dataclass(frozen=True)
class Range:
    sets: tuple[tuple[Comparator, ...], ...]
    raw: str

    @classmethod
    def parse(cls, text: str) -> "Range":
        sets = []
        for chunk in text.split("||"):
            chunk = " ".join(chunk.split())
            if not chunk:
                sets.append(ANY)
                continue
            hy = re.fullmatch(r"(\S+) - (\S+)", chunk)
            if hy:
                sets.append(_hyphen(hy[1], hy[2]))
                continue
            # allow ">= 1.2.3" with a space after the operator
            chunk = re.sub(r"(<=|>=|<|>|=|\^|~)\s+", r"\1", chunk)
            comps: list[Comparator] = []
            for token in chunk.split(" "):
                try:
                    comps.extend(_simple(token))
                except InvalidVersion as exc:  # pragma: no cover - defensive
                    raise InvalidRange(str(exc)) from exc
            sets.append(tuple(comps))
        return cls(tuple(sets), text)

    def satisfied_by(self, version: Version | str, *, include_prerelease: bool = False) -> bool:
        v = Version.parse(version) if isinstance(version, str) else version
        return any(_test_set(s, v, include_prerelease) for s in self.sets)

    def __str__(self) -> str:
        return " || ".join(" ".join(str(c) for c in s) for s in self.sets)


def _test_set(comps: tuple[Comparator, ...], v: Version, include_prerelease: bool) -> bool:
    if not all(c.test(v) for c in comps):
        return False
    if not v.prerelease or include_prerelease:
        return True
    return any(c.version.prerelease and c.version.core == v.core for c in comps)
