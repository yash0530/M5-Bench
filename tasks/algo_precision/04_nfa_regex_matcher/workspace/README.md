# nfaregex

Guaranteed $O(|\text{text}| \cdot |\text{pattern}|)$ Thompson NFA regular
expression matcher in pure Python stdlib.

## Supported Syntax

* **Literals**: ordinary characters match themselves.
* **Escapes**:
  * `\d` (`0-9`), `\w` (`a-zA-Z0-9_`), `\s` (`[ \t\n\r\f\v]`), `\n`, `\t`, `\r`.
  * `\<c>` for metacharacters (`\*`, `\+`, `\?`, `\|`, `\.`, `\(`, `\)`, `\[`, `\]`, `\\`, `\^`, `\$`, `\-`, etc.) matches literal `<c>`.
  * Trailing lone `\` raises `RegexSyntaxError`.
* **Wildcard**: `.` matches any single character **except** `"\n"`.
* **Anchors**: `^` matches only at index `0` of `text`; `$` matches only at index `len(text)`.
* **Character classes `[...]`**:
  * Leading `^` negates the class (e.g. `[^a-z]` matches any char not in `a..z`, including `"\n"`).
  * `^` anywhere after the first character inside `[...]` is a literal `'^'` (e.g. `[a-z^]`).
  * Leading `]` (right after `[` or `[^`) is a literal `']'` (e.g. `[]a]`, `[^]a]`).
  * Leading or trailing `-` (`[-a]`, `[a-]`) is a literal `'-'`.
  * Ranges `a-z` match inclusive code points; reversed range (`[z-a]`) or unclosed `[` raises `RegexSyntaxError`.
  * Inside `[...]`, `\d`, `\w`, `\s`, `\n`, `\t`, `\r`, and `\<c>` are supported; `\d`, `\w`, `\s` cannot be endpoints of a `-` range (`RegexSyntaxError`).
* **Grouping & Precedence**: `(...)` grouping, postfix quantifiers `*` (0+), `+` (1+), `?` (0 or 1), implicit concatenation, and alternation `|` (empty branches allowed, e.g. `(a|)`).
* **Invalid syntax**: unmatched `(` or `)`, missing atom before `*`/`+`/`?`, stacked quantifiers (`a**`, `a+?`), or quantified anchors (`^*`, `$+`) raise `RegexSyntaxError` (subclass of `ValueError`).

## Public API

* `RegexSyntaxError`
* `compile_regex(pattern: str) -> Pattern`
* `Pattern.fullmatch(text: str) -> bool` — entire `text` matches `pattern`.
* `Pattern.match(text: str) -> bool` — some prefix `text[:j]` matches `pattern`.
* `Pattern.search(text: str) -> bool` — some substring `text[i:j]` matches `pattern`.
* Module-level helpers: `fullmatch(pattern, text)`, `match(pattern, text)`, `search(pattern, text)`.

## Complexity Guarantee

All matching operations (`fullmatch`, `match`, `search`) must run in
$O(|\text{text}| \cdot |\text{pattern}|)$ worst-case time without exponential
backtracking (e.g., `(a+)+b` on `"a" * 5000 + "c"` must finish in milliseconds).
