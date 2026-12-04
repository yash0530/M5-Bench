"""Tests for preflight quota checks, static schedule bounds, and visualizer."""
import json
from pathlib import Path

from dagflow import ResourcePool, Scheduler
from dagflow.loader import dag_from_json
from dagflow.planner import estimate_schedule_bounds
from dagflow.quota import preflight_check
from dagflow.visualizer import export_dot, format_trace_table, render_gantt


def test_sample_pipeline_preflight_bounds_and_visuals():
    raw = Path(__file__).resolve().parents[1] / "specs" / "sample_pipelines.json"
    doc = json.loads(raw.read_text(encoding="utf-8"))
    dag = dag_from_json(json.dumps(doc["pipelines"]["etl_batch_pipeline"]))
    pool = ResourcePool.from_default_profile()

    pre = preflight_check(dag, pool)
    assert pre.ok is True
    assert pre.task_count == 4
    assert pre.edge_count == 3

    est = estimate_schedule_bounds(dag, pool)
    assert est.critical_path_ticks == 6
    assert est.lower_bound_makespan >= 6

    res = Scheduler(dag, pool).run()
    assert res.completed is True
    gantt = render_gantt(res)
    assert "transform" in gantt
    assert "digraph workflow" in export_dot(dag)
    assert "TRANSITION" in format_trace_table(res)
