"""Execution trace formatting, ASCII Gantt timeline, and DOT graph export."""
from __future__ import annotations

from .graph import WorkflowDAG
from .models import SchedulerResult


def render_gantt(result: SchedulerResult) -> str:
    """Render a deterministic ASCII Gantt chart of task execution intervals."""
    width = max(1, result.ticks_elapsed)
    lines: list[str] = []
    for tid in sorted(result.runtimes):
        rt = result.runtimes[tid]
        bar = ["."] * width
        if rt.start_tick is not None and rt.finish_tick is not None:
            start = max(0, min(rt.start_tick, width - 1))
            end = max(start + 1, min(rt.finish_tick, width))
            for t in range(start, end):
                bar[t] = "#"
        lines.append(f"{tid:<18} [{''.join(bar)}] {rt.state.value}")
    return "\n".join(lines)


def export_dot(dag: WorkflowDAG, *, graph_name: str = "workflow") -> str:
    """Export ``dag`` in Graphviz DOT format annotated with trigger rules and edge kinds."""
    lines = [f"digraph {graph_name} {{"]
    for tid in dag.task_ids():
        spec = dag.task(tid)
        lines.append(f'  "{tid}" [label="{tid} ({spec.trigger_rule.value})"];')
    for edge in dag.edges():
        lines.append(f'  "{edge.upstream}" -> "{edge.downstream}" [label="{edge.kind.value}"];')
    lines.append("}")
    return "\n".join(lines)


def format_trace_table(result: SchedulerResult) -> str:
    """Format state transitions from ``result.trace`` into readable tabular lines."""
    rows = ["TICK | TASK               | TRANSITION                   | DETAIL"]
    for ev in result.trace:
        trans = f"{ev.old_state.value} -> {ev.new_state.value}"
        rows.append(f"{ev.tick:>4} | {ev.task_id:<18} | {trans:<28} | {ev.detail}")
    return "\n".join(rows)
