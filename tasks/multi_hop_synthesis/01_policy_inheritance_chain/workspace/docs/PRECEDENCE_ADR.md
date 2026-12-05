# ADR-014: Break-Glass Emergency Ticket Precedence & Immutable Denies

- **Date:** 2026-06-18
- **Status:** Accepted
- **Owners:** Security Architecture & Platform IAM

## Context

During Sev-1 production incidents, on-call engineers need deterministic emergency access (`BreakGlassTicket`) without mutating organization SCPs or role hierarchies. However, previous ad-hoc implementations allowed stale tickets, self-approved tickets, wildcard tickets, or overrides against regulatory `immutable=True` resource denies.

## Decision

1. A `BreakGlassTicket` is valid if and only if **ALL** five conditions hold:
   - `ticket.principal_id == request.principal.principal_id`
   - `ticket.approver_id != request.principal.principal_id` (no self-approval)
   - `ticket.exact_action == request.action` (exact match, case-normalized service prefix per `WILDCARD_MATCHING_SPEC.md` §2.1, **no wildcards allowed** — `*` or `?` in `exact_action` invalidates the ticket!)
   - `ticket.exact_resource == request.resource` (exact literal match, **no wildcards allowed** — `*`, `**`, or `?` in `exact_resource` invalidates the ticket!)
   - `request.timestamp_utc <= ticket.expires_at_utc` AND `request.mfa_verified is True`
2. **Precedence Scope**:
   - A valid `BreakGlassTicket` overrides non-immutable `DENY`s in identity/role policies, SCPs, and permission boundaries, and satisfies the allow requirement for that exact `(action, resource)` without requiring an identity/role ALLOW statement.
   - A valid `BreakGlassTicket` **MUST NOT** override any applicable `Effect.DENY` statement in `resource_policies` with `immutable=True` (regulatory/compliance lock, e.g. legal hold or PCI vault freeze).
3. **Auditability**:
   - When a valid ticket grants access, `EvaluationTrace.break_glass_used` MUST be `True` and `ticket.ticket_id` recorded in `audit_log.py`.
   - When an invalid ticket is presented, `EvaluationTrace.break_glass_used` MUST be `False` and `EvaluationTrace.rejected_break_glass_reason` must record why it was rejected before continuing normal evaluation.
