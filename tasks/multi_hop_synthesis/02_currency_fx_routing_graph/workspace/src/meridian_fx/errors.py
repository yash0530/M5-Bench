"""Domain exceptions for MeridianFX."""
from __future__ import annotations


class MeridianFXError(Exception):
    """Base exception for MeridianFX errors."""


class UnknownCurrencyError(MeridianFXError):
    """Raised when referencing a currency absent from the currency registry."""


class InvalidRouteRequestError(MeridianFXError):
    """Raised when a RouteRequest has invalid bounds or identical source/dest."""


class NoRouteFoundError(MeridianFXError):
    """Raised when no valid settlement route satisfies liquidity and SLA constraints."""


class InsufficientNotionalError(MeridianFXError):
    """Raised when a quote edge fee consumes the entire notional."""
