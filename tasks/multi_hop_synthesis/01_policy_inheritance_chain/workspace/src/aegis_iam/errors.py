"""Domain exceptions for AegisIAM."""
from __future__ import annotations


class AegisError(Exception):
    """Base error for AegisIAM policy engine failures."""


class HierarchyCycleError(AegisError):
    """Raised when static role inheritance forms a cycle."""


class UnknownRoleError(AegisError):
    """Raised when referencing an undefined role identifier."""


class InvalidPatternError(AegisError):
    """Raised when a resource URN or action wildcard pattern is malformed."""


class ConditionEvaluationError(AegisError):
    """Raised when a policy condition uses an unknown operator or invalid policy literal."""


class OrgTreeError(AegisError):
    """Raised when the organization OU tree is malformed or cyclic."""
