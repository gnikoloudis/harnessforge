"""Native Harness Transcript & Stream JSONL Parsers (Claude Code, Antigravity, OpenCode)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.schemas.blueprint import HarnessType, canonical_model_harness, is_opencode_harness
from app.schemas.evaluation import TelemetryEvent
from app.utils.unicode import json_loads_sanitized, read_text_sanitized


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _detect_provider_and_tier(model: str, explicit_provider: Optional[str] = None) -> tuple[str, str]:
    """Infer (provider_id, tier_key) from a model ID or explicit provider."""
    m = (model or "").strip().lower()

    # 1. Detect provider
    if explicit_provider and explicit_provider.strip():
        provider = canonical_model_harness(explicit_provider.strip().lower())
    elif "/" in m:
        provider = m.split("/", 1)[0]
    elif "claude" in m or "opus" in m or "sonnet" in m or "haiku" in m:
        provider = "anthropic"
    elif "gemini" in m or "argon" in m or "neon" in m or "hydrogen" in m or m in ("pro", "flash"):
        provider = "google"
    elif "gpt" in m or m.startswith(("o1", "o3", "o4")):
        provider = "openai"
    elif "big-pickle" in m or "-free" in m:
        provider = "opencode"
    else:
        provider = "anthropic"

    # 2. Detect tier
    if "-free" in m or m == "free":
        tier = "free"
    elif "opus" in m or "xhigh" in m or "neon-high" in m or "hydrogen-high" in m or "reasoning" in m or m.startswith(("o1", "o3")):
        tier = "reasoning"
    elif "haiku" in m or "flash" in m or "lightning" in m or "fast" in m or "argon-low" in m or "mini" in m:
        tier = "fast"
    elif "argon-high" in m or "sonnet-5-5-high" in m or "big-pickle" in m or "coding" in m:
        tier = "coding"
    else:
        tier = "default"

    return provider, tier


def estimate_cost_usd(
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    model: str = "default",
    provider: Optional[str] = None,
) -> float:
    """Estimate token cost in USD using user-configurable per-provider/tier & per-model rates from AppUserConfig."""
    from app.config import TokenPriceRate, get_app_config

    pricing = get_app_config().token_pricing
    m_raw = (model or "").strip()
    m_lower = m_raw.lower()

    # 1. Exact per-model override (case-insensitive)
    rate: Optional[TokenPriceRate] = None
    for override_key, override_rate in pricing.model_overrides.items():
        if override_key.strip().lower() == m_lower:
            rate = override_rate
            break

    # 2. Provider + tier lookup
    if rate is None:
        prov_id, tier_key = _detect_provider_and_tier(m_raw, provider)
        prov_tiers = pricing.get_provider_tiers(prov_id)
        if prov_tiers:
            rate = prov_tiers.get(tier_key) or prov_tiers.get("default")
        if rate is None:
            fallback_tiers = pricing.providers.get("anthropic") or {}
            rate = fallback_tiers.get(tier_key) or fallback_tiers.get("default") or TokenPriceRate()

    in_rate = rate.input_per_1m / 1_000_000
    out_rate = rate.output_per_1m / 1_000_000
    cache_rate = rate.cache_read_per_1m / 1_000_000
    return round(input_tokens * in_rate + output_tokens * out_rate + cache_read_tokens * cache_rate, 6)


def parse_stream_json_line(
    run_id: str,
    harness: HarnessType,
    raw_line: str,
    active_agent: str = "root_orchestrator",
) -> Optional[TelemetryEvent]:
    """Parse a single JSONL line from Claude Code (`stream-json`), Antigravity (`transcript.jsonl`), or OpenCode (`--format json`)."""
    line = raw_line.strip()
    if not line or not line.startswith("{"):
        return None
    try:
        loaded = json_loads_sanitized(line)
        if not isinstance(loaded, dict):
            return None
        payload: Dict[str, Any] = loaded
    except Exception:
        return None

    timestamp = payload.get("created_at") or payload.get("timestamp") or _utc_now()

    # 1. Claude Code stream-json / session JSONL format
    if harness == "claude_code" or "message" in payload or payload.get("type") in ("assistant", "result", "user"):
        msg = payload.get("message", payload)
        usage = msg.get("usage") or payload.get("usage") or {}
        in_tok = int(usage.get("input_tokens", 0) or 0)
        out_tok = int(usage.get("output_tokens", 0) or 0)
        cache_read = int(usage.get("cache_read_input_tokens", 0) or 0)
        cache_write = int(usage.get("cache_creation_input_tokens", 0) or 0)
        model_name = msg.get("model") or payload.get("model") or "claude-sonnet-4"
        cost = float(payload.get("total_cost_usd") or estimate_cost_usd(in_tok, out_tok, cache_read, model_name))

        content_blocks = msg.get("content", [])
        if isinstance(content_blocks, list):
            for block in content_blocks:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "thinking":
                    return TelemetryEvent(
                        run_id=run_id,
                        timestamp=timestamp,
                        source="transcript",
                        event_type="AssistantThinking",
                        agent_id=active_agent,
                        status="info",
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        cache_read_tokens=cache_read,
                        cache_write_tokens=cache_write,
                        cost_usd=cost,
                        message=str(block.get("thinking", ""))[:500],
                    )
                if btype == "tool_use":
                    return TelemetryEvent(
                        run_id=run_id,
                        timestamp=timestamp,
                        source="transcript",
                        event_type="PreToolUse",
                        agent_id=active_agent,
                        tool_name=block.get("name", "tool"),
                        tool_input=block.get("input") if isinstance(block.get("input"), dict) else {},
                        status="ok",
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        cache_read_tokens=cache_read,
                        cache_write_tokens=cache_write,
                        cost_usd=cost,
                    )
                if btype == "text":
                    return TelemetryEvent(
                        run_id=run_id,
                        timestamp=timestamp,
                        source="transcript",
                        event_type="AssistantMessage",
                        agent_id=active_agent,
                        status="ok",
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        cache_read_tokens=cache_read,
                        cache_write_tokens=cache_write,
                        cost_usd=cost,
                        message=str(block.get("text", ""))[:800],
                    )

    # 2. Antigravity stream-json (`event`: `step_update` | `result`) and transcript.jsonl (`step_index`, `type`)
    if payload.get("event") in ("step_update", "result", "init"):
        ev_kind = payload.get("event")
        if ev_kind == "init":
            return None
        body = payload.get(ev_kind) or {}
        if not isinstance(body, dict):
            return None
        usage = body.get("usage") or {}
        in_tok = int(usage.get("input_tokens", 0) or 0)
        out_tok = int(usage.get("output_tokens", 0) or 0) + int(usage.get("thinking_tokens", 0) or 0)
        cache_read = int(usage.get("cache_read_tokens", 0) or 0)
        dur_ms = round(float(body.get("duration_seconds", 0.0) or 0.0) * 1000.0, 2)
        cost = estimate_cost_usd(in_tok, out_tok, cache_read, "pro")

        if ev_kind == "step_update":
            step_type = body.get("step_type", "")
            step_index = body.get("step_index")
            if step_type in ("user_input", "system_message"):
                return None
            text_delta = body.get("text_delta") or body.get("response") or ""
            tool_name = body.get("tool_name") or body.get("tool")
            tool_input = body.get("tool_input") if isinstance(body.get("tool_input"), dict) else {}

            if tool_name:
                t_name_str = str(tool_name)
                # Check if this tool call is delegating to a subagent
                if t_name_str in ("invoke_subagent", "Task", "Agent", "subagent"):
                    sub_id = (
                        tool_input.get("TypeName")
                        or tool_input.get("subagent_type")
                        or tool_input.get("name")
                        or tool_input.get("Role")
                        or "subagent"
                    )
                    role_desc = tool_input.get("Role") or ""
                    prompt_preview = str(tool_input.get("Prompt") or "")[:180]
                    msg = f"Delegating to subagent `{sub_id}`"
                    if role_desc and role_desc != sub_id:
                        msg += f" ({role_desc})"
                    if prompt_preview:
                        msg += f": {prompt_preview}..."
                    return TelemetryEvent(
                        run_id=run_id,
                        timestamp=timestamp,
                        source="transcript",
                        event_type="SubagentStart",
                        agent_id=str(sub_id),
                        tool_name=t_name_str,
                        tool_input=tool_input,
                        status="ok",
                        duration_ms=dur_ms,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        cache_read_tokens=cache_read,
                        cost_usd=cost,
                        message=msg,
                        metadata={"step_index": step_index},
                    )

                # Standard tool call summary
                arg_summary = ""
                for k in ("Path", "path", "file_path", "CommandLine", "command", "query", "Pattern"):
                    if k in tool_input and tool_input[k]:
                        arg_summary = f" -> `{str(tool_input[k])[:140]}`"
                        break
                msg = str(text_delta)[:400] if text_delta else f"Executing tool `{t_name_str}`{arg_summary}"
                return TelemetryEvent(
                    run_id=run_id,
                    timestamp=timestamp,
                    source="transcript",
                    event_type="PreToolUse",
                    agent_id=active_agent,
                    tool_name=t_name_str,
                    tool_input=tool_input,
                    status="ok",
                    duration_ms=dur_ms,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cache_read_tokens=cache_read,
                    cost_usd=cost,
                    message=msg,
                    metadata={"step_index": step_index},
                )

            # Only emit AssistantMessage when there is actual text content (suppress empty 'Step #N' headers)
            if text_delta:
                return TelemetryEvent(
                    run_id=run_id,
                    timestamp=timestamp,
                    source="transcript",
                    event_type="AssistantMessage",
                    agent_id=active_agent,
                    status="ok",
                    duration_ms=dur_ms,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cache_read_tokens=cache_read,
                    cost_usd=cost,
                    message=str(text_delta),
                    metadata={"step_index": step_index, "is_delta": True},
                )
            return None
        elif ev_kind == "result":
            resp_text = str(body.get("response") or "").strip()
            return TelemetryEvent(
                run_id=run_id,
                timestamp=timestamp,
                source="transcript",
                event_type="AssistantMessage",
                agent_id=active_agent,
                status="ok" if body.get("status") == "SUCCESS" else "error",
                duration_ms=dur_ms,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cache_read_tokens=cache_read,
                cost_usd=cost,
                message=f"[Session Result: {body.get('status')}] {resp_text[:1000]}",
                metadata={"step_index": "final_result"},
            )

    if "step_index" in payload or payload.get("type") == "PLANNER_RESPONSE":
        thinking = payload.get("thinking")
        tool_calls = payload.get("tool_calls") or []
        content = payload.get("content") or ""
        in_tok = int(payload.get("input_tokens", 450))
        out_tok = int(payload.get("output_tokens", max(80, len(str(content)) // 4)))
        cost = estimate_cost_usd(in_tok, out_tok, 0, "pro")

        if tool_calls and isinstance(tool_calls, list):
            first_tc = tool_calls[0] if isinstance(tool_calls[0], dict) else {}
            t_name = first_tc.get("name") or first_tc.get("tool_name") or "tool"
            t_args = first_tc.get("arguments") or first_tc.get("args") or {}
            return TelemetryEvent(
                run_id=run_id,
                timestamp=timestamp,
                source="transcript",
                event_type="PreToolUse",
                agent_id=active_agent,
                tool_name=t_name,
                tool_input=t_args if isinstance(t_args, dict) else {"raw": str(t_args)},
                status="ok",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost,
                message=str(thinking or content)[:500] if (thinking or content) else None,
            )
        if thinking or content:
            return TelemetryEvent(
                run_id=run_id,
                timestamp=timestamp,
                source="transcript",
                event_type="AssistantMessage",
                agent_id=active_agent,
                status="ok",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost,
                message=str(content or thinking)[:800],
            )

    # 3. OpenCode JSON event format
    if is_opencode_harness(harness) or "part" in payload or "tokens" in payload:
        part = payload.get("part") if isinstance(payload.get("part"), dict) else {}
        tokens = payload.get("tokens") or part.get("tokens") or {}
        in_tok = int(tokens.get("input", 0) or 0)
        out_tok = int(tokens.get("output", 0) or 0)
        cache_obj = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
        cache_read = int(cache_obj.get("read", 0) or 0)
        raw_cost = payload.get("cost") if payload.get("cost") is not None else part.get("cost")
        cost = float(raw_cost if raw_cost is not None else estimate_cost_usd(in_tok, out_tok, cache_read))
        event_text = (
            payload.get("text")
            or part.get("text")
            or payload.get("content")
            or part.get("content")
            or ""
        )
        if event_text or in_tok or out_tok:
            return TelemetryEvent(
                run_id=run_id,
                timestamp=timestamp,
                source="transcript",
                event_type="AssistantMessage",
                agent_id=active_agent,
                status="ok",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cache_read_tokens=cache_read,
                cost_usd=cost,
                message=str(event_text)[:800],
            )

    return None


def _candidate_harness_eval_paths(
    sandbox_dir: Path,
    filename: str,
    architecture_id: Optional[str] = None,
) -> List[Path]:
    """Return existing `.harness-eval/<filename>` candidates ordered by priority and plugin mtime."""
    candidates: List[Path] = [
        sandbox_dir / ".harness-eval" / filename,
        sandbox_dir / ".agents" / ".harness-eval" / filename,
        sandbox_dir / ".agent" / ".harness-eval" / filename,
    ]
    if architecture_id:
        candidates.append(sandbox_dir / ".agents" / "plugins" / architecture_id / ".harness-eval" / filename)
        candidates.append(sandbox_dir / ".agent" / "plugins" / architecture_id / ".harness-eval" / filename)

    plugin_candidates: List[Path] = []
    for base in (sandbox_dir / ".agents" / "plugins", sandbox_dir / ".agent" / "plugins"):
        if base.is_dir():
            plugin_candidates.extend(base.glob(f"*/.harness-eval/{filename}"))

    def _mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except Exception:
            return 0.0

    plugin_candidates.sort(key=_mtime, reverse=True)
    candidates.extend(plugin_candidates)

    existing: List[Path] = []
    seen: set[Path] = set()
    for cand in candidates:
        if cand.is_file():
            try:
                resolved = cand.resolve()
            except Exception:
                resolved = cand
            if resolved not in seen:
                seen.add(resolved)
                existing.append(cand)
    return existing


def locate_harness_eval_file(
    sandbox_dir: Path,
    filename: str,
    architecture_id: Optional[str] = None,
) -> Optional[Path]:
    """Locate a `.harness-eval/<filename>` across root, `.agents/`, and plugin-nested folders."""
    existing = _candidate_harness_eval_paths(sandbox_dir, filename, architecture_id=architecture_id)
    return existing[0] if existing else None


def load_harness_eval_state(
    sandbox_dir: Path,
    architecture_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Load the richest/freshest `.harness-eval/state.json` across root and plugin-nested locations."""
    candidates = _candidate_harness_eval_paths(sandbox_dir, "state.json", architecture_id=architecture_id)
    best_state: Dict[str, Any] = {}
    best_score: tuple[int, int, float, float, int] = (-1, -1, -1.0, -1.0, -999)

    for idx, state_path in enumerate(candidates):
        try:
            data = json_loads_sanitized(read_text_sanitized(state_path))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        t_paths = data.get("transcript_paths")
        has_transcripts = 1 if isinstance(t_paths, dict) and len(t_paths) > 0 else 0
        has_root_conv = 1 if str(data.get("root_conversation_id") or "").strip() else 0
        try:
            last_epoch = float(data.get("last_event_epoch") or 0.0)
        except Exception:
            last_epoch = 0.0
        try:
            mtime = state_path.stat().st_mtime
        except Exception:
            mtime = 0.0
        score = (has_transcripts, has_root_conv, last_epoch, mtime, -idx)
        if score > best_score:
            best_score = score
            best_state = data

    return best_state


def filter_events_to_latest_root_conversation(
    events: List[TelemetryEvent],
    preferred_root_conv_id: Optional[str] = None,
) -> List[TelemetryEvent]:
    """Scope hook/transcript telemetry events to the latest root conversation while preserving runner events."""
    root_ids = [
        str(ev.metadata.get("root_conversation_id")).strip()
        for ev in events
        if isinstance(ev.metadata, dict) and str(ev.metadata.get("root_conversation_id") or "").strip()
    ]
    if not root_ids:
        return events

    pref = str(preferred_root_conv_id or "").strip()
    target_root_id = pref if (pref and pref in root_ids) else root_ids[-1]
    filtered: List[TelemetryEvent] = []
    for ev in events:
        if ev.source == "runner":
            filtered.append(ev)
            continue
        ev_root = (
            str(ev.metadata.get("root_conversation_id") or "").strip()
            if isinstance(ev.metadata, dict)
            else ""
        )
        if ev_root == target_root_id:
            filtered.append(ev)
    return filtered


def collect_antigravity_transcript_usage(
    sandbox_dir: Path,
    state_data: Optional[Dict[str, Any]] = None,
    root_conversation_id: Optional[str] = None,
    architecture_id: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """Aggregate PLANNER_RESPONSE token usage, turns, and model-accurate cost per agent_id from transcript_paths."""
    state = (
        state_data
        if isinstance(state_data, dict)
        else load_harness_eval_state(sandbox_dir, architecture_id=architecture_id)
    )
    if not state:
        return {}

    state_root_conv = str(state.get("root_conversation_id") or "").strip()
    target_root_conv = str(root_conversation_id or "").strip()
    if target_root_conv and state_root_conv and target_root_conv != state_root_conv:
        return {}

    transcript_paths = state.get("transcript_paths")
    if not isinstance(transcript_paths, dict) or not transcript_paths:
        return {}

    conv_agents = state.get("conversation_agents") if isinstance(state.get("conversation_agents"), dict) else {}
    usage_by_agent: Dict[str, Dict[str, Any]] = {}
    seen_files: set[Path] = set()

    for conv_id, entry in transcript_paths.items():
        if isinstance(entry, dict):
            agent_id = str(entry.get("agent_id") or conv_agents.get(conv_id) or "").strip()
            raw_path = str(entry.get("path") or "").strip()
        elif isinstance(entry, str):
            agent_id = str(conv_agents.get(conv_id) or "").strip()
            raw_path = entry.strip()
        else:
            continue

        if not agent_id or not raw_path:
            continue

        t_path = Path(raw_path)
        if not t_path.is_absolute():
            rel_candidate = sandbox_dir / raw_path
            if rel_candidate.is_file():
                t_path = rel_candidate
        if not t_path.is_file():
            continue
        try:
            resolved_tp = t_path.resolve()
        except Exception:
            resolved_tp = t_path
        if resolved_tp in seen_files:
            continue
        seen_files.add(resolved_tp)

        in_sum = 0
        out_sum = 0
        cache_sum = 0
        turns_sum = 0
        cost_sum = 0.0

        for raw_line in read_text_sanitized(t_path).splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                obj = json_loads_sanitized(line)
            except Exception:
                continue
            if not isinstance(obj, dict) or obj.get("type") != "PLANNER_RESPONSE":
                continue
            usage_obj = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            in_raw = obj.get("input_tokens") if obj.get("input_tokens") is not None else usage_obj.get("input_tokens")
            out_raw = obj.get("output_tokens") if obj.get("output_tokens") is not None else usage_obj.get("output_tokens")
            cache_raw = (
                obj.get("cache_read_tokens")
                if obj.get("cache_read_tokens") is not None
                else usage_obj.get("cache_read_tokens")
            )
            in_tok = int(in_raw or 0)
            out_tok = int(out_raw or 0)
            cache_tok = int(cache_raw or 0)
            model_name = str(obj.get("model") or usage_obj.get("model") or "pro").strip() or "pro"
            in_sum += in_tok
            out_sum += out_tok
            cache_sum += cache_tok
            turns_sum += 1
            cost_sum += estimate_cost_usd(in_tok, out_tok, cache_read_tokens=cache_tok, model=model_name)

        if turns_sum > 0:
            agg = usage_by_agent.setdefault(
                agent_id,
                {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "total_tokens": 0,
                    "turns": 0,
                    "cost_usd": 0.0,
                },
            )
            agg["input_tokens"] += in_sum
            agg["output_tokens"] += out_sum
            agg["cache_read_tokens"] += cache_sum
            agg["total_tokens"] += in_sum + out_sum + cache_sum
            agg["turns"] += turns_sum
            agg["cost_usd"] = round(agg["cost_usd"] + cost_sum, 6)

    return usage_by_agent


def extract_latest_root_conversation_id(
    events: List[TelemetryEvent],
    fallback: Optional[str] = None,
) -> Optional[str]:
    """Return the latest non-empty metadata.root_conversation_id in `events`, or `fallback`."""
    root_ids = [
        str(ev.metadata.get("root_conversation_id")).strip()
        for ev in events
        if isinstance(ev.metadata, dict) and str(ev.metadata.get("root_conversation_id") or "").strip()
    ]
    if root_ids:
        return root_ids[-1]
    cleaned = str(fallback or "").strip()
    return cleaned or None


def collect_unseen_local_telemetry(
    run_id: str,
    sandbox_dir: Path,
    existing_events: List[TelemetryEvent],
    architecture_id: Optional[str] = None,
) -> List[TelemetryEvent]:
    """Read local `.harness-eval/telemetry.jsonl` and return events not already in `existing_events`."""
    seen_keys = {
        (ev.timestamp, ev.event_type, ev.agent_id, ev.tool_name)
        for ev in existing_events
    }
    unseen: List[TelemetryEvent] = []
    for le in ingest_local_telemetry_jsonl(
        run_id,
        sandbox_dir,
        existing_count=0,
        architecture_id=architecture_id,
    ):
        ev_key = (le.timestamp, le.event_type, le.agent_id, le.tool_name)
        if ev_key not in seen_keys:
            seen_keys.add(ev_key)
            unseen.append(le)
    return unseen


def ingest_local_telemetry_jsonl(
    run_id: str,
    sandbox_dir: Path,
    existing_count: int = 0,
    architecture_id: Optional[str] = None,
) -> List[TelemetryEvent]:
    """Ingest any events logged locally to .harness-eval/telemetry.jsonl that weren't received via HTTP."""
    jsonl_path = locate_harness_eval_file(sandbox_dir, "telemetry.jsonl", architecture_id=architecture_id)
    if jsonl_path is None:
        return []
    lines = read_text_sanitized(jsonl_path).splitlines()
    events: List[TelemetryEvent] = []
    for line in lines[existing_count:]:
        line = line.strip()
        if not line:
            continue
        try:
            data = json_loads_sanitized(line)
            if not isinstance(data, dict):
                continue
            data["run_id"] = run_id
            events.append(TelemetryEvent.model_validate(data))
        except Exception:
            continue
    return events
