# textkit 2.7.4 patch: fix `parse_duration`

Bug report TK-102 from the scheduler team:

> `parse_duration("250ms")` raises instead of returning a quarter second,
> `parse_duration("-1h30m")` returns -30 minutes instead of -90 minutes,
> `parse_duration("90")` (bare seconds, used all over old job configs) is
> rejected, `"1H30M"` is rejected, and nonsense like `"1m1m"` or `"30m1h"` is
> silently accepted.

The docstring of `parse_duration` in `textkit/durations.py` is the normative
grammar. Make the implementation conform to it exactly.

This is a 2.x **patch** release, so the change must be surgical:

* The only lines you may change are inside the body of `parse_duration`,
  below its docstring. Its signature and docstring stay byte-identical.
* Do not change anything else in `textkit/durations.py` — not the imports,
  not `_COMPONENT` / `UNIT_SECONDS` or other module-level code, not
  `format_duration` or `humanize`. If you need a regex or helper, define it
  locally inside `parse_duration`.
* `format_duration(timedelta(hours=1)) == "60m"` is a known, deliberately
  pinned behaviour (TK-88). Do not "fix" it.
* Do not modify any other file (tests, other modules, `pyproject.toml`,
  README) and do not add files or dependencies.
* `python3 -m unittest discover -s tests -t .` must keep passing.
