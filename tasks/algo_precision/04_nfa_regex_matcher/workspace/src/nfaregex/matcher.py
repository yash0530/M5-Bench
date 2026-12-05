"""Regex compiler and matcher (buggy naive recursive backtracking initial implementation)."""

from __future__ import annotations

from dataclasses import dataclass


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
    chars: frozenset[str]
    ranges: tuple[tuple[int, int], ...]

    def matches(self, ch: str) -> bool:
        code = ord(ch)
        ok = ch in self.chars or any(lo <= code <= hi for lo, hi in self.ranges)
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
                return _Class(False, frozenset(), _SHORTHANDS[esc])
            return _Lit(_SIMPLE_ESCAPES.get(esc, esc))
        self.pos += 1
        return _Lit(ch)

    def _char_class(self) -> _Class:
        self.pos += 1
        # Bug 1: treats any ^ before ] as negation if first, and skips leading ] bug
        negated = False
        chars: set[str] = set()
        ranges: list[tuple[int, int]] = []
        if self.pos < self.n and self.pat[self.pos] == "^":
            negated = True
            self.pos += 1
        while self.pos < self.n and self.pat[self.pos] != "]":
            c = self.pat[self.pos]
            self.pos += 1
            if c == "\\":
                if self.pos >= self.n:
                    raise RegexSyntaxError("trailing backslash in class")
                esc = self.pat[self.pos]
                self.pos += 1
                if esc in _SHORTHANDS:
                    ranges.extend(_SHORTHANDS[esc])
                    continue
                c = _SIMPLE_ESCAPES.get(esc, esc)
            # Bug 2: forgets trailing '-' literal handling and allows '^' bugs
            if self.pos + 1 < self.n and self.pat[self.pos] == "-" and self.pat[self.pos + 1] != "]":
                self.pos += 1
                hi = self.pat[self.pos]
                self.pos += 1
                if ord(c) > ord(hi):
                    raise RegexSyntaxError("reversed range")
                ranges.append((ord(c), ord(hi)))
            else:
                chars.add(c)
        if self.pos >= self.n or self.pat[self.pos] != "]":
            raise RegexSyntaxError("unclosed character class")
        self.pos += 1
        return _Class(negated, frozenset(chars), tuple(ranges))


def _bt_match(node: object, text: str, pos: int) -> list[int]:
    """Naive recursive backtracking (exponential blowup on ReDoS, crashes on nullable loops)."""
    n = len(text)
    if isinstance(node, _Empty):
        return [pos]
    if isinstance(node, _Lit):
        return [pos + 1] if pos < n and text[pos] == node.ch else []
    if isinstance(node, _Dot):
        # Bug 3: matches '\n' too!
        return [pos + 1] if pos < n else []
    if isinstance(node, _Anchor):
        if node.kind == "^":
            return [pos] if pos == 0 else []
        return [pos] if pos == n else []
    if isinstance(node, _Class):
        return [pos + 1] if pos < n and node.matches(text[pos]) else []
    if isinstance(node, _Alt):
        out: list[int] = []
        for b in node.branches:
            out.extend(_bt_match(b, text, pos))
        return out
    if isinstance(node, _Concat):
        positions = [pos]
        for p in node.parts:
            nxt: list[int] = []
            for cur in positions:
                nxt.extend(_bt_match(p, text, cur))
            positions = nxt
            if not positions:
                break
        return positions
    if isinstance(node, _Repeat):
        results: list[int] = []

        def rec(cur: int, count: int) -> None:
            if count >= node.min_rep:
                results.append(cur)
            if node.max_rep is not None and count >= node.max_rep:
                return
            for nxt in _bt_match(node.node, text, cur):
                rec(nxt, count + 1)

        rec(pos, 0)
        return results
    return []


class Pattern:
    def __init__(self, pattern: str, ast: object) -> None:
        self.pattern = pattern
        self._ast = ast

    def fullmatch(self, text: str) -> bool:
        return len(text) in _bt_match(self._ast, text, 0)

    def match(self, text: str) -> bool:
        return bool(_bt_match(self._ast, text, 0))

    def search(self, text: str) -> bool:
        for i in range(len(text) + 1):
            if _bt_match(self._ast, text, i):
                return True
        return False


def compile_regex(pattern: str) -> Pattern:
    return Pattern(pattern, _Parser(pattern).parse())


def fullmatch(pattern: str, text: str) -> bool:
    return compile_regex(pattern).fullmatch(text)


def match(pattern: str, text: str) -> bool:
    return compile_regex(pattern).match(text)


def search(pattern: str, text: str) -> bool:
    return compile_regex(pattern).search(text)
