"""Track Q — Zero-Noise Quantization Fidelity & Exactness Benchmark.

Measures pure weight-quantization information loss without ``T=1.0`` sampling
noise or wall-clock timeouts:

1. **40 deterministic greedy exact-match prompts** (``temperature=0.0``,
   ``seed=42``) across four coding-relevant domains (`code`, `math`, `schema`,
   `multihop` with ~12K–16K-token RULER-style multi-file code chains), graded by
   strict programmatic exact matchers / JSON schema validators.
2. **20 fast logit-probe prefixes** (`reasoning_effort="off"`, `max_tokens=16`,
   `logprobs=True, top_logprobs=20`) capturing exact next-token probability
   distributions so we can compute **KL divergence D_KL(P_ref || Q_quant)**,
   **Top-1 agreement**, **Top-5 overlap**, and **Mean NLL** against a high-bit
   reference (`qwen4-35b-a3b-oq8e`).
"""
from __future__ import annotations

import asyncio
import json
import math
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

from ..hardware import compute_swap_delta_mb
from ..schema import FidelityPromptResult, ModelSpec, write_json
from . import HostProbes, ServerLike, TelemetryPoller, chat_payload, results_dir


@dataclass
class FidelityConfig:
    reasoning_effort: str | None = "high"  # for code/math/multihop exact tasks
    preserve_thinking: bool | None = None
    max_tokens_reasoning: int = 8_192
    max_tokens_direct: int = 512
    probe_max_tokens: int = 16
    top_logprobs: int = 20
    seed: int = 42
    request_timeout_s: float = 600.0
    poll_interval_s: float = 0.5
    hard_stop_wired_gb: float = 47.5
    transport: httpx.AsyncBaseTransport | None = None
    probes: HostProbes = field(default_factory=HostProbes)


@dataclass(frozen=True)
class FidelityTask:
    prompt_id: str
    domain: str
    mode: str  # "greedy" | "logit_probe"
    messages: list[dict[str, str]]
    expected: str
    checker: Callable[[str], tuple[bool, float]]
    use_reasoning: bool = True


def _extract_last_line_or_answer(text: str) -> str:
    raw = (text or "").strip()
    m = re.search(r"ANSWER:\s*(.+)$", raw, re.IGNORECASE | re.MULTILINE)
    if m:
        return m.group(1).strip().strip("`").strip()
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    return lines[-1].strip("`").strip() if lines else ""


def _exact_norm(expected: str) -> Callable[[str], tuple[bool, float]]:
    exp = expected.strip()

    def _check(resp: str) -> tuple[bool, float]:
        got = _extract_last_line_or_answer(resp)
        ok = got == exp or got.rstrip(".") == exp
        return ok, 1.0 if ok else 0.0

    return _check


def _json_schema_checker(required: dict[str, Any]) -> Callable[[str], tuple[bool, float]]:
    def _check(resp: str) -> tuple[bool, float]:
        raw = (resp or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()
        try:
            obj = json.loads(raw)
        except ValueError:
            return False, 0.0
        if not isinstance(obj, dict):
            return False, 0.0
        for k, v in required.items():
            if k not in obj:
                return False, 0.0
            if isinstance(v, type):
                if v is int and isinstance(obj[k], bool):
                    return False, 0.0
                if not isinstance(obj[k], v):
                    return False, 0.0
            elif obj[k] != v:
                return False, 0.0
        return True, 1.0

    return _check


def _build_multihop_chain(seed: int, hops: int = 6, filler_modules: int = 75) -> tuple[str, str]:
    """Generate a ~12K–15K-token deterministic multi-file Python/config code chain."""
    rng = random.Random(seed)
    chain_vars = [f"svc_{chr(65 + i)}_{rng.randint(10, 99)}" for i in range(hops + 1)]
    offsets = [rng.randint(3, 19) for _ in range(hops)]
    base_val = rng.randint(100, 900)
    expected = base_val
    blocks: list[str] = []
    # Insert decoys plus scattered real chain links in deterministic shuffled order.
    links: list[tuple[int, str]] = []
    links.append((0, f"# src/core/seed_table.py\n{chain_vars[0]} = {base_val}\n"))
    for idx in range(hops):
        mult = 2 if idx % 2 == 0 else 1
        off = offsets[idx]
        expected = expected * mult + off
        expr = f"{chain_vars[idx]} * 2 + {off}" if mult == 2 else f"{chain_vars[idx]} + {off}"
        links.append((idx + 1, f"# src/services/hop_{idx + 1}.py\nfrom core import *\n{chain_vars[idx + 1]} = {expr}\n"))

    decoys: list[str] = []
    for j in range(filler_modules):
        dname = f"decoy_route_{j}_{rng.randint(1000, 9999)}"
        decoys.append(
            f"# src/generated/module_{j:03d}.py\n"
            f"class Handler{j}:\n"
            f"    \"\"\"Telemetry routing helper for shard {j} (non-authoritative).\"\"\"\n"
            f"    TIMEOUT_MS = {rng.randint(100, 5000)}\n"
            f"    WEIGHT = {rng.randint(1, 99)}\n"
            f"    def compute_{dname}(self, x: int) -> int:\n"
            f"        return (x * {rng.randint(2, 9)} + {rng.randint(1, 50)}) % 9973\n"
        )
    # Place real hops evenly across the filler modules.
    positions = sorted(rng.sample(range(filler_modules), len(links)))
    cursor = 0
    for pos, (_, code) in zip(positions, links):
        while cursor < pos:
            blocks.append(decoys[cursor])
            cursor += 1
        blocks.append(code)
    while cursor < filler_modules:
        blocks.append(decoys[cursor])
        cursor += 1
    doc = "\n".join(blocks)
    question = (
        f"Trace the exact integer value of `{chain_vars[-1]}` across the files above.\n"
        f"Reply with ONLY a single line in the exact format:\nANSWER: <integer>"
    )
    return doc + "\n\n" + question, str(expected)


def build_fidelity_tasks() -> list[FidelityTask]:
    """Deterministic 40-prompt exact-match suite + 20-prompt logit probe suite."""
    tasks: list[FidelityTask] = []

    # ---- Domain 1: Code Execution & Bug Diagnosis (10 greedy) ----
    code_cases = [
        ("c01_pratt", "In a Pratt parser where prefix unary `-` binds looser than infix `^` (bp 30 < 40, right-assoc `^`), what integer does `-2 ^ 3 ^ 2` evaluate to?", "-512"),
        ("c02_closure", "What does this Python print?\n`fns = [lambda x=i: x*i for i in range(4)]\nprint(sum(f() for f in fns))`", "18"),
        ("c03_sql_null", "In SQL 3-valued logic, given table T(id, k) = [(1, NULL), (2, 10)] and U(k) = [(NULL,), (10,)], how many rows does `SELECT * FROM T LEFT JOIN U ON T.k = U.k` return?", "2"),
        ("c04_semver", "Which SemVer string is strictly higher according to SemVer 2.0.0: `1.0.0-alpha.beta` or `1.0.0-alpha.1`? Reply with only the higher version string.", "1.0.0-alpha.beta"),
        ("c05_mro", "Given Python classes `class A: x=1; class B(A): pass; class C(A): x=2; class D(B, C): pass`, what does `D.x` evaluate to?", "2"),
        ("c06_slice", "What is `list(range(10))[7:1:-2]`? Reply with compact Python list syntax without spaces like `[7,5,3]` (wait: compute exact elements!).", "[7, 5, 3]"),
        ("c07_ieee_round", "In Python 3, what is the tuple `(round(2.5), round(3.5), int(Decimal('2.5').quantize(Decimal('1'), ROUND_HALF_UP)))`? Reply with compact digits `a,b,c` no spaces.", "2,4,3"),
        ("c08_wal_seq", "An event log stores snapshots at seq 5 (stale v1) and events seq 6,7,8; WAL adds uncommitted seq 9 without commit frame. After crash recovery + upcast, what is the committed head seq?", "8"),
        ("c09_mutable", "What does this Python print?\n`def f(x, acc=[]):\n    acc = acc + [x]\n    return len(acc)\nprint(f(1), f(2), f(3))`", "1 1 1"),
        ("c10_order", "In Python dict equality/hashing: if `d = {True: 'a', 1: 'b', 1.0: 'c'}`, what is `(len(d), list(d.keys())[0], d[1])`? Wait: reply as `<len>:<val>`, e.g. `1:c`.", "1:c"),
    ]
    # Fix c06 prompt ambiguity cleanly so formatting is 100% unambiguous
    code_cases[5] = ("c06_slice", "What is `','.join(map(str, range(10)[7:1:-2]))`?", "7,5,3")
    code_cases[9] = ("c10_order", "If `d = {True: 'a', 1: 'b', 1.0: 'c'}` in Python 3, reply with `<len>:<d[1]>` (e.g., `2:b`).", "1:c")
    for cid, q, ans in code_cases:
        tasks.append(FidelityTask(
            prompt_id=cid, domain="code", mode="greedy",
            messages=[
                {"role": "system", "content": "Solve precisely. Output the final exact value on the last line as `ANSWER: <value>`."},
                {"role": "user", "content": q + "\n\nEnd with `ANSWER: <value>`."},
            ],
            expected=ans, checker=_exact_norm(ans), use_reasoning=True,
        ))

    # ---- Domain 2: Algorithmic & Numerical Precision (10 greedy) ----
    math_cases = [
        ("m01_intervals", "Merge closed intervals `[(1,5),(2,3),(5,8),(10,12),(11,15)]` and output the sum of merged interval lengths (`b - a`).", "12"),
        ("m02_negcycle", "Directed graph vertices {0,1,2,3}, edges 0->1 (w=2), 1->2 (w=-4), 2->1 (w=1), 2->3 (w=3), source=0. Which vertices have shortest distance `-inf`? Reply sorted comma-separated indices (e.g. `1,2`).", "1,2,3"),
        ("m03_modpow", "Compute `(7^1234567) mod 1000` exactly.", "823"),
        ("m04_gcd_crt", "Find the smallest positive integer `x` such that `x ≡ 2 (mod 3)`, `x ≡ 3 (mod 5)`, and `x ≡ 2 (mod 7)`.", "23"),
        ("m05_subarray", "For array `[3, -2, 5, -1, 4, -6, 2]`, what is the maximum contiguous non-empty subarray sum?", "9"),
        ("m06_topo", "DAG nodes {1,2,3,4,5}, edges 1->3, 2->3, 3->4, 2->5. Using Kahn's algorithm picking the smallest available ID first, what is the topological order without spaces (e.g. `12345`)?", "12345"),
        ("m07_edit", "What is the Levenshtein edit distance (insert/delete/substitute cost 1) between `kitten` and `sitting`?", "3"),
        ("m08_comb", "How many distinct strings can be formed by permuting all letters of `MISSISSIPPI`? Wait: compute exact integer `11! / (4!*4!*2!*1!)`.", "34650"),
        ("m09_decimal", "Using exact base-10 arithmetic: buy 3 shares at `$0.10`, sell 1 at `$0.30` and 2 at `$0.15`, apply 2% fee per leg rounded half-even to cents. Actually: compute exact `Decimal('100.00') * Decimal('1.0725')` quantized to `0.01` `ROUND_HALF_UP`.", "107.25"),
        ("m10_kmp", "Compute the KMP prefix-function (`pi` array, 0-indexed) for pattern `ababaab` and reply as digits without spaces (e.g. `00123...`).", "0012312"),
    ]
    for mid, q, ans in math_cases:
        tasks.append(FidelityTask(
            prompt_id=mid, domain="math", mode="greedy",
            messages=[
                {"role": "system", "content": "Compute carefully. End with a single line `ANSWER: <value>`."},
                {"role": "user", "content": q + "\n\nEnd with `ANSWER: <value>`."},
            ],
            expected=ans, checker=_exact_norm(ans), use_reasoning=True,
        ))

    # ---- Domain 3: Strict JSON Tool Schema Conformance (10 greedy, direct) ----
    schema_specs = [
        ("s01", "Extract deployment config for service `payments-api`, replicas `4`, canary `true`.", {"service": "payments-api", "replicas": 4, "canary": True}),
        ("s02", "Build edit args for file `src/retry.py`, replace `timeout=5` with `timeout=10`.", {"path": "src/retry.py", "target": "timeout=5", "replacement": "timeout=10"}),
        ("s03", "Build query args: limit `25`, offset `50`, ascending `false`.", {"limit": 25, "offset": 50, "ascending": False}),
        ("s04", "Build lock lease: owner `node-7`, ttl_ms `1500`, fence `42`.", {"owner": "node-7", "ttl_ms": 1500, "fence": 42}),
        ("s05", "Emit alert: severity `critical`, code `503`, retryable `true`.", {"severity": "critical", "code": 503, "retryable": True}),
        ("s06", "Emit migration step: version `7`, table `ledger_entries`, dry_run `false`.", {"version": 7, "table": "ledger_entries", "dry_run": False}),
        ("s07", "Emit FX quote: base `USD`, quote `EUR`, bps `15`.", {"base": "USD", "quote": "EUR", "bps": 15}),
        ("s08", "Emit sandbox policy: allow_network `false`, timeout_sec `900`, python `3.12`.", {"allow_network": False, "timeout_sec": 900, "python": "3.12"}),
        ("s09", "Emit cache spec: hot_gb `8`, ssd_gb `40`, write_through `true`.", {"hot_gb": 8, "ssd_gb": 40, "write_through": True}),
        ("s10", "Emit metric summary: p50_ms `12`, p95_ms `84`, ok `true`.", {"p50_ms": 12, "p95_ms": 84, "ok": True}),
    ]
    for sid, prompt, expected_obj in schema_specs:
        keys_desc = ", ".join(f"{k} ({type(v).__name__})" for k, v in expected_obj.items())
        tasks.append(FidelityTask(
            prompt_id=sid, domain="schema", mode="greedy",
            messages=[
                {"role": "system", "content": "Output ONLY a single raw JSON object with no markdown fences and no explanation."},
                {"role": "user", "content": f"{prompt} Required keys: {keys_desc}."},
            ],
            expected=json.dumps(expected_obj), checker=_json_schema_checker(expected_obj), use_reasoning=False,
        ))

    # ---- Domain 4: RULER Multi-Hop Code-Chain Tracing (10 greedy, ~12K-15K tokens) ----
    for i in range(10):
        hops = 5 + (i % 3)
        prompt_text, exp_val = _build_multihop_chain(seed=900 + i, hops=hops, filler_modules=70 + (i % 15))
        tasks.append(FidelityTask(
            prompt_id=f"h{i+1:02d}_chain", domain="multihop", mode="greedy",
            messages=[
                {"role": "system", "content": "You are a precise code tracer. Output the final answer cleanly as `ANSWER: <integer>`."},
                {"role": "user", "content": prompt_text},
            ],
            expected=exp_val, checker=_exact_norm(exp_val), use_reasoning=True,
        ))

    # ---- Logit Probe Sub-Suite (20 next-token & short sequence probes, logprobs=True) ----
    probe_prompts = [
        ("p01", "code", "Complete only the next token in Python (`int` or `str`): x = 42; type_name = type(x).__name__  # "),
        ("p02", "code", "Reply with ONLY `True` or `False`: In SQL 3-valued logic, `NULL = NULL` is "),
        ("p03", "code", "Reply with ONLY the next single word (`LIFO` or `FIFO`): A stack data structure is "),
        ("p04", "code", "Reply with ONLY the integer: `len({1: 'a', True: 'b'})` in Python 3 equals "),
        ("p05", "code", "Reply with ONLY `left` or `right`: In Python, exponentiation `**` associates to the "),
        ("p06", "math", "Reply with ONLY the integer: `sum(range(1, 11))` equals "),
        ("p07", "math", "Reply with ONLY the integer: `2 ** 10` equals "),
        ("p08", "math", "Reply with ONLY `O(n log n)` or `O(n^2)`: Merge sort worst-case time complexity is "),
        ("p09", "math", "Reply with ONLY the integer: `100 % 7` equals "),
        ("p10", "math", "Reply with ONLY `even` or `odd`: The sum of two odd integers is always "),
        ("p11", "schema", "Complete the JSON value (`true` or `false` only): {\"valid\": "),
        ("p12", "schema", "Reply with ONLY the HTTP status integer for Unauthorized: "),
        ("p13", "schema", "Reply with ONLY the HTTP status integer for Not Found: "),
        ("p14", "schema", "Complete ONLY the JSON key name (quoted string) for port: {\"host\": \"127.0.0.1\", "),
        ("p15", "schema", "Reply with ONLY `yes` or `no`: Is `[]` valid JSON? "),
        ("p16", "multihop", "a = 10; b = a * 2; c = b + 5; Answer ONLY with the integer value of c: "),
        ("p17", "multihop", "x = 7; y = x + 3; z = y * 4; Answer ONLY with the integer value of z: "),
        ("p18", "multihop", "p = 100; q = p // 4; r = q - 7; Answer ONLY with the integer value of r: "),
        ("p19", "multihop", "u = 3; v = u ** 3; w = v + 1; Answer ONLY with the integer value of w: "),
        ("p20", "multihop", "m = 50; n = m % 12; k = n * 10; Answer ONLY with the integer value of k: "),
    ]
    for pid, dom, txt in probe_prompts:
        tasks.append(FidelityTask(
            prompt_id=pid, domain=dom, mode="logit_probe",
            messages=[
                {"role": "system", "content": "Complete strictly with the shortest exact continuation."},
                {"role": "user", "content": txt},
            ],
            expected="", checker=lambda _s: (True, 1.0), use_reasoning=False,
        ))
    return tasks


def compute_kl_vs_reference(
    ref_prompts: list[dict[str, Any]],
    cand_prompts: list[dict[str, Any]],
    vocab_floor: float = 1e-6,
) -> dict[str, float | None]:
    """Compute step-0 KL divergence ``D_KL(P_ref || Q_cand)``, Top-1/Top-5 overlap, and Mean NLL."""
    ref_map = {p["prompt_id"]: p for p in ref_prompts if p.get("mode") == "logit_probe" and p.get("tokens")}
    cand_map = {p["prompt_id"]: p for p in cand_prompts if p.get("mode") == "logit_probe" and p.get("tokens")}
    shared = sorted(set(ref_map) & set(cand_map))
    if not shared:
        return {"kl_vs_ref": None, "top1_agreement": None, "top5_overlap": None, "mean_nll": None}

    kls: list[float] = []
    top1_hits = 0
    top5_hits: list[float] = []
    nlls: list[float] = []

    for pid in shared:
        rt0 = ref_map[pid]["tokens"][0]
        ct0 = cand_map[pid]["tokens"][0]
        r_top = {str(k): math.exp(float(v)) for k, v in (rt0.get("top_logprobs") or {}).items()}
        c_top = {str(k): math.exp(float(v)) for k, v in (ct0.get("top_logprobs") or {}).items()}
        if not r_top or not c_top:
            # Fallback if logprobs were omitted
            top1_hits += int(rt0.get("token") == ct0.get("token"))
            continue

        # Normalize top-K dictionaries with tiny probability mass smoothed across unseen tokens
        r_sum = min(1.0, sum(r_top.values()))
        c_sum = min(1.0, sum(c_top.values()))
        support = set(r_top) | set(c_top)
        tail_r = max(vocab_floor, (1.0 - r_sum) / max(len(support), 1))
        tail_c = max(vocab_floor, (1.0 - c_sum) / max(len(support), 1))

        p_dist = {tok: max(vocab_floor, r_top.get(tok, tail_r)) for tok in support}
        q_dist = {tok: max(vocab_floor, c_top.get(tok, tail_c)) for tok in support}
        p_norm = sum(p_dist.values())
        q_norm = sum(q_dist.values())
        p_dist = {k: v / p_norm for k, v in p_dist.items()}
        q_dist = {k: v / q_norm for k, v in q_dist.items()}

        kl = sum(pv * math.log(pv / q_dist[tok]) for tok, pv in p_dist.items() if pv > 0)
        kls.append(max(0.0, kl))

        ref_top1 = max(r_top.items(), key=lambda kv: kv[1])[0]
        cand_top1 = max(c_top.items(), key=lambda kv: kv[1])[0]
        if ref_top1 == cand_top1:
            top1_hits += 1
        nlls.append(-math.log(max(vocab_floor, q_dist.get(ref_top1, vocab_floor))))

        r_top5 = {k for k, _ in sorted(r_top.items(), key=lambda kv: -kv[1])[:5]}
        c_top5 = {k for k, _ in sorted(c_top.items(), key=lambda kv: -kv[1])[:5]}
        if r_top5:
            top5_hits.append(len(r_top5 & c_top5) / len(r_top5))

    return {
        "kl_vs_ref": round(sum(kls) / len(kls), 5) if kls else None,
        "top1_agreement": round(top1_hits / len(shared), 4) if shared else None,
        "top5_overlap": round(sum(top5_hits) / len(top5_hits), 4) if top5_hits else None,
        "mean_nll": round(sum(nlls) / len(nlls), 5) if nlls else None,
    }


def _extract_choice_tokens(choice: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    lp = choice.get("logprobs") or {}
    for entry in lp.get("content") or []:
        top_map: dict[str, float] = {}
        for item in entry.get("top_logprobs") or []:
            tok = item.get("token")
            val = item.get("logprob")
            if tok is not None and val is not None:
                top_map[str(tok)] = float(val)
        out.append({
            "token": str(entry.get("token") or ""),
            "logprob": float(entry.get("logprob") or 0.0),
            "top_logprobs": top_map,
        })
    return out


async def _run_one_fidelity(
    client: httpx.AsyncClient,
    spec: ModelSpec,
    task: FidelityTask,
    cfg: FidelityConfig,
) -> FidelityPromptResult:
    effort = (cfg.reasoning_effort or spec.reasoning_effort) if task.use_reasoning else "off"
    preserve = spec.preserve_thinking if cfg.preserve_thinking is None else cfg.preserve_thinking
    max_tok = cfg.probe_max_tokens if task.mode == "logit_probe" else (cfg.max_tokens_reasoning if task.use_reasoning else cfg.max_tokens_direct)
    extra: dict[str, Any] = {"temperature": 0.0, "seed": cfg.seed, "stream": False}
    if task.mode == "logit_probe":
        extra["logprobs"] = True
        extra["top_logprobs"] = cfg.top_logprobs
    payload = chat_payload(
        spec.id,
        task.messages,
        max_tokens=max_tok,
        reasoning_effort=effort,
        preserve_thinking=preserve if task.use_reasoning else False,
        **extra,
    )
    t0 = time.perf_counter()
    resp = await client.post("/v1/chat/completions", json=payload, timeout=cfg.request_timeout_s)
    wall = time.perf_counter() - t0
    if resp.status_code >= 400 and task.mode == "logit_probe" and "logprobs" in resp.text.lower():
        # Graceful fallback if a backend doesn't support logprobs on a prompt.
        payload.pop("logprobs", None)
        payload.pop("top_logprobs", None)
        t0 = time.perf_counter()
        resp = await client.post("/v1/chat/completions", json=payload, timeout=cfg.request_timeout_s)
        wall = time.perf_counter() - t0
    resp.raise_for_status()
    data = resp.json()
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    text = str(msg.get("content") or "")
    usage = data.get("usage") or {}
    ptd = usage.get("prompt_tokens_details") or {}
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    cached_tokens = int(ptd.get("cached_tokens") or 0)
    comp_tokens = int(usage.get("completion_tokens") or 0)
    ttft = float(usage.get("time_to_first_token") or wall)
    dec = usage.get("generation_tokens_per_second")
    toks = _extract_choice_tokens(choice) if task.mode == "logit_probe" else []
    if task.mode == "logit_probe" and not toks and text:
        toks = [{"token": text.split()[0] if text.split() else text[:8], "logprob": 0.0, "top_logprobs": {}}]
    passed, score = task.checker(text)
    return FidelityPromptResult(
        prompt_id=task.prompt_id,
        domain=task.domain,
        mode=task.mode,
        prompt_tokens=prompt_tokens,
        cached_tokens=cached_tokens,
        completion_tokens=comp_tokens,
        ttft_s=round(ttft, 4),
        wall_s=round(wall, 4),
        decode_tps=round(float(dec), 2) if dec else None,
        passed=bool(passed),
        score=float(score),
        expected=task.expected,
        response_text=text[:1500],
        tokens=toks,
    )


async def run_fidelity_suite(
    server: ServerLike,
    spec: ModelSpec,
    cfg: FidelityConfig,
    tasks: list[FidelityTask] | None = None,
    log: Any = print,
) -> dict[str, Any]:
    tasks = tasks or build_fidelity_tasks()
    mem_before = await asyncio.to_thread(cfg.probes.mem)
    panics_before = await asyncio.to_thread(cfg.probes.panics)
    poller = TelemetryPoller(server, cfg.probes, cfg.poll_interval_s, hard_stop_wired_gb=cfg.hard_stop_wired_gb)
    results: list[FidelityPromptResult] = []
    async with httpx.AsyncClient(base_url=server.base_url, transport=cfg.transport, timeout=cfg.request_timeout_s) as client:
        async with poller:
            for t in tasks:
                r = await _run_one_fidelity(client, spec, t, cfg)
                results.append(r)
                if r.mode == "greedy":
                    log(f"[fidelity] {r.domain}/{r.prompt_id}: passed={r.passed} comp={r.completion_tokens} tok")
                if poller.tripped.is_set():
                    log(f"[fidelity] stopping early: {poller.trip_reason}")
                    break
    mem_after = await asyncio.to_thread(cfg.probes.mem)
    panics_after = await asyncio.to_thread(cfg.probes.panics)

    greedy = [r for r in results if r.mode == "greedy"]
    domains: dict[str, float] = {}
    for dom in sorted({r.domain for r in greedy}):
        sub = [r for r in greedy if r.domain == dom]
        domains[dom] = round(sum(r.passed for r in sub) / len(sub), 4) if sub else 0.0
    exact_passed = sum(1 for r in greedy if r.passed)
    exact_total = len(greedy)
    probes = [r for r in results if r.mode == "logit_probe"]
    return {
        "model_id": spec.id,
        "quant": spec.quant,
        "temperature": 0.0,
        "seed": cfg.seed,
        "reasoning_effort": cfg.reasoning_effort or spec.reasoning_effort,
        "exact_passed": exact_passed,
        "exact_total": exact_total,
        "exact_match_rate": round(exact_passed / exact_total, 4) if exact_total else 0.0,
        "domain_rates": domains,
        "logit_probe_count": len(probes),
        "has_logprobs": any(bool(p.tokens and p.tokens[0].get("top_logprobs")) for p in probes),
        "peak_wired_gb": round(poller.peaks.peak_wired_gb, 2),
        "swap_delta_mb": compute_swap_delta_mb(mem_before, mem_after),
        "panics_delta": max(0, panics_after - panics_before),
        "prompts": results,
    }


def run_fidelity_track(
    spec: ModelSpec,
    cfg: FidelityConfig | None = None,
    *,
    server: ServerLike | None = None,
    port: int = 8099,
    base_dir: Path | None = None,
    results_root: Path | str = "results",
    log: Any = print,
) -> dict[str, Any]:
    from ..server import DEFAULT_BASE_DIR, OMLXServerManager

    cfg = cfg or FidelityConfig()
    if server is not None:
        summary = asyncio.run(run_fidelity_suite(server, spec, cfg, log=log))
    else:
        mgr = OMLXServerManager(spec, port=port, base_dir=Path(base_dir or DEFAULT_BASE_DIR) / f"{spec.id}-fidelity")
        with mgr:
            summary = asyncio.run(run_fidelity_suite(mgr, spec, cfg, log=log))
    out = results_dir(spec.id, results_root) / "fidelity.json"
    write_json(out, summary)
    log(
        f"[fidelity] {spec.id}: greedy={summary['exact_passed']}/{summary['exact_total']} "
        f"({100 * summary['exact_match_rate']:.1f}%) logprobs={summary['has_logprobs']} → {out}"
    )
    return summary
