"""Pick concrete versions for requirements from a package index."""
from __future__ import annotations

from typing import Iterable, Mapping

from .ranges import Range
from .version import InvalidVersion, Version


class ResolutionError(LookupError):
    pass


def parse_all(versions: Iterable[str], *, strict: bool = False) -> list[Version]:
    out = []
    for text in versions:
        try:
            out.append(Version.parse(text))
        except InvalidVersion:
            if strict:
                raise
    return out


def sort_versions(versions: Iterable[str], *, reverse: bool = False) -> list[str]:
    return [str(v) for v in sorted(parse_all(versions, strict=True), reverse=reverse)]


def max_satisfying(versions: Iterable[str], spec: str, *, include_prerelease: bool = False) -> str | None:
    rng = Range.parse(spec)
    best: Version | None = None
    for v in parse_all(versions):
        if rng.satisfied_by(v, include_prerelease=include_prerelease) and (best is None or v > best):
            best = v
    return None if best is None else str(best)


def resolve(index: Mapping[str, Iterable[str]], requirements: Mapping[str, str], *,
            include_prerelease: bool = False) -> dict[str, str]:
    pins: dict[str, str] = {}
    for name in sorted(requirements):
        spec = requirements[name]
        if name not in index:
            raise ResolutionError(f"{name}: not in index")
        hit = max_satisfying(index[name], spec, include_prerelease=include_prerelease)
        if hit is None:
            raise ResolutionError(f"{name}: no version satisfies {spec!r}")
        pins[name] = hit
    return pins
