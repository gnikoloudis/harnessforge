"""Async agent execution retry loop integrated with the TaskOutcomeMemory stdio MCP server."""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, TextIO, Union

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.utils.unicode import json_loads_sanitized


@dataclass
class StepExecutionResult:
    """Result returned by a single agent step execution."""

    success: bool
    outcome_text: str
    error_text: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AttemptRecord:
    """Telemetry record for a single execution attempt inside the retry loop."""

    attempt: int
    status: str
    outcome_text: str
    error_text: str = ""
    retry_guidance: Optional[str] = None
    recorded_outcome_id: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentLoopResult:
    """Final aggregated outcome of running the agent retry loop."""

    success: bool
    task_text: str
    harness: str
    attempts: List[AttemptRecord]
    final_outcome_text: str

    @property
    def total_attempts(self) -> int:
        return len(self.attempts)


StepExecutor = Callable[
    [str, int, Optional[str]],
    Union[StepExecutionResult, Awaitable[StepExecutionResult]],
]


def default_server_parameters(
    *,
    python_executable: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[Union[str, Path]] = None,
) -> StdioServerParameters:
    """Build default StdioServerParameters launching `app.mcp.memory_mcp_server`."""
    backend_dir = Path(__file__).resolve().parent.parent.parent
    resolved_cwd = str(cwd) if cwd is not None else str(backend_dir)
    return StdioServerParameters(
        command=python_executable or sys.executable,
        args=["-m", "app.mcp.memory_mcp_server"],
        env=dict(env) if env is not None else None,
        cwd=resolved_cwd,
    )


def _resolve_errlog(errlog: Optional[TextIO]) -> Any:
    """Return a TextIO/fd-backed stderr target safe under pytest capture on Windows."""
    if errlog is not None:
        return errlog
    for candidate in (sys.stderr, sys.__stderr__):
        if candidate is None:
            continue
        try:
            candidate.fileno()
            return candidate
        except Exception:
            continue
    return subprocess.DEVNULL


def _parse_call_tool_json(result: Any) -> Dict[str, Any]:
    """Decode JSON payload from an MCP CallToolResult, raising RuntimeError on tool errors."""
    content_blocks = getattr(result, "content", None) or []
    texts: List[str] = []
    for block in content_blocks:
        text_val = getattr(block, "text", None)
        if isinstance(text_val, str) and text_val.strip():
            texts.append(text_val)

    if getattr(result, "is_error", False) or getattr(result, "isError", False):
        err_msg = "\n".join(texts).strip() or str(result)
        raise RuntimeError(f"MCP tool call failed: {err_msg}")

    if texts:
        parsed = json_loads_sanitized(texts[0])
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Expected JSON object from MCP tool, got {type(parsed).__name__}.")
        return parsed

    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        if isinstance(structured.get("result"), str):
            parsed = json_loads_sanitized(structured["result"])
            if not isinstance(parsed, dict):
                raise RuntimeError(f"Expected JSON object from MCP tool, got {type(parsed).__name__}.")
            return parsed
        return structured

    raise RuntimeError("MCP tool returned no JSON text or structured content.")


async def run_agent_loop_with_session(
    session: Any,
    task_text: str,
    step_fn: StepExecutor,
    *,
    max_attempts: int = 3,
    harness: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    metadata_filter: Optional[Dict[str, Any]] = None,
    recall_limit: int = 5,
) -> AgentLoopResult:
    """Run an agent retry loop using an already-initialized MCP ClientSession."""
    if not task_text or not task_text.strip():
        raise ValueError("task_text must not be empty.")
    if isinstance(max_attempts, bool) or int(max_attempts) < 1:
        raise ValueError(f"max_attempts must be >= 1, got {max_attempts!r}.")
    if isinstance(recall_limit, bool) or int(recall_limit) < 1:
        raise ValueError(f"recall_limit must be >= 1, got {recall_limit!r}.")

    max_tries = int(max_attempts)
    limit = int(recall_limit)
    base_meta = dict(metadata) if metadata else {}
    attempts: List[AttemptRecord] = []
    latest_error = ""

    for attempt in range(1, max_tries + 1):
        retry_guidance: Optional[str] = None
        if attempt > 1:
            plan_args: Dict[str, Any] = {
                "task_text": task_text,
                "latest_error": latest_error,
                "limit": limit,
                "status": "failed",
            }
            if harness:
                plan_args["harness"] = harness
            if metadata_filter is not None:
                plan_args["metadata_filter"] = metadata_filter

            plan_res = await session.call_tool("prepare_retry_plan", arguments=plan_args)
            plan_payload = _parse_call_tool_json(plan_res)
            raw_plan = str(plan_payload.get("retry_plan") or "").strip()
            retry_guidance = raw_plan or None

        raw_step = step_fn(task_text, attempt, retry_guidance)
        step_result = await raw_step if inspect.isawaitable(raw_step) else raw_step
        if not isinstance(step_result, StepExecutionResult):
            raise TypeError(
                f"step_fn must return StepExecutionResult, got {type(step_result).__name__}."
            )

        attempt_status = "succeeded" if step_result.success else "failed"
        merged_meta = {**base_meta, **(step_result.metadata or {}), "attempt": attempt}
        outcome_text = step_result.outcome_text.strip()
        error_text = step_result.error_text.strip()
        if not step_result.success and error_text and error_text not in outcome_text:
            outcome_for_record = f"{outcome_text}\nError: {error_text}".strip() if outcome_text else error_text
        else:
            outcome_for_record = outcome_text or error_text or attempt_status

        rec_res = await session.call_tool(
            "record_outcome",
            arguments={
                "task_text": task_text,
                "outcome_text": outcome_for_record,
                "status": attempt_status,
                "harness": harness,
                "metadata": merged_meta,
            },
        )
        rec_payload = _parse_call_tool_json(rec_res)
        raw_id = rec_payload.get("id")
        recorded_id = int(raw_id) if raw_id is not None else None

        attempts.append(
            AttemptRecord(
                attempt=attempt,
                status=attempt_status,
                outcome_text=outcome_for_record,
                error_text=error_text,
                retry_guidance=retry_guidance,
                recorded_outcome_id=recorded_id,
                metadata=merged_meta,
            )
        )

        if step_result.success:
            return AgentLoopResult(
                success=True,
                task_text=task_text,
                harness=harness,
                attempts=attempts,
                final_outcome_text=outcome_for_record,
            )

        latest_error = error_text or outcome_for_record

    return AgentLoopResult(
        success=False,
        task_text=task_text,
        harness=harness,
        attempts=attempts,
        final_outcome_text=attempts[-1].outcome_text,
    )


async def run_agent_loop(
    task_text: str,
    step_fn: StepExecutor,
    *,
    max_attempts: int = 3,
    harness: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    metadata_filter: Optional[Dict[str, Any]] = None,
    recall_limit: int = 5,
    server_params: Optional[StdioServerParameters] = None,
    errlog: Optional[TextIO] = None,
) -> AgentLoopResult:
    """Spawn the TaskOutcomeMemory stdio MCP server and run the retry loop end-to-end."""
    params = server_params or default_server_parameters()
    resolved_errlog = _resolve_errlog(errlog)
    async with stdio_client(params, errlog=resolved_errlog) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            return await run_agent_loop_with_session(
                session,
                task_text,
                step_fn,
                max_attempts=max_attempts,
                harness=harness,
                metadata=metadata,
                metadata_filter=metadata_filter,
                recall_limit=recall_limit,
            )
