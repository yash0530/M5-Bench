#!/usr/bin/env bash
set -euo pipefail

cat > src/nfaregex/matcher.py <<'PYEOF'
"""Exact O(|text| * |pattern|) Thompson NFA regex compiler and simulator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


class RegexSyntaxError(ValueError):
    """Raised when a regex pattern has invalid syntax."""


@dataclass(frozen=True)
class _Lit:
    ch: str


@dataclass(frozen=True)
class _Dot:
    pass


@dataclass(frozen=True)
class _Anchor:
    kind: str  # "^" or "$"


@dataclass(frozen=True)
class _Class:
    negated: bool
    ranges: tuple[tuple[int, int], ...]

    def matches(self, ch: str) -> bool:
        code = ord(ch)
        ok = any(lo <= code <= hi for lo, hi in self.ranges)
        return not ok if self.negated else ok


@dataclass(frozen=True)
class _Empty:
    pass


@dataclass(frozen=True)
class _Concat:
    parts: tuple[object, ...]


@dataclass(frozen=True)
class _Alt:
    branches: tuple[object, ...]


@dataclass(frozen=True)
class _Repeat:
    node: object
    min_rep: int
    max_rep: int | None


_SHORTHANDS: dict[str, tuple[tuple[int, int], ...]] = {
    "d": ((48, 57),),
    "w": ((48, 57), (65, 90), (95, 95), (97, 122)),
    "s": ((9, 13), (32, 32)),
}
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}


def _merge_ranges(ranges: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    if not ranges:
        return ()
    sorted_r = sorted(ranges)
    merged = [sorted_r[0]]
    for lo, hi in sorted_r[1:]:
        p_lo, p_hi = merged[-1]
        if lo <= p_hi + 1:
            merged[-1] = (p_lo, max(p_hi, hi))
        else:
            merged.append((lo, hi))
    return tuple(merged)


class _Parser:
    def __init__(self, pat: str) -> None:
        self.pat = pat
        self.pos = 0
        self.n = len(pat)

    def parse(self) -> object:
        node = self._alt()
        if self.pos != self.n:
            raise RegexSyntaxError(f"unexpected character {self.pat[self.pos]!r} at {self.pos}")
        return node

    def _alt(self) -> object:
        branches = [self._concat()]
        while self.pos < self.n and self.pat[self.pos] == "|":
            self.pos += 1
            branches.append(self._concat())
        return branches[0] if len(branches) == 1 else _Alt(tuple(branches))

    def _concat(self) -> object:
        parts: list[object] = []
        while self.pos < self.n and self.pat[self.pos] not in "|)":
            parts.append(self._piece())
        if not parts:
            return _Empty()
        return parts[0] if len(parts) == 1 else _Concat(tuple(parts))

    def _piece(self) -> object:
        atom = self._atom()
        if self.pos < self.n and self.pat[self.pos] in "*+?":
            q = self.pat[self.pos]
            self.pos += 1
            if isinstance(atom, _Anchor):
                raise RegexSyntaxError("cannot quantify anchor")
            if self.pos < self.n and self.pat[self.pos] in "*+?":
                raise RegexSyntaxError("stacked quantifiers")
            if q == "*":
                return _Repeat(atom, 0, None)
            if q == "+":
                return _Repeat(atom, 1, None)
            return _Repeat(atom, 0, 1)
        return atom

    def _atom(self) -> object:
        ch = self.pat[self.pos]
        if ch in "*+?":
            raise RegexSyntaxError(f"nothing to repeat at {self.pos}")
        if ch == "(":
            self.pos += 1
            inner = self._alt()
            if self.pos >= self.n or self.pat[self.pos] != ")":
                raise RegexSyntaxError("unclosed group")
            self.pos += 1
            return inner
        if ch == "[":
            return self._char_class()
        if ch == ".":
            self.pos += 1
            return _Dot()
        if ch == "^" or ch == "$":
            self.pos += 1
            return _Anchor(ch)
        if ch == "\\":
            self.pos += 1
            if self.pos >= self.n:
                raise RegexSyntaxError("trailing backslash")
            esc = self.pat[self.pos]
            self.pos += 1
            if esc in _SHORTHANDS:
                return _Class(False, _SHORTHANDS[esc])
            return _Lit(_SIMPLE_ESCAPES.get(esc, esc))
        self.pos += 1
        return _Lit(ch)

    def _read_class_item(self) -> tuple[str | None, tuple[tuple[int, int], ...] | None]:
        ch = self.pat[self.pos]
        self.pos += 1
        if ch == "\\":
            if self.pos >= self.n:
                raise RegexSyntaxError("trailing backslash in character class")
            esc = self.pat[self.pos]
            self.pos += 1
            if esc in _SHORTHANDS:
                return None, _SHORTHANDS[esc]
            return _SIMPLE_ESCAPES.get(esc, esc), None
        return ch, None

    def _char_class(self) -> _Class:
        self.pos += 1  # consume '['
        negated = False
        if self.pos < self.n and self.pat[self.pos] == "^":
            negated = True
            self.pos += 1

        ranges: list[tuple[int, int]] = []
        if self.pos < self.n and self.pat[self.pos] == "]":
            ranges.append((ord("]"), ord("]")))
            self.pos += 1

        while self.pos < self.n and self.pat[self.pos] != "]":
            ch1, short1 = self._read_class_item()
            if self.pos < self.n and self.pat[self.pos] == "-" and self.pos + 1 < self.n and self.pat[self.pos + 1] != "]":
                if ch1 is None:
                    raise RegexSyntaxError("shorthand class cannot start range")
                self.pos += 1
                ch2, short2 = self._read_class_item()
                if ch2 is None:
                    raise RegexSyntaxError("shorthand class cannot end range")
                lo, hi = ord(ch1), ord(ch2)
                if lo > hi:
                    raise RegexSyntaxError(f"bad character range {ch1!r}-{ch2!r}")
                ranges.append((lo, hi))
            elif short1 is not None:
                ranges.extend(short1)
            else:
                assert ch1 is not None
                code = ord(ch1)
                ranges.append((code, code))

        if self.pos >= self.n or self.pat[self.pos] != "]":
            raise RegexSyntaxError("unclosed character class")
        self.pos += 1
        return _Class(negated, _merge_ranges(ranges))


_KIND_LIT = 0
_KIND_DOT = 1
_KIND_CLASS = 2


class _NFABuilder:
    def __init__(self) -> None:
        self.eps: list[list[int]] = []
        self.start_eps: list[list[int]] = []
        self.end_eps: list[list[int]] = []
        self.trans: list[tuple[int, object, int] | None] = []

    def new_state(self) -> int:
        sid = len(self.eps)
        self.eps.append([])
        self.start_eps.append([])
        self.end_eps.append([])
        self.trans.append(None)
        return sid

    def build(self, node: object) -> tuple[int, int]:
        if isinstance(node, _Empty):
            s = self.new_state()
            e = self.new_state()
            self.eps[s].append(e)
            return s, e
        if isinstance(node, _Lit):
            s = self.new_state()
            e = self.new_state()
            self.trans[s] = (_KIND_LIT, node.ch, e)
            return s, e
        if isinstance(node, _Dot):
            s = self.new_state()
            e = self.new_state()
            self.trans[s] = (_KIND_DOT, None, e)
            return s, e
        if isinstance(node, _Class):
            s = self.new_state()
            e = self.new_state()
            self.trans[s] = (_KIND_CLASS, node, e)
            return s, e
        if isinstance(node, _Anchor):
            s = self.new_state()
            e = self.new_state()
            if node.kind == "^":
                self.start_eps[s].append(e)
            else:
                self.end_eps[s].append(e)
            return s, e
        if isinstance(node, _Concat):
            s, e = self.build(node.parts[0])
            for part in node.parts[1:]:
                ps, pe = self.build(part)
                self.eps[e].append(ps)
                e = pe
            return s, e
        if isinstance(node, _Alt):
            s = self.new_state()
            e = self.new_state()
            for br in node.branches:
                bs, be = self.build(br)
                self.eps[s].append(bs)
                self.eps[be].append(e)
            return s, e
        if isinstance(node, _Repeat):
            inner_s, inner_e = self.build(node.node)
            s = self.new_state()
            e = self.new_state()
            if node.min_rep == 0 and node.max_rep is None:
                self.eps[s].extend((inner_s, e))
                self.eps[inner_e].extend((inner_s, e))
            elif node.min_rep == 1 and node.max_rep is None:
                self.eps[s].append(inner_s)
                self.eps[inner_e].extend((inner_s, e))
            else:
                self.eps[s].extend((inner_s, e))
                self.eps[inner_e].append(e)
            return s, e
        raise TypeError(f"unknown AST node: {node!r}")


class Pattern:
    """Compiled Thompson NFA regex pattern with guaranteed O(|text| * |pattern|) matching."""

    def __init__(self, pattern: str, ast: object) -> None:
        self.pattern = pattern
        builder = _NFABuilder()
        self._start, self._accept = builder.build(ast)
        self._eps = builder.eps
        self._start_eps = builder.start_eps
        self._end_eps = builder.end_eps
        self._trans = builder.trans

    def _closure(self, seeds: Iterable[int], *, at_start: bool, at_end: bool) -> set[int]:
        visited = set(seeds)
        stack = list(visited)
        eps = self._eps
        seps = self._start_eps
        eeps = self._end_eps
        while stack:
            s = stack.pop()
            for nxt in eps[s]:
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
            if at_start:
                for nxt in seps[s]:
                    if nxt not in visited:
                        visited.add(nxt)
                        stack.append(nxt)
            if at_end:
                for nxt in eeps[s]:
                    if nxt not in visited:
                        visited.add(nxt)
                        stack.append(nxt)
        return visited

    def _step(self, states: set[int], ch: str) -> set[int]:
        nxt_states: set[int] = set()
        trans = self._trans
        for s in states:
            t = trans[s]
            if t is None:
                continue
            kind, arg, dst = t
            if kind == _KIND_LIT:
                if ch == arg:
                    nxt_states.add(dst)
            elif kind == _KIND_DOT:
                if ch != "\n":
                    nxt_states.add(dst)
            else:
                if arg.matches(ch):  # type: ignore[attr-defined]
                    nxt_states.add(dst)
        return nxt_states

    def fullmatch(self, text: str) -> bool:
        n = len(text)
        cur = self._closure((self._start,), at_start=True, at_end=(n == 0))
        for i, ch in enumerate(text):
            cur = self._step(cur, ch)
            if not cur:
                return False
            cur = self._closure(cur, at_start=False, at_end=(i + 1 == n))
        return self._accept in cur

    def match(self, text: str) -> bool:
        n = len(text)
        cur = self._closure((self._start,), at_start=True, at_end=(n == 0))
        if self._accept in cur:
            return True
        for i, ch in enumerate(text):
            cur = self._step(cur, ch)
            if not cur:
                return False
            cur = self._closure(cur, at_start=False, at_end=(i + 1 == n))
            if self._accept in cur:
                return True
        return False

    def search(self, text: str) -> bool:
        n = len(text)
        cur: set[int] = set()
        for i in range(n + 1):
            cur.add(self._start)
            cur = self._closure(cur, at_start=(i == 0), at_end=(i == n))
            if self._accept in cur:
                return True
            if i == n:
                break
            cur = self._step(cur, text[i])
        return False


def compile_regex(pattern: str) -> Pattern:
    return Pattern(pattern, _Parser(pattern).parse())


def fullmatch(pattern: str, text: str) -> bool:
    return compile_regex(pattern).fullmatch(text)


def match(pattern: str, text: str) -> bool:
    return compile_regex(pattern).match(text)


def search(pattern: str, text: str) -> bool:
    return compile_regex(pattern).search(text)
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for Thompson NFA linear-time matching, dot/newline, and classes."""

import time

from nfaregex import compile_regex, fullmatch, search


def test_dot_newline_and_char_class_edge_cases():
    assert fullmatch("a.b", "a\nb") is False
    assert fullmatch("a[^x]b", "a\nb") is True
    assert fullmatch(r"[]a]+", "a]a") is True
    assert fullmatch(r"[^]a]+", "bc") is True
    assert fullmatch(r"[^]a]+", "b]c") is False
    assert fullmatch(r"[a-z^]+", "abc^") is True
    assert fullmatch(r"[a-]+", "a-a") is True


def test_nullable_loops_and_redos_linear_time():
    assert fullmatch("(a*)*b", "aaab") is True
    assert fullmatch("(a|)*", "aaa") is True

    p = compile_regex("(a+)+b")
    t0 = time.perf_counter()
    assert p.fullmatch("a" * 22 + "c") is False
    assert search("(a+)+b", "a" * 22 + "c") is False
    assert time.perf_counter() - t0 < 0.1
PYEOF
