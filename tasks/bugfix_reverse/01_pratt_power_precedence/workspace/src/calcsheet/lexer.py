"""Tokenizer for calcsheet formulas."""
from __future__ import annotations

from dataclasses import dataclass


class LexError(ValueError):
    def __init__(self, message: str, pos: int) -> None:
        super().__init__(f"{message} at offset {pos}")
        self.pos = pos


@dataclass(frozen=True)
class Token:
    kind: str  # NUM | IDENT | OP | LPAREN | RPAREN | COMMA | EOF
    text: str
    pos: int


# Longest operators first so "**" wins over "*".
_OPERATORS = ("**", "+", "-", "*", "/", "%")
_PUNCT = {"(": "LPAREN", ")": "RPAREN", ",": "COMMA"}


def _scan_number(src: str, i: int) -> int:
    n = len(src)
    seen_dot = False
    while i < n and (src[i].isdigit() or (src[i] == "." and not seen_dot)):
        seen_dot = seen_dot or src[i] == "."
        i += 1
    if i < n and src[i] in "eE":
        j = i + 1
        if j < n and src[j] in "+-":
            j += 1
        if j < n and src[j].isdigit():
            i = j
            while i < n and src[i].isdigit():
                i += 1
    return i


def tokenize(src: str) -> list[Token]:
    tokens: list[Token] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            end = _scan_number(src, i)
            tokens.append(Token("NUM", src[i:end], i))
            i = end
            continue
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (src[i].isalnum() or src[i] == "_"):
                i += 1
            tokens.append(Token("IDENT", src[start:i], start))
            continue
        if ch in _PUNCT:
            tokens.append(Token(_PUNCT[ch], ch, i))
            i += 1
            continue
        for op in _OPERATORS:
            if src.startswith(op, i):
                tokens.append(Token("OP", op, i))
                i += len(op)
                break
        else:
            raise LexError(f"unexpected character {ch!r}", i)
    tokens.append(Token("EOF", "", n))
    return tokens
