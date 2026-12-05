# Segment DAG Dependency Expansion & Predicate Specification

**Status:** Normative  
**Applies to:** `src/prism_flag/segments.py`, `specs/segments.json`

## 1. Segment Structure & Evaluation Precedence

A `SegmentDefinition` defines:
- `segment_id: str`
- `included_ids: tuple[str, ...]`
- `excluded_ids: tuple[str, ...]`
- `include_segments: tuple[str, ...]`
- `exclude_segments: tuple[str, ...]`
- `include_mode: str` (`"ANY"` or `"ALL"`, default `"ANY"`)
- `rules: tuple[SegmentRule, ...]` (within a rule: `all_of` predicates; across rules: `ANY` rule matches)

For a given `(segment_id, request)` evaluated against `segments: dict[str, SegmentDefinition]`:

1. **Cycle Guard (Active DFS Stack)**:
   - Maintain `active_stack: set[str]` along the current recursion path.
   - If `segment_id in active_stack`: raise `SegmentCycleError`.
   - Note: diamond DAGs (`S1 -> S2 -> S4` and `S1 -> S3 -> S4`) are **valid**! Only back-edges into `active_stack` are cycles.
2. **Explicit Exclusions First (`excluded_ids`)**:
   - If `request.entity_id in seg.excluded_ids`: return `False`.
3. **Recursive Segment Exclusions (`exclude_segments`)**:
   - Evaluate every `ex_seg_id` in `seg.exclude_segments`.
   - **CRITICAL PRECEDENCE**: Even if `request.entity_id in seg.included_ids` OR `seg.rules` match, an `exclude_segments` match MUST still evaluate and return `False`! (Wait: let's make sure `excluded_ids` and `exclude_segments` BOTH beat `included_ids` and `include_segments` and `rules`! Yes: "exclusions always win"!)
4. **Explicit Inclusions (`included_ids`)**:
   - If `request.entity_id in seg.included_ids`: return `True`.
5. **Recursive Segment Inclusions (`include_segments`)**:
   - If `seg.include_segments` is non-empty:
     - `"ALL"`: all child segments must return `True`.
     - `"ANY"`: at least one child segment must return `True`.
     - If `include_segments` fails, return `False` (unless `seg.rules` also exists? Wait: let's be exact! When `include_segments` is specified AND `rules` is also specified: if `include_segments` is non-empty, `include_segments` AND `rules`? Or `include_segments` OR `rules`? Let's define it crisply:
       - A segment's dynamic criteria = `(include_segments_match if seg.include_segments else True) AND (rules_match if seg.rules else True)` when both are present, provided at least one of `include_segments` or `rules` is non-empty! If both `include_segments` and `rules` are empty, only `included_ids` can match -> return `False`.)
     - Let's verify: if `seg` has `include_segments=("enterprise-accounts",)` AND `rules=[country == "US"]`, then an entity must be in `"enterprise-accounts"` AND `country == "US"` (and NOT in `excluded_ids` or `exclude_segments`). If `seg` has ONLY `include_segments` and `rules=()`, `rules_match` is vacuously `True`, so `include_segments` alone decides. If `seg` has ONLY `rules` and `include_segments=()`, `include_segments_match` is vacuously `True`. That's clean, orthogonal, and 100% deterministic!

## 2. Predicate Operators (including `semver_gte` & `semver_lt`)

Supported leaf predicate operators on `request.attributes.get(pred.attribute)`:
- Missing or `None` attribute -> predicate returns `False` (for positive operators; for `not_in_list`, missing attribute returns `False` unless `allow_missing=True`).
- `eq`, `neq`, `in_list`, `not_in_list`, `numeric_between` (`[low, high]` inclusive), `regex_match` (`re.search`), `contains`.
- **`semver_gte` / `semver_lt`**:
  - Parses `"MAJOR.MINOR.PATCH[-PRERELEASE]"` (ignoring optional `+build` metadata per SemVer 2.0.0!).
  - Compares `(major: int, minor: int, patch: int)` numerically (so `"1.10.0" > "1.2.0"`!).
  - Prerelease precedence: a normal release (`1.2.0`) is strictly **greater** than a prerelease (`1.2.0-rc.1`). Two prereleases compare dot-separated identifiers numerically when both are digits, ASCII lexicographically otherwise (with numeric identifiers always lower precedence than non-numeric identifiers, and shorter tuple lower than longer when prefix-equal).
  - Malformed version string in `request.attributes` returns `False` (never crashes evaluation).

## 3. Worked Segment DAG & Exclusion Precedence Examples

1. **Diamond Segment DAG (`beta-enterprise`)**:
   - `beta-enterprise` includes `["enterprise-tier", "us-eu-regions"]` (`include_mode="ALL"`) and excludes `["sanctioned-orgs"]`.
   - `enterprise-tier` ALSO excludes `["sanctioned-orgs"]`.
   - Evaluating `beta-enterprise` visits `"sanctioned-orgs"` twice across two distinct branches of the DAG.
   - Because `"sanctioned-orgs"` is NOT an ancestor of itself (no back-edge in `active_stack`), `evaluate_segment` MUST succeed cleanly without raising `SegmentCycleError`!
2. **Exclusion Overrides Explicit Inclusion**:
   - Suppose `usr-embargo-9` is added to `beta-enterprise.included_ids` (or `usr-beta-override` has `country="XX"` matching `sanctioned-orgs`).
   - Because `exclude_segments` is checked **before** `included_ids`, `evaluate_segment("beta-enterprise", req, segments)` MUST return `False`!
3. **True Cycle Protection**:
   - If `seg_x` references `seg_y` (via `include_segments` or `exclude_segments`) and `seg_y` references `seg_x`, `evaluate_segment("seg_x", ...)` MUST raise `SegmentCycleError`.
