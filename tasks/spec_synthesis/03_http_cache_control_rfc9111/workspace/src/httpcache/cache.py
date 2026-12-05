"""Stub interface for RFC 9111 HTTP caching and RFC 9110 ETag validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Mapping, Sequence


class CacheMode(StrEnum):
    PRIVATE = "private"
    SHARED = "shared"


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


@dataclass(frozen=True)
class CacheEntry:
    request_method: str
    url: str
    request_headers: dict[str, str]
    response: HttpResponse
    request_time: float
    response_time: float
    stored_at: float


@dataclass(frozen=True)
class CacheDecision:
    action: str
    response: HttpResponse | None = None
    age: float | None = None
    freshness_lifetime: float | None = None
    needs_revalidation: bool = False
    validation_headers: dict[str, str] = field(default_factory=dict)
    matched_entry: CacheEntry | None = None


def parse_cache_control(header_values: str | Sequence[str]) -> dict[str, str | None]:
    raise NotImplementedError("parse_cache_control is not yet implemented")


def compute_age(
    response_headers: Mapping[str, str],
    request_time: float,
    response_time: float,
    now: float,
) -> float:
    raise NotImplementedError("compute_age is not yet implemented")


def compute_freshness_lifetime(
    response_headers: Mapping[str, str],
    status: int,
    response_time: float,
    mode: CacheMode = CacheMode.SHARED,
) -> float | None:
    raise NotImplementedError("compute_freshness_lifetime is not yet implemented")


def compare_etags(etag1: str, etag2: str, *, strong: bool = True) -> bool:
    raise NotImplementedError("compare_etags is not yet implemented")


def evaluate_if_match(header_value: str | None, current_etag: str | None) -> bool:
    raise NotImplementedError("evaluate_if_match is not yet implemented")


def evaluate_if_none_match(header_value: str | None, current_etag: str | None) -> bool:
    raise NotImplementedError("evaluate_if_none_match is not yet implemented")


def evaluate_preconditions(
    method: str,
    request_headers: Mapping[str, str],
    current_etag: str | None,
) -> int | None:
    raise NotImplementedError("evaluate_preconditions is not yet implemented")


class HttpCache:
    """RFC 9111 HTTP cache state machine."""

    def __init__(self, mode: CacheMode = CacheMode.SHARED) -> None:
        raise NotImplementedError("HttpCache.__init__ is not yet implemented")

    def store(
        self,
        request: HttpRequest,
        response: HttpResponse,
        *,
        request_time: float,
        response_time: float,
    ) -> bool:
        raise NotImplementedError("HttpCache.store is not yet implemented")

    def lookup(self, request: HttpRequest, *, now: float) -> CacheDecision:
        raise NotImplementedError("HttpCache.lookup is not yet implemented")

    def apply_validation(
        self,
        request: HttpRequest,
        validation_response: HttpResponse,
        *,
        request_time: float,
        response_time: float,
    ) -> HttpResponse:
        raise NotImplementedError("HttpCache.apply_validation is not yet implemented")
