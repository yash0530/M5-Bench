"""Pratt (top-down operator precedence) parser for calcsheet formulas.

Binding powers are ``(left_bp, right_bp)`` pairs; a higher number binds
tighter. An infix operator is consumed while its ``left_bp >= min_bp``; the
right-hand side is then parsed with ``min_bp = right_bp``.
"""
from __future__ import annotations

from .lexer import Token, tokenize
from .nodes import Binary, Call, Node, Num, Unary, Var


class ParseError(ValueError):
    def __init__(self, message: str, token: Token) -> None:
        super().__init__(f"{message} at offset {token.pos}")
        self.token = token


INFIX_BP: dict[str, tuple[int, int]] = {
    "+": (10, 11),
    "-": (10, 11),
    "*": (20, 21),
    "/": (20, 21),
    "%": (20, 21),
    # Right-associative (left_bp > right_bp): 2 ** 3 ** 2 == 2 ** (3 ** 2).
    "**": (31, 30),
}

# Right binding power used when parsing the operand of a prefix operator.
# As in Python, prefix +/- binds tighter than * / % but looser than the
# left side of **:  -2 ** 2 == -(2 ** 2)  and  -2 * 3 == (-2) * 3.
PREFIX_BP: dict[str, int] = {"+": 25, "-": 25}


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.i = 0

    def peek(self) -> Token:
        return self.tokens[self.i]

    def advance(self) -> Token:
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def expect(self, kind: str) -> Token:
        tok = self.peek()
        if tok.kind != kind:
            raise ParseError(f"expected {kind}, found {tok.kind} {tok.text!r}", tok)
        return self.advance()

    def parse(self) -> Node:
        node = self.expr(0)
        self.expect("EOF")
        return node

    def expr(self, min_bp: int) -> Node:
        lhs = self.prefix()
        while True:
            tok = self.peek()
            if tok.kind != "OP":
                break
            left_bp, right_bp = INFIX_BP[tok.text]
            if left_bp < min_bp:
                break
            self.advance()
            rhs = self.expr(right_bp)
            lhs = Binary(tok.text, lhs, rhs)
        return lhs

    def prefix(self) -> Node:
        tok = self.advance()
        if tok.kind == "OP" and tok.text in PREFIX_BP:
            operand = self.expr(PREFIX_BP[tok.text])
            return Unary(tok.text, operand)
        if tok.kind == "NUM":
            text = tok.text
            is_float = any(c in text for c in ".eE")
            return Num(float(text) if is_float else int(text))
        if tok.kind == "IDENT":
            if self.peek().kind == "LPAREN":
                self.advance()
                args: list[Node] = []
                if self.peek().kind != "RPAREN":
                    args.append(self.expr(0))
                    while self.peek().kind == "COMMA":
                        self.advance()
                        args.append(self.expr(0))
                self.expect("RPAREN")
                return Call(tok.text, tuple(args))
            return Var(tok.text)
        if tok.kind == "LPAREN":
            inner = self.expr(0)
            self.expect("RPAREN")
            return inner
        raise ParseError(f"unexpected {tok.kind} {tok.text!r}", tok)


def parse(src: str) -> Node:
    """Parse formula text into an AST."""
    return _Parser(tokenize(src)).parse()
