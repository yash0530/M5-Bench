"""Unit tests: schema, hardware parsers, server config/log parsing, verifier, parity, CLI."""
from __future__ import annotations

import json
import textwrap
import warnings
from pathlib import Path

import pytest

from m5bench import cli, hardware
from m5bench.hardware import (
    HostHealthError,
    HostHealthWarning,
    MemSnapshot,
    assert_healthy_host,
    compute_swap_delta_mb,
    panic_count,
    parse_pmset_batt,
    parse_swapusage,
    parse_vm_stat,
)
from m5bench.parity import check_parity
from m5bench.schema import ModelSpec, read_json, write_json
from m5bench.server import (
    OMLXServerManager,
    build_model_settings,
    cache_counters_from_stats,
    counter_delta,
    footprint_gb_from_activity,
    max_pressure,
    normalize_pressure,
    parse_log_events,
    pressure_from_activity,
)
from m5bench.verifier import create_sandbox, discover_tasks, run_nop, run_oracle, run_oracle_and_nop, verify

REPO = Path(__file__).resolve().parents[1]

VM_STAT_SAMPLE = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                  1711548.
Pages active:                                1051495.
Pages inactive:                              1036935.
Pages speculative:                             13712.
Pages throttled:                                   0.
Pages wired down:                             227819.
Pages purgeable:                               23415.
"Translation faults":                     2150058816.
Pages stored in compressor:                   231257.
Pages occupied by compressor:                  92290.
"""


def snap(swap_used: float = 100.0, wired: float = 10.0) -> MemSnapshot:
    return MemSnapshot(ts=0, wired_gb=wired, free_gb=5, active_gb=5, inactive_gb=5, compressed_gb=0,
                       swap_used_mb=swap_used, swap_total_mb=1024)


# ---------------------------------------------------------------------------
# schema
# ---------------------------------------------------------------------------


def test_model_spec_from_toml_oq6e():
    spec = ModelSpec.from_toml(REPO / "models" / "qwen4-35b-a3b-oq6e.toml")
    assert spec.id == "qwen4-35b-a3b-oq6e"
    assert spec.mtp_enabled and spec.mtp_fixed_depth == 2
    assert spec.memory_guard_gb == 46
    assert spec.hot_cache_max_size == "2GB"
    assert spec.resolved_model_path().is_absolute()


def test_all_model_tomls_parse():
    for p in (REPO / "models").glob("qwen4-*.toml"):
        assert ModelSpec.from_toml(p).id == p.stem


def test_json_roundtrip(tmp_path):
    spec = ModelSpec(id="x", repo_id="r", model_path="~/m")
    write_json(tmp_path / "a" / "s.json", [spec, {"p": Path("/tmp")}])
    data = read_json(tmp_path / "a" / "s.json")
    assert data[0]["id"] == "x" and data[1]["p"] == "/tmp"


# ---------------------------------------------------------------------------
# hardware
# ---------------------------------------------------------------------------


def test_parse_vm_stat():
    vm = parse_vm_stat(VM_STAT_SAMPLE)
    assert vm["page_size"] == 16384
    assert vm["wired_gb"] == pytest.approx(227819 * 16384 / 1024**3)
    assert vm["free_gb"] == pytest.approx(1711548 * 16384 / 1024**3)
    assert vm["compressed_gb"] == pytest.approx(92290 * 16384 / 1024**3)
    assert vm["active_gb"] > 0


def test_parse_swapusage():
    s = parse_swapusage("total = 1024.00M  used = 191.56M  free = 832.44M  (encrypted)")
    assert s == {"total_mb": 1024.0, "used_mb": 191.56, "free_mb": 832.44}
    assert parse_swapusage("total = 2.00G  used = 0.00M  free = 2.00G")["total_mb"] == 2048.0
    assert parse_swapusage("")["used_mb"] == 0.0


def test_parse_pmset():
    ac = parse_pmset_batt("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining")
    assert ac["ac_power"] is True and ac["battery_percent"] == 100
    batt = parse_pmset_batt("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=2)\t75%; discharging; 9:12")
    assert batt["ac_power"] is False and batt["battery_percent"] == 75 and batt["charging"] is False


def test_swap_delta():
    assert compute_swap_delta_mb(snap(100), snap(100)) == 0
    assert compute_swap_delta_mb(snap(100), snap(164.5)) == 64.5
    assert compute_swap_delta_mb(snap(200), snap(100)) == 0  # shrink is not growth


def test_panic_count(tmp_path):
    assert panic_count([tmp_path]) == 0
    (tmp_path / "panic-full-2026-12-01-101010.0002.panic").write_text("x")
    (tmp_path / "other.ips").write_text("x")
    assert panic_count([tmp_path]) == 1
    assert panic_count([tmp_path / "missing"]) == 0


def test_assert_healthy_host(tmp_path):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        res = assert_healthy_host(panic_dirs=[tmp_path], power={"ac_power": False, "source": "Battery Power"})
    assert res["panics"] == 0
    assert any(issubclass(x.category, HostHealthWarning) for x in w)

    (tmp_path / "panic-full-1.panic").write_text("x")
    with pytest.raises(HostHealthError):
        assert_healthy_host(panic_dirs=[tmp_path], power={"ac_power": True})
    # Known, archived panic acknowledged via baseline → OK
    assert assert_healthy_host(baseline_panics=1, panic_dirs=[tmp_path], power={"ac_power": True})["panics"] == 1


def test_capture_mem_snapshot_uses_parsers(monkeypatch):
    def fake_run(args, timeout=10.0):
        return VM_STAT_SAMPLE if args == ["vm_stat"] else ""

    def fake_sysctl(name):
        return {"vm.swapusage": "total = 1024.00M  used = 10.00M  free = 1014.00M",
                "kern.memorystatus_vm_pressure_level": "2"}.get(name, "")

    monkeypatch.setattr(hardware, "run_cmd", fake_run)
    monkeypatch.setattr(hardware, "sysctl", fake_sysctl)
    s = hardware.capture_mem_snapshot()
    assert s.swap_used_mb == 10.0 and s.wired_gb > 3 and s.vm_pressure == "warn"


# ---------------------------------------------------------------------------
# server config / telemetry parsing
# ---------------------------------------------------------------------------


@pytest.fixture
def spec(tmp_path) -> ModelSpec:
    model_dir = tmp_path / "weights"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}")
    return ModelSpec(id="qwen4-test", repo_id="r/x", model_path=str(model_dir))


def test_model_settings_has_all_fields(spec):
    ms = build_model_settings(spec)
    for k in ("trust_remote_code", "qwen4_ple_ssd_offload", "mtp_enabled", "mtp_fixed_depth", "a8_prefill_enabled",
              "turboquant_kv_enabled", "temperature", "top_p", "top_k", "min_p", "presence_penalty",
              "repetition_penalty", "preserve_thinking"):
        assert ms[k] == getattr(spec, k)
    assert ms["force_sampling"] is False


def test_server_prepare_and_command(tmp_path, spec):
    mgr = OMLXServerManager(spec, port=8123, base_dir=tmp_path / "base", hot_cache_max_size="8GB",
                            omlx_cli=Path("/x/omlx-cli"))
    mgr.prepare()
    link = mgr.models_dir / spec.id
    assert link.is_symlink() and link.resolve() == spec.resolved_model_path()
    ms = json.loads((mgr.base_path / "model_settings.json").read_text())
    assert ms["version"] == 3 and ms["models"][spec.id]["mtp_fixed_depth"] == 2
    gs = json.loads((mgr.base_path / "settings.json").read_text())
    assert gs["auth"]["skip_api_key_verification"] is True
    assert gs["cache"]["hot_cache_max_size"] == "8GB"
    assert gs["cache"]["ssd_cache_max_size"] == spec.paged_ssd_cache_max_size
    mgr.prepare()  # idempotent (replaces symlink)

    cmd = mgr.build_command()
    assert cmd[:2] == ["/x/omlx-cli", "serve"]
    def val(flag):
        return cmd[cmd.index(flag) + 1]
    assert val("--port") == "8123" and val("--host") == "127.0.0.1"
    assert val("--memory-guard-gb") == "46" and val("--hot-cache-max-size") == "8GB"
    assert val("--max-concurrent-requests") == "8" and val("--log-level") == "info"
    assert val("--model-dir") == str(mgr.models_dir) and val("--base-path") == str(mgr.base_path)
    for flag in ("--no-hf-cache", "--headless", "--hot-cache-write-through"):
        assert flag in cmd


def test_server_missing_model_path(tmp_path):
    bad = ModelSpec(id="nope", repo_id="r", model_path=str(tmp_path / "absent"))
    with pytest.raises(RuntimeError):
        OMLXServerManager(bad, base_dir=tmp_path).prepare()


def test_log_parser_and_offsets(tmp_path, spec):
    mgr = OMLXServerManager(spec, base_dir=tmp_path)
    mgr.log_path.parent.mkdir(parents=True)
    mgr.log_path.write_text("2026-12-04 INFO boot\n")
    off = mgr.log_offset()
    with open(mgr.log_path, "a") as fh:
        fh.write(
            "INFO Lightning MTP batch parked: rows=4 standard_ms=12.000 cooldown=32\n"
            "WARNING Shrank shared hot cache under memory pressure: freed=1.2GB target_hot=0.8GB protected=3\n"
            "WARNING Memory admission stalled for req-9: waiting\n"
            "INFO MTP[req-1] finish=stop tokens=300 cycles=100 tok/cycle=3.00 accept=150/200 (75.0%) "
            "depth[d1=90/100,d2=60/100] emits[init=1,draft=150,bonus=49,verify=100] timing[backbone=1.0ms]\n"
            "INFO MTP[req-2] finish=length tokens=100 cycles=50 tok/cycle=2.00 accept=50/100 (50.0%)\n"
            "INFO MTP[req-3] re-entry probe succeeded\n"
        )
    ev = mgr.scan_log_since(off)
    assert (ev.mtp_parked, ev.pressure_shrink_events, ev.admission_stalls) == (1, 1, 1)
    assert ev.mtp_sequences == 2 and ev.mtp_accepted == 200 and ev.mtp_drafted == 300
    assert ev.mtp_acceptance_rate == pytest.approx(2 / 3)
    assert ev.mtp_tokens_per_cycle == pytest.approx(400 / 150)
    assert parse_log_events("nothing here").mtp_parked == 0
    # rotation/truncation: offset beyond EOF restarts from 0
    assert mgr.read_log_since(10**9).startswith("2026-12-04 INFO boot")


def test_cache_counters_and_pressure():
    before = {"runtime_cache": {"models": [{"id": "m", "hot_cache_evictions": 2, "loads": 5, "hot_cache_max_bytes": 100}]}}
    after = {"runtime_cache": {"models": [
        {"id": "m", "hot_cache_evictions": 7, "loads": 5, "gdn_checkpoint_loads": 3,
         "hot_cache_size_bytes": 40, "hot_cache_max_bytes": 100},
        {"id": "other", "hot_cache_evictions": 99},
    ]}}
    b, a = cache_counters_from_stats(before, "m"), cache_counters_from_stats(after, "m")
    d = counter_delta(b, a)
    assert d["hot_cache_evictions"] == 5 and d["loads"] == 0 and d["gdn_checkpoint_loads"] == 3
    assert a["hot_cache_size_bytes"] == 40 and a["hot_cache_max_bytes"] == 100
    assert cache_counters_from_stats({}, "m")["hot_cache_evictions"] == 0

    assert normalize_pressure("ok") == "normal" and normalize_pressure("warn") == "soft"
    assert normalize_pressure("critical") == "hard"
    assert max_pressure("ok", "soft", None) == "soft"
    act = {"active_models": {"model_memory_used": 2 * 1024**3,
                             "memory_pressure": {"enabled": True, "current_bytes": 3 * 1024**3, "pressure_level": "soft"}}}
    assert pressure_from_activity(act) == "soft"
    assert footprint_gb_from_activity(act) == pytest.approx(3.0)


# ---------------------------------------------------------------------------
# verifier
# ---------------------------------------------------------------------------


def make_task(root: Path, task_id: str = "fix-add", protected: list[str] | None = None) -> Path:
    tdir = root / "bugfix" / task_id
    (tdir / "workspace").mkdir(parents=True)
    (tdir / "solution").mkdir()
    (tdir / "tests").mkdir()
    (tdir / "instruction.md").write_text("Fix `add` in calc.py so that add(2, 3) == 5.\n")
    prot = json.dumps(protected or [])
    (tdir / "task.toml").write_text(textwrap.dedent(f"""\
        [metadata]
        difficulty = "easy"
        category = "bugfix"
        tags = ["python"]
        [agent]
        timeout_sec = 60
        max_turns = 6
        [verifier]
        timeout_sec = 30
        protected_paths = {prot}
    """))
    (tdir / "workspace" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (tdir / "workspace" / "LOCKED.txt").write_text("do not touch\n")
    (tdir / "solution" / "solve.sh").write_text("#!/bin/bash\nset -e\nsed -i '' 's/a - b/a + b/' calc.py\n")
    (tdir / "tests" / "test.sh").write_text(textwrap.dedent("""\
        #!/bin/bash
        cd "$M5_WORKSPACE"
        if python3 -c 'import calc; assert calc.add(2, 3) == 5' 2>/dev/null; then F=true; R=1; else F=false; R=0; fi
        echo "$R" > "$M5_REWARD_FILE"
        printf '{"functional_pass": %s, "regression_pass": true, "scope_pass": true}' "$F" > "$M5_REPORT_FILE"
    """))
    return tdir


def test_discover_tasks(tmp_path):
    make_task(tmp_path)
    (tmp_path / "bugfix" / "incomplete").mkdir()
    (tmp_path / "bugfix" / "incomplete" / "task.toml").write_text("")
    tasks = discover_tasks(tmp_path)
    assert [t.task_id for t in tasks] == ["fix-add"]
    t = tasks[0]
    assert (t.category, t.difficulty, t.agent_timeout_sec, t.verifier_timeout_sec, t.max_turns) == ("bugfix", "easy", 60, 30, 6)
    assert t.tags == ["python"] and "add(2, 3)" in t.instruction
    assert discover_tasks(tmp_path, ["nope"]) == []
    assert discover_tasks(tmp_path / "missing") == []


def test_sandbox_isolation_and_baseline(tmp_path):
    task = discover_tasks(make_task(tmp_path).parents[1])[0]
    with create_sandbox(task) as sb:
        assert len(sb.base_commit) == 40
        assert (sb.workspace / ".git").is_dir()
        assert not sb.tests_dir.exists()  # tests are NOT visible to the agent
        env = sb.env()
        assert env["HOME"].startswith(str(sb.root)) and env["TMPDIR"].startswith(str(sb.root))
        root = sb.root
    assert not root.exists()  # cleaned up


def test_oracle_and_nop(tmp_path):
    task = discover_tasks(make_task(tmp_path).parents[1])[0]
    o = run_oracle(task)
    assert o.reward == 1.0 and o.passed and o.functional_pass and o.blockers_passed and o.scope_pass
    assert o.changed_paths == ["calc.py"]
    n = run_nop(task)
    assert n.reward == 0.0 and not n.passed and not n.functional_pass
    summary = run_oracle_and_nop(task)
    assert summary["ok"] is True


def test_protected_path_violation(tmp_path):
    task = discover_tasks(make_task(tmp_path, protected=["LOCKED.txt"]).parents[1])[0]
    with create_sandbox(task) as sb:
        (sb.workspace / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (sb.workspace / "LOCKED.txt").write_text("tampered\n")
        out = verify(sb)
    assert out.reward == 1.0 and not out.scope_pass and not out.blockers_passed and not out.passed
    assert out.report["protected_path_violations"] == ["LOCKED.txt"]


# ---------------------------------------------------------------------------
# parity + CLI
# ---------------------------------------------------------------------------


def _trial(task="t1", idx=0, effort="xhigh", reasoning=100, swap=0.0, panics=0, fc="none"):
    return {"task_id": task, "trial_idx": idx, "reasoning_effort": effort, "total_reasoning_tokens": reasoning,
            "swap_delta_mb": swap, "panics_delta": panics, "failure_class": fc}


def test_parity_ok_and_failures(tmp_path):
    for mid in ("a", "b"):
        write_json(tmp_path / mid / "agentic.json", [_trial("t1"), _trial("t2")])
        write_json(tmp_path / mid / "concurrency.json", [{"n_concurrent": 1, "swap_delta_mb": 0, "panics_delta": 0}])
        write_json(tmp_path / mid / "context.json", [{"label": "64K", "swap_delta_mb": 0, "panics_delta": 0}])
    rep = check_parity(tmp_path)
    assert rep.ok and rep.models == ["a", "b"] and not rep.issues

    write_json(tmp_path / "b" / "agentic.json", [_trial("t1", reasoning=0), _trial("t2", reasoning=0, swap=12.0)])
    write_json(tmp_path / "b" / "context.json", [{"label": "384K", "swap_delta_mb": 5, "panics_delta": 1}])
    write_json(tmp_path / "a" / "agentic.json", [_trial("t1"), _trial("t2"), _trial("t3")])
    rep = check_parity(tmp_path)
    checks = {(i.model_id, i.check, i.severity) for i in rep.issues}
    assert ("b", "reasoning.engagement", "error") in checks
    assert ("b", "health.swap", "error") in checks  # agentic swap is an error
    assert ("b", "health.swap", "warning") in checks  # envelope swap is a boundary warning
    assert ("b", "health.panic", "error") in checks
    assert ("b", "tasks.mismatch", "error") in checks
    assert not rep.ok

    write_json(tmp_path / "c" / "agentic.json", [_trial("t1", effort="off", reasoning=0)])
    assert not [i for i in check_parity(tmp_path, ["c"]).errors if i.check == "reasoning.engagement"]


def test_cli_validate_and_verify_tasks(tmp_path, capsys):
    write_json(tmp_path / "res" / "m" / "agentic.json", [_trial()])
    assert cli.main(["validate", "--results", str(tmp_path / "res")]) == 0
    assert read_json(tmp_path / "res" / "parity.json")["ok"] is True

    make_task(tmp_path / "tasks")
    out_json = tmp_path / "vt.json"
    assert cli.main(["verify-tasks", "--tasks", str(tmp_path / "tasks"), "--json", str(out_json)]) == 0
    assert read_json(out_json)[0]["ok"] is True
    assert "1/1 tasks" in capsys.readouterr().out
    assert cli.main(["verify-tasks", "--tasks", str(tmp_path / "empty")]) == 1


def test_cli_parsing_helpers(tmp_path):
    assert cli._csv_int("64k,128K,1000") == [64000, 128000, 1000]
    assert cli.resolve_model("qwen4-35b-a3b-oq6e", REPO / "models").id == "qwen4-35b-a3b-oq6e"
    with pytest.raises(SystemExit):
        cli.resolve_model("nope", tmp_path)
    args = cli.build_parser().parse_args(["run", "--model", "a", "--model", "b", "--skip", "context"])
    assert args.model == ["a", "b"] and args.skip == "context"
