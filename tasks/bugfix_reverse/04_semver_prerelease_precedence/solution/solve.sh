#!/usr/bin/env bash
# Oracle: implement SemVer 2.0.0 §11.4 identifier precedence (numeric ids
# compare numerically, numeric < alphanumeric, alphanumerics compare in ASCII
# order, shorter prefix sorts first) in BOTH places that order pre-releases:
# Version._key (sorting / max) and ranges._cmp (comparator tests).
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path


def sub(path, old, new):
    p = Path(path)
    text = p.read_text()
    assert text.count(old) == 1, (path, old)
    p.write_text(text.replace(old, new))


sub("src/pinpoint/version.py",
    "class InvalidVersion(ValueError):\n    pass\n",
    "class InvalidVersion(ValueError):\n    pass\n\n\n"
    "def prerelease_key(ids: tuple[str, ...]) -> tuple[tuple[int, int | str], ...]:\n"
    "    \"\"\"Sort key for pre-release identifiers per SemVer 2.0.0 §11.4.\n\n"
    "    Numeric identifiers compare numerically and always rank below\n"
    "    alphanumeric ones; alphanumerics compare lexically in ASCII order; a\n"
    "    shorter list that is a prefix of a longer one ranks lower (tuple order).\n"
    "    \"\"\"\n"
    "    return tuple((0, int(i)) if i.isdigit() else (1, i) for i in ids)\n")
sub("src/pinpoint/version.py",
    "        return (self.core, not self.prerelease, self.prerelease)\n",
    "        return (self.core, not self.prerelease, prerelease_key(self.prerelease))\n")

sub("src/pinpoint/ranges.py",
    "from .version import InvalidVersion, Version\n",
    "from .version import InvalidVersion, Version, prerelease_key\n")
sub("src/pinpoint/ranges.py",
    "    for x, y in zip(a.prerelease, b.prerelease):\n"
    "        if x != y:\n"
    "            return -1 if x < y else 1\n"
    "    return -1 if len(a.prerelease) < len(b.prerelease) else 1\n",
    "    ka, kb = prerelease_key(a.prerelease), prerelease_key(b.prerelease)\n"
    "    if ka == kb:\n"
    "        return 0\n"
    "    return -1 if ka < kb else 1\n")
PYEOF

cat > tests/test_prerelease_precedence.py <<'PYEOF'
"""Regression: numeric pre-release identifiers must compare numerically."""
import random

from pinpoint import Version, max_satisfying, sort_versions

SPEC_CHAIN = [
    "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta",
    "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0",
]


def test_semver_spec_example_chain():
    shuffled = SPEC_CHAIN[:]
    random.Random(7).shuffle(shuffled)
    assert sort_versions(shuffled) == SPEC_CHAIN
    assert Version.parse("1.0.0-rc.2") < Version.parse("1.0.0-rc.10")


def test_numeric_identifiers_rank_below_alphanumeric():
    assert Version.parse("1.0.0-a.9") < Version.parse("1.0.0-a.-x")
    assert Version.parse("1.0.0-1") < Version.parse("1.0.0-0a")


def test_range_matching_uses_numeric_precedence():
    candidates = ["1.0.0-rc.1", "1.0.0-rc.2", "1.0.0-rc.9", "1.0.0-rc.10"]
    assert max_satisfying(candidates, ">=1.0.0-rc.2 <1.0.0") == "1.0.0-rc.10"
    assert max_satisfying(["1.2.3-beta.10"], "^1.2.3-beta.2") == "1.2.3-beta.10"
PYEOF
