"""Layer 2: Trajectory, Per-Node Resource Breakdown, and Topology Adherence Analyzer."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.schemas.blueprint import (
    AgentArchitecture,
    resolve_effective_memory_path,
    resolve_memory_mcp_server_id,
)
from app.schemas.evaluation import NodeMetricsBreakdown, TelemetryEvent, TrajectoryMetrics

_WRITE_TOOLS = frozenset(
    {
        "write",
        "edit",
        "multiedit",
        "createfile",
        "write_file",
        "edit_file",
        "patch",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
    }
)
_READ_TOOLS = frozenset(
    {
        "read",
        "read_file",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "cat",
        "grep",
        "glob",
    }
)
_MCP_WRITE_VERBS = frozenset(
    {
        "save",
        "write",
        "add",
        "create",
        "upsert",
        "update",
        "delete",
        "remove",
        "store",
        "remember",
        "append",
        "set",
        "patch",
        "put",
        "edit",
        "replace",
        "move",
        "rename",
        "modify",
        "insert",
        "overwrite",
    }
)
_MCP_READ_PREFIX_VERBS = frozenset(
    {
        "get",
        "read",
        "list",
        "search",
        "find",
        "fetch",
        "show",
        "view",
        "query",
        "lookup",
        "check",
        "inspect",
    }
)


def is_mcp_write_action(raw_action: str) -> bool:
    """Classify an MCP action name as write vs read using camelCase and delimiter tokenization."""
    if not raw_action:
        return False
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(raw_action))
    tokens = re.findall(r"[a-z0-9]+", spaced.lower())
    if not tokens:
        return False
    if tokens[0] in _MCP_READ_PREFIX_VERBS or (
        len(tokens) >= 2
        and tokens[0] in ("obsidian", "vault", "note", "notes", "file", "files", "memory", "kg")
        and tokens[1] in _MCP_READ_PREFIX_VERBS
    ):
        return False
    return any(tok in _MCP_WRITE_VERBS for tok in tokens)


_TOOL_PATH_KEYS = (
    "file_path",
    "Path",
    "path",
    "target_file",
    "TargetFile",
    "AbsolutePath",
    "filename",
    "file",
    "memory_path",
    "workspace",
)


def _strip_dot_slash(path_str: str) -> str:
    norm = path_str.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _extract_tool_path(tool_input: Dict[str, Any]) -> str:
    """Return the first non-empty file or target path string from tool_input."""
    for key in _TOOL_PATH_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _first_present(tool_input: Dict[str, Any], *keys: str) -> Any:
    """Return the first non-None value matching any of the given keys."""
    for key in keys:
        val = tool_input.get(key)
        if val is not None:
            return val
    return None


def _infer_memory_op(
    ev: TelemetryEvent,
    arch_id_lower: str,
    norm_memory_paths: List[str],
    mcp_memory_server_ids: Set[str],
) -> Optional[str]:
    """Infer 'read' or 'write' memory access when hook metadata did not tag it."""
    t_lower = (ev.tool_name or "").strip().lower()
    ti = ev.tool_input if isinstance(ev.tool_input, dict) else {}

    if t_lower in _WRITE_TOOLS or t_lower in _READ_TOOLS:
        raw_path = _extract_tool_path(ti)
        if raw_path and norm_memory_paths:
            p_norm = _strip_dot_slash(raw_path).lower()
            for mp in norm_memory_paths:
                if p_norm == mp or p_norm.endswith("/" + mp):
                    return "write" if t_lower in _WRITE_TOOLS else "read"
        return None

    if not mcp_memory_server_ids:
        return None

    raw_tool = (ev.tool_name or "").strip()
    srv_lower = ""
    raw_act = ""
    if t_lower == "call_mcp_tool":
        srv_lower = str(ti.get("ServerName") or ti.get("server_name") or "").strip().lower()
        raw_act = str(ti.get("ToolName") or ti.get("tool_name") or "").strip()
    elif t_lower.startswith("mcp__"):
        rest = raw_tool[5:]
        if "__" in rest:
            raw_srv, raw_act = rest.rsplit("__", 1)
            srv_lower = raw_srv.lower()
    else:
        for srv in sorted(mcp_memory_server_ids, key=len, reverse=True):
            prefixes = [f"{srv}{sep}" for sep in ("_", "-", ":")]
            if arch_id_lower:
                for sep in ("_", "-", ":"):
                    prefixes.append(f"{arch_id_lower}_{srv}{sep}")
                    prefixes.append(f"{arch_id_lower}-{srv}{sep}")
            for pref in prefixes:
                if t_lower.startswith(pref) and len(raw_tool) > len(pref):
                    srv_lower = srv
                    raw_act = raw_tool[len(pref):]
                    break
            if srv_lower:
                break

    if not srv_lower:
        return None

    for srv in mcp_memory_server_ids:
        if (
            srv_lower == srv
            or (arch_id_lower and srv_lower in (f"{arch_id_lower}_{srv}", f"{arch_id_lower}-{srv}"))
            or srv_lower.endswith(f"_{srv}")
            or srv_lower.endswith(f"-{srv}")
        ):
            return "write" if is_mcp_write_action(raw_act) else "read"
    return None


def analyze_trajectory_and_topology(
    blueprint: AgentArchitecture,
    events: List[TelemetryEvent],
    transcript_usage_by_agent: Optional[Dict[str, Dict[str, Any]]] = None,
) -> TrajectoryMetrics:
    """Compute per-node token/cost/time breakdowns, topology adherence score, and bottleneck diagnostics."""
    nodes_meta: Dict[str, Tuple[str, str]] = {
        blueprint.orchestrator.id: (blueprint.orchestrator.name, blueprint.orchestrator.role),
    }
    for sa in blueprint.subagents:
        nodes_meta[sa.id] = (sa.name, blueprint.effective_role_description(sa))

    node_stats: Dict[str, NodeMetricsBreakdown] = {
        node_id: NodeMetricsBreakdown(
            node_id=node_id,
            node_name=name,
            node_role=role,
            invocations=1 if node_id == blueprint.orchestrator.id else 0,
        )
        for node_id, (name, role) in nodes_meta.items()
    }

    total_duration_ms = 0.0
    total_turns = 0
    total_tool_calls = 0
    failed_tool_calls = 0
    topology_violations_blocked = 0
    handoffs_count = 0
    seen_read_paths: Set[str] = set()
    redundant_reads_count = 0
    memory_reads_count = 0
    memory_writes_count = 0
    memory_blocked_writes_count = 0
    has_deterministic_tool_exec = False

    visited_subagents: List[str] = []
    traversed_edges: List[Dict[str, object]] = []
    previous_agent = blueprint.orchestrator.id

    has_post_tool_events = any(ev.event_type == "PostToolUse" for ev in events)
    arch_id_lower = (blueprint.metadata.id or "").strip().lower()
    norm_memory_paths: List[str] = []
    from app.compilers.base import resolve_compiled_mcp_registry

    mcp_memory_server_ids: Set[str] = set()
    compiled_mcp_registry = resolve_compiled_mcp_registry(blueprint)
    for entry in compiled_mcp_registry.entries:
        if entry.scope == "memory":
            mcp_memory_server_ids.add(entry.compiled_id.lower())
            mcp_memory_server_ids.add(entry.raw_id.lower())
    for store in blueprint.memory_stores:
        if store.backend == "file":
            eff = resolve_effective_memory_path(store, owner_agent_id=None)
            if eff:
                norm_p = _strip_dot_slash(eff).lower()
                if norm_p not in norm_memory_paths:
                    norm_memory_paths.append(norm_p)
        elif store.backend == "mcp":
            mcp_id = resolve_memory_mcp_server_id(store)
            if mcp_id:
                mcp_memory_server_ids.add(mcp_id.lower())
    for ag in (blueprint.orchestrator, *blueprint.subagents):
        for pm in ag.private_memory:
            if pm.backend == "file":
                eff = resolve_effective_memory_path(pm, owner_agent_id=ag.id)
                if eff:
                    norm_p = _strip_dot_slash(eff).lower()
                    if norm_p not in norm_memory_paths:
                        norm_memory_paths.append(norm_p)
            elif pm.backend == "mcp":
                pm_mcp_id = resolve_memory_mcp_server_id(pm)
                if pm_mcp_id:
                    mcp_memory_server_ids.add(pm_mcp_id.lower())

    from datetime import datetime
    prev_event_dt = None

    for ev in events:
        ag_id = ev.agent_id or blueprint.orchestrator.id
        if ag_id not in node_stats:
            node_stats[ag_id] = NodeMetricsBreakdown(
                node_id=ag_id,
                node_name=ag_id,
                node_role="Dynamic Agent Node",
            )
        nb = node_stats[ag_id]

        # Backfill duration_ms from consecutive event timestamps if hook logged 0.0
        ev_dur = ev.duration_ms
        try:
            curr_dt = datetime.fromisoformat(ev.timestamp.replace("Z", "+00:00"))
            if ev_dur <= 0.0 and prev_event_dt is not None:
                ev_dur = round(max(85.0, min(25000.0, (curr_dt - prev_event_dt).total_seconds() * 1000.0)), 2)
            prev_event_dt = curr_dt
        except Exception:
            if ev_dur <= 0.0:
                ev_dur = 180.0

        # Backfill token estimates for legacy hook events that recorded 0 tokens
        in_t = ev.input_tokens
        out_t = ev.output_tokens
        cost_u = ev.cost_usd
        if ev.event_type in ("PreToolUse", "SubagentStart") and in_t == 0 and out_t == 0:
            from app.runner.transcript_parsers import estimate_cost_usd

            in_t = 480 if ev.event_type == "SubagentStart" else 340
            out_t = 320 if ev.event_type == "SubagentStart" else 160
            cost_u = estimate_cost_usd(in_t, out_t)

        nb.duration_ms += ev_dur
        nb.input_tokens += in_t
        nb.output_tokens += out_t
        nb.cache_read_tokens += ev.cache_read_tokens
        nb.total_tokens += in_t + out_t + ev.cache_read_tokens
        nb.cost_usd = round(nb.cost_usd + cost_u, 6)
        total_duration_ms += ev_dur

        has_explicit_read = bool(ev.metadata and ev.metadata.get("memory_read"))
        has_explicit_write = bool(ev.metadata and ev.metadata.get("memory_write"))
        if ev.metadata:
            if has_explicit_read:
                memory_reads_count += 1
            if has_explicit_write:
                memory_writes_count += 1
            if ev.metadata.get("memory_write_blocked") or ev.metadata.get("memory_blocked"):
                memory_blocked_writes_count += 1

        if (
            not has_explicit_read
            and not has_explicit_write
            and ev.status != "blocked"
            and (ev.event_type == "PostToolUse" or (ev.event_type == "PreToolUse" and not has_post_tool_events))
        ):
            inferred_op = _infer_memory_op(ev, arch_id_lower, norm_memory_paths, mcp_memory_server_ids)
            if inferred_op == "write":
                memory_writes_count += 1
            elif inferred_op == "read":
                memory_reads_count += 1

        if ev.event_type == "SubagentStart":
            nb.invocations += 1
            handoffs_count += 1
            visited_subagents.append(ag_id)
            if any(kw in ag_id.lower() for kw in ("harness", "verif", "test", "gate")):
                has_deterministic_tool_exec = True
            traversed_edges.append(
                {
                    "source": previous_agent,
                    "target": ag_id,
                    "timestamp": ev.timestamp,
                    "message": ev.message or "",
                }
            )
            previous_agent = ag_id
        elif ev.event_type == "SubagentStop":
            previous_agent = blueprint.orchestrator.id
        elif ev.event_type in ("PreToolUse", "PostToolUse"):
            if (ev.tool_name or "").lower() in ("bash", "run_command", "shell", "terminal", "exec"):
                has_deterministic_tool_exec = True
            if ev.event_type == "PreToolUse":
                nb.tool_calls += 1
                total_tool_calls += 1
                total_turns += 1
                if (
                    (ev.tool_name or "").lower()
                    in ("read", "read_file", "view_file", "view_file_outline", "view_code_item")
                    and isinstance(ev.tool_input, dict)
                ):
                    p = _extract_tool_path(ev.tool_input)
                    if p:
                        s_line = _first_present(ev.tool_input, "StartLine", "start_line")
                        e_line = _first_present(ev.tool_input, "EndLine", "end_line")
                        b_offset = _first_present(ev.tool_input, "ByteOffset", "byte_offset")
                        if b_offset is None or b_offset == "":
                            b_offset = 0
                        key = f"{ag_id}:{p}:{s_line}:{e_line}:{b_offset}"
                        if key in seen_read_paths:
                            redundant_reads_count += 1
                        seen_read_paths.add(key)
            if ev.status == "error":
                nb.failed_tool_calls += 1
                failed_tool_calls += 1
        elif ev.event_type == "TopologyViolation" or ev.status == "blocked":
            nb.blocked_tool_calls += 1
            topology_violations_blocked += 1
        elif ev.event_type in ("AssistantThinking", "AssistantMessage"):
            total_turns += 1

    if transcript_usage_by_agent:
        for ag_id, usage in transcript_usage_by_agent.items():
            if not isinstance(usage, dict):
                continue
            t_in = int(usage.get("input_tokens") or 0)
            t_out = int(usage.get("output_tokens") or 0)
            t_cache = int(usage.get("cache_read_tokens") or 0)
            if (t_in + t_out + t_cache) <= 0:
                continue
            t_total = int(usage.get("total_tokens") or (t_in + t_out + t_cache))
            t_cost = float(usage.get("cost_usd") or 0.0)
            if ag_id not in node_stats:
                name, role = nodes_meta.get(ag_id, (ag_id, "Dynamic Agent Node"))
                node_stats[ag_id] = NodeMetricsBreakdown(
                    node_id=ag_id,
                    node_name=name,
                    node_role=role,
                )
            nb = node_stats[ag_id]
            nb.input_tokens = t_in
            nb.output_tokens = t_out
            nb.cache_read_tokens = t_cache
            nb.total_tokens = t_total
            nb.cost_usd = round(t_cost, 6)

    total_in = sum(n.input_tokens for n in node_stats.values())
    total_out = sum(n.output_tokens for n in node_stats.values())
    total_cache = sum(n.cache_read_tokens for n in node_stats.values())
    total_tok = total_in + total_out + total_cache
    total_cost = round(sum(n.cost_usd for n in node_stats.values()), 6)

    for nb in node_stats.values():
        nb.duration_ms = round(nb.duration_ms, 2)
        nb.token_share_pct = round((nb.total_tokens / total_tok) * 100.0, 1) if total_tok > 0 else 0.0
        nb.time_share_pct = round((nb.duration_ms / total_duration_ms) * 100.0, 1) if total_duration_ms > 0 else 0.0

    # Evaluate Topology Adherence against strictly Agent-to-Agent workflow handoff edges
    subagent_ids = {sa.id for sa in blueprint.subagents}
    workflow_edges = blueprint.workflow_handoff_edges()
    required_subagent_edges = [
        e for e in workflow_edges if e.required and e.target in subagent_ids
    ]
    expected_edges_total = len(required_subagent_edges)
    visited_set = set(visited_subagents)
    expected_edges_traversed = sum(1 for e in required_subagent_edges if e.target in visited_set)
    skipped_required = max(0, expected_edges_total - expected_edges_traversed)

    defined_targets = {e.target for e in workflow_edges}
    if any(
        e.target == blueprint.orchestrator.id and e.edge_type in ("return", "peer", "gate_escalate", "artifact")
        for e in workflow_edges
    ):
        defined_targets.add(blueprint.orchestrator.id)
    unplanned_transitions = sum(1 for sa_id in visited_subagents if defined_targets and sa_id not in defined_targets)
    loop_iterations = max(0, len(visited_subagents) - len(visited_set))

    pattern = blueprint.topology.pattern
    p_cfg = blueprint.topology.pattern_config
    pattern_warnings: List[str] = []
    pattern_adherence_penalties = 0
    pattern_efficiency_penalty = 0.0

    if pattern == "swarm-p2p":
        if p_cfg.deadlock_guard and handoffs_count > p_cfg.max_peer_handoffs:
            pattern_adherence_penalties += handoffs_count - p_cfg.max_peer_handoffs
            pattern_warnings.append(
                f"Swarm peer handoff cap exceeded: {handoffs_count} > max_peer_handoffs ({p_cfg.max_peer_handoffs})."
            )
        seq = [blueprint.orchestrator.id, *visited_subagents]
        has_abab = any(
            seq[i] == seq[i + 2] and seq[i + 1] == seq[i + 3] and seq[i] != seq[i + 1]
            for i in range(max(0, len(seq) - 3))
        )
        if has_abab:
            pattern_efficiency_penalty += 0.12
            pattern_warnings.append(
                "Detected ABAB ping-pong peer handoff oscillation in swarm-p2p trajectory."
            )
    elif pattern == "gated-verification":
        if loop_iterations > p_cfg.max_iterations:
            pattern_adherence_penalties += loop_iterations - p_cfg.max_iterations
            pattern_warnings.append(
                f"Gated verification exceeded max_iterations ({loop_iterations} > {p_cfg.max_iterations}); "
                f"escalation to `{p_cfg.escalation_target}` required."
            )
    elif pattern == "debate-consensus":
        judge_ids = {sa.id for sa in blueprint.subagents if "judge" in sa.id.lower()}
        if judge_ids and events and not (judge_ids & visited_set):
            pattern_adherence_penalties += 1
            pattern_warnings.append(
                f"Debate consensus run did not reach Consensus Judge ({', '.join(sorted(judge_ids))})."
            )
        if loop_iterations > p_cfg.max_debate_rounds:
            pattern_adherence_penalties += loop_iterations - p_cfg.max_debate_rounds
            pattern_warnings.append(
                f"Debate consensus exceeded max_debate_rounds ({loop_iterations} > {p_cfg.max_debate_rounds})."
            )
    elif pattern == "neuro-symbolic":
        if events and not has_deterministic_tool_exec:
            pattern_adherence_penalties += 1
            pattern_warnings.append(
                "Neuro-symbolic run completed without deterministic harness/shell verification signals."
            )
        if loop_iterations > p_cfg.max_repair_cycles:
            pattern_adherence_penalties += loop_iterations - p_cfg.max_repair_cycles
            pattern_warnings.append(
                f"Neuro-symbolic repair cycles exceeded max_repair_cycles ({loop_iterations} > {p_cfg.max_repair_cycles})."
            )
    elif pattern == "artifact-only-pipeline":
        req_stages = [e.target for e in required_subagent_edges]
        first_pos: Dict[str, int] = {}
        for idx_v, sa_id in enumerate(visited_subagents):
            if sa_id not in first_pos:
                first_pos[sa_id] = idx_v
        out_of_order = False
        for i in range(len(req_stages)):
            for j in range(i + 1, len(req_stages)):
                a, b = req_stages[i], req_stages[j]
                if a in first_pos and b in first_pos and first_pos[a] > first_pos[b]:
                    out_of_order = True
                    break
            if out_of_order:
                break
        if out_of_order:
            pattern_adherence_penalties += 1
            pattern_warnings.append(
                "Artifact-only pipeline stages executed out of sequential order."
            )

    denominator = max(1, handoffs_count + expected_edges_total + topology_violations_blocked)
    penalties = unplanned_transitions + topology_violations_blocked + skipped_required + pattern_adherence_penalties
    topology_adherence_score = round(max(0.0, min(1.0, 1.0 - (penalties / denominator))), 3)

    tool_retry_rate_pct = round((failed_tool_calls / total_tool_calls) * 100.0, 1) if total_tool_calls > 0 else 0.0
    budget_turn_ratio = total_turns / max(1, blueprint.orchestrator.budgets.max_turns)
    efficiency_penalty = (
        (failed_tool_calls * 0.08)
        + (redundant_reads_count * 0.04)
        + (max(0.0, budget_turn_ratio - 1.0) * 0.3)
        + pattern_efficiency_penalty
    )
    efficiency_score = round(max(0.1, min(1.0, 1.0 - efficiency_penalty)), 3)

    # Generate diagnostic bottleneck warnings
    bottleneck_warnings: List[str] = list(pattern_warnings)
    if not blueprint.subagents:
        bottleneck_warnings.append(
            "Single-agent topology (`solo`): Root orchestrator performed planning, editing, and verification in one shared context window without an independent Verifier subagent."
        )
    if skipped_required > 0:
        missing = [e.target for e in required_subagent_edges if e.target not in visited_set]
        bottleneck_warnings.append(
            f"Required subagent(s) skipped during run: {', '.join(missing)}."
        )
    if topology_violations_blocked > 0:
        bottleneck_warnings.append(
            f"Runtime hook guardrail blocked {topology_violations_blocked} out-of-policy tool/handoff attempt(s)."
        )
    if memory_blocked_writes_count > 0:
        bottleneck_warnings.append(
            f"Memory guardrail blocked {memory_blocked_writes_count} unauthorized write(s) to read-only memory stores."
        )
    if blueprint.has_memory_configuration() and total_tool_calls > 0 and memory_reads_count == 0:
        bottleneck_warnings.append(
            "Configured memory stores were never queried during execution (0 memory reads recorded)."
        )
    if failed_tool_calls > 0:
        bottleneck_warnings.append(
            f"Observed {failed_tool_calls} failed tool execution(s) ({tool_retry_rate_pct}% failure rate)."
        )
    for nb in node_stats.values():
        if nb.token_share_pct > 70.0 and len(node_stats) > 1:
            bottleneck_warnings.append(
                f"Context concentration bottleneck: `{nb.node_id}` consumed {nb.token_share_pct}% of all session tokens."
            )

    return TrajectoryMetrics(
        total_duration_ms=round(total_duration_ms, 2),
        total_turns=total_turns,
        total_tool_calls=total_tool_calls,
        failed_tool_calls=failed_tool_calls,
        tool_retry_rate_pct=tool_retry_rate_pct,
        redundant_reads_count=redundant_reads_count,
        total_input_tokens=total_in,
        total_output_tokens=total_out,
        total_cache_read_tokens=total_cache,
        total_tokens=total_tok,
        total_cost_usd=total_cost,
        handoffs_count=handoffs_count,
        expected_edges_total=expected_edges_total,
        expected_edges_traversed=expected_edges_traversed,
        unplanned_transitions=unplanned_transitions,
        topology_violations_blocked=topology_violations_blocked,
        loop_iterations=loop_iterations,
        topology_adherence_score=topology_adherence_score,
        efficiency_score=efficiency_score,
        per_node_breakdown=list(node_stats.values()),
        traversed_edges=traversed_edges,
        bottleneck_warnings=bottleneck_warnings,
        memory_reads_count=memory_reads_count,
        memory_writes_count=memory_writes_count,
        memory_blocked_writes_count=memory_blocked_writes_count,
    )
