"""Tests for TaskOutcomeMemory MCP server, retry loop, CLI integration, and example configs."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import socket
import sqlite3
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import pytest
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.types import CallToolResult, TextContent
from typer.testing import CliRunner

from app.cli import app as cli_app
from app.mcp import memory_mcp_server
from app.mcp.memory_mcp_server import (
    LMStudioClient,
    TaskOutcomeConfig,
    TaskOutcomeService,
    TaskOutcomeStore,
    TaskOutcomeToolError,
    TaskOutcomeValidationError,
    configure_logging,
    cosine_similarity_unit,
    extract_and_clean_llm_message,
    metadata_matches,
    normalize_vector,
    pack_embedding,
    strip_think_and_outer_fences,
    unpack_embedding,
)
from app.mcp.server import mcp_server as core_mcp_server
from app.runner.agent_loop import (
    AgentLoopResult,
    StepExecutionResult,
    _parse_call_tool_json,
    _resolve_errlog,
    default_server_parameters,
    run_agent_loop,
    run_agent_loop_with_session,
)


def _deterministic_embed(text: str) -> List[float]:
    low = text.lower()
    vec = [
        1.0 if ("token" in low or "auth" in low) else 0.1,
        1.0 if ("sql" in low or "migration" in low) else 0.1,
        1.0 if ("timeout" in low or "retry" in low) else 0.1,
        max(0.1, float(len(low) % 17) / 17.0),
    ]
    return normalize_vector(vec)


class _MockLMStudioHandler(BaseHTTPRequestHandler):
    """Thread-safe loopback OpenAI-compatible LM Studio handler for stdio E2E tests."""

    protocol_version = "HTTP/1.1"
    recorded_requests: List[Tuple[str, Dict[str, Any]]] = []
    chat_reply_message: Dict[str, Any] = {
        "role": "assistant",
        "content": (
            "<think>Internal chain of thought that must be stripped.</think>\n"
            "```markdown\n"
            "Retry Plan:\n"
            "- Validate expiry with <= instead of <\n"
            "```python\n"
            "assert token_age <= max_age\n"
            "```\n"
            "```"
        ),
        "reasoning_content": "Unused reasoning content because content is populated.",
    }

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        # Silence BaseHTTPRequestHandler stderr/stdout logging during tests.
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8")
        payload = json.loads(raw_body) if raw_body else {}
        self.__class__.recorded_requests.append((self.path, payload))

        if self.path.endswith("/embeddings"):
            text = str(payload.get("input", ""))
            resp_obj = {
                "object": "list",
                "data": [{"object": "embedding", "index": 0, "embedding": _deterministic_embed(text)}],
                "model": payload.get("model", "mock-embed"),
            }
            status = 200
        elif self.path.endswith("/chat/completions"):
            resp_obj = {
                "id": "chatcmpl-mock-1",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": dict(self.__class__.chat_reply_message),
                        "finish_reason": "stop",
                    }
                ],
            }
            status = 200
        else:
            resp_obj = {"error": f"Unknown endpoint {self.path}"}
            status = 404

        encoded = json.dumps(resp_obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def test_config_from_env_and_validation(tmp_path: Path):
    """TaskOutcomeConfig loads defaults/env overrides and rejects invalid budgets."""
    default_cfg = TaskOutcomeConfig.from_env({})
    assert default_cfg.base_url == "http://localhost:1234/v1"
    assert default_cfg.embed_model == "text-embedding-qwen3-embedding-0.6b"
    assert default_cfg.chat_model == "deepseek/deepseek-r1-0528-qwen3-8b"
    assert default_cfg.max_tokens == 768
    assert default_cfg.timeout_sec == 180.0
    assert default_cfg.api_key == ""
    assert default_cfg.log_file == ""
    assert default_cfg.log_level == "INFO"

    custom_db = tmp_path / "custom.db"
    custom_log = tmp_path / "logs" / "memory.log"
    custom_cfg = TaskOutcomeConfig.from_env(
        {
            "LM_STUDIO_BASE_URL": "http://127.0.0.1:5555/v1/",
            "LM_STUDIO_EMBED_MODEL": "custom-embed",
            "LM_STUDIO_MODEL": "custom-reasoner",
            "LM_STUDIO_MAX_TOKENS": "1024",
            "LM_STUDIO_TIMEOUT_SEC": "210.5",
            "LM_STUDIO_API_KEY": "sk-local-test",
            "TASK_OUTCOME_DB_PATH": str(custom_db),
            "TASK_OUTCOME_LOG_FILE": str(custom_log),
            "TASK_OUTCOME_LOG_LEVEL": "debug",
        }
    )
    assert custom_cfg.base_url == "http://127.0.0.1:5555/v1"
    assert custom_cfg.embed_model == "custom-embed"
    assert custom_cfg.chat_model == "custom-reasoner"
    assert custom_cfg.max_tokens == 1024
    assert custom_cfg.timeout_sec == 210.5
    assert custom_cfg.api_key == "sk-local-test"
    assert custom_cfg.db_path == str(custom_db)
    assert custom_cfg.log_file == str(custom_log)
    assert custom_cfg.log_level == "DEBUG"

    for bad_env in (
        {"LM_STUDIO_MAX_TOKENS": "0"},
        {"LM_STUDIO_MAX_TOKENS": "not-an-int"},
        {"LM_STUDIO_TIMEOUT_SEC": "0"},
        {"LM_STUDIO_TIMEOUT_SEC": "-5"},
        {"LM_STUDIO_TIMEOUT_SEC": "nan"},
    ):
        with pytest.raises(ValueError):
            TaskOutcomeConfig.from_env(bad_env)


def test_vector_utilities_and_dimension_mismatch():
    """Verify L2 normalization, float32 pack/unpack, clamping, and mismatch RuntimeError."""
    normed = normalize_vector([3.0, 4.0])
    assert math.isclose(normed[0], 0.6, rel_tol=1e-6)
    assert math.isclose(normed[1], 0.8, rel_tol=1e-6)
    assert math.isclose(cosine_similarity_unit(normed, normed), 1.0, rel_tol=1e-6)
    assert math.isclose(cosine_similarity_unit([1.0, 0.0], [0.0, 1.0]), 0.0, abs_tol=1e-9)

    for bad_vec in ([], [0.0, 0.0], [1.0, float("nan")], [1.0, float("inf")], [True, 1.0]):
        with pytest.raises(ValueError):
            normalize_vector(bad_vec)  # type: ignore[arg-type]

    blob = pack_embedding([3.0, 4.0])
    assert len(blob) == 8
    unpacked = unpack_embedding(blob, expected_dim=2, row_id=7)
    assert math.isclose(unpacked[0], 0.6, rel_tol=1e-5)
    assert math.isclose(unpacked[1], 0.8, rel_tol=1e-5)

    with pytest.raises(RuntimeError, match="outcome id=7.*stored 2-d.*3-d"):
        unpack_embedding(blob, expected_dim=3, row_id=7)

    with pytest.raises(ValueError):
        unpack_embedding(b"\x00\x01\x02", expected_dim=1, row_id=1)

    with pytest.raises(RuntimeError):
        cosine_similarity_unit([1.0, 0.0], [1.0, 0.0, 0.0])


def test_metadata_subset_matching_bool_int_distinction():
    """Verify recursive subset matching and strict bool vs int discrimination."""
    row_meta = {
        "component": "auth",
        "retries": 1,
        "verified": True,
        "nested": {"env": "prod", "strict": False, "attempts": 0},
        "tags": [1, True],
    }
    assert metadata_matches(row_meta, {"component": "auth"})
    assert metadata_matches(row_meta, {"nested": {"env": "prod"}})
    assert metadata_matches(row_meta, {"verified": True, "retries": 1})
    assert metadata_matches(row_meta, {"nested": {"strict": False, "attempts": 0}})
    assert metadata_matches(row_meta, {"tags": [1, True]})

    # Python True == 1 and False == 0 must NOT match across bool/int types.
    assert not metadata_matches(row_meta, {"verified": 1})
    assert not metadata_matches(row_meta, {"retries": True})
    assert not metadata_matches(row_meta, {"nested": {"strict": 0}})
    assert not metadata_matches(row_meta, {"nested": {"attempts": False}})
    assert not metadata_matches(row_meta, {"tags": [True, 1]})
    assert not metadata_matches(row_meta, {"missing": "x"})


def test_store_schema_migration_and_filtered_recall(tmp_path: Path):
    """Verify PRAGMA auto-migration on legacy DB, SQL/metadata filters, and mismatch guards."""
    legacy_db = tmp_path / "legacy_outcomes.db"
    conn = sqlite3.connect(str(legacy_db))
    try:
        conn.execute(
            """
            CREATE TABLE task_outcomes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_text TEXT NOT NULL,
                outcome_text TEXT NOT NULL,
                status TEXT NOT NULL,
                embedding BLOB NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        legacy_blob = pack_embedding([1.0, 0.0, 0.0])
        conn.execute(
            "INSERT INTO task_outcomes (task_text, outcome_text, status, embedding, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("Legacy task", "Legacy failure", "failed", legacy_blob, "2026-01-01T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()

    store = TaskOutcomeStore(legacy_db)

    # Confirm missing columns and indexes were added by ensure_schema()
    check_conn = sqlite3.connect(str(legacy_db))
    try:
        col_names = {
            row[1] for row in check_conn.execute("PRAGMA table_info(task_outcomes)").fetchall()
        }
        assert {"id", "task_text", "outcome_text", "status", "harness", "metadata_json", "embedding", "created_at"} <= col_names
        idx_names = {
            row[1] for row in check_conn.execute("PRAGMA index_list(task_outcomes)").fetchall()
        }
        assert {"idx_task_outcomes_status", "idx_task_outcomes_harness"} <= idx_names
    finally:
        check_conn.close()

    # Add scoped rows (plus a 2-d mismatched row under another harness/metadata scope)
    r_auth = store.insert_outcome(
        task_text="Fix JWT boundary",
        outcome_text="Off-by-one failed",
        status="failed",
        harness="antigravity",
        metadata={"component": "auth", "strict": True, "attempt": 1},
        embedding=[0.9, 0.1, 0.0],
    )
    store.insert_outcome(
        task_text="Fix JWT boundary",
        outcome_text="All tests pass",
        status="succeeded",
        harness="antigravity",
        metadata={"component": "auth", "strict": True, "attempt": 2},
        embedding=[1.0, 0.0, 0.0],
    )
    store.insert_outcome(
        task_text="Other harness 2d vector",
        outcome_text="Different embed model dim",
        status="failed",
        harness="opencode",
        metadata={"component": "billing", "strict": 1},
        embedding=[1.0, 0.0],
    )

    # Filtering excludes the 2-d row BEFORE unpacking, so 3-d query succeeds cleanly.
    hits = store.query_outcomes(
        query_embedding=[1.0, 0.0, 0.0],
        status="failed",
        harness="antigravity",
        metadata_filter={"component": "auth", "strict": True},
        limit=5,
    )
    assert [h["id"] for h in hits] == [r_auth["id"]]

    # Bool vs int filter excludes strict=True when querying strict=1
    assert (
        store.query_outcomes(
            query_embedding=[1.0, 0.0, 0.0],
            harness="antigravity",
            metadata_filter={"strict": 1},
        )
        == []
    )

    # Verify tie-breaker ordering (-similarity, -id) and min_similarity
    r_tie1 = store.insert_outcome(
        task_text="Tie A",
        outcome_text="First",
        status="failed",
        harness="tie-test",
        embedding=[1.0, 0.0, 0.0],
    )
    r_tie2 = store.insert_outcome(
        task_text="Tie B",
        outcome_text="Second",
        status="failed",
        harness="tie-test",
        embedding=[1.0, 0.0, 0.0],
    )
    store.insert_outcome(
        task_text="Low sim",
        outcome_text="Third",
        status="failed",
        harness="tie-test",
        embedding=[0.0, 1.0, 0.0],
    )
    tie_hits = store.query_outcomes(
        query_embedding=[1.0, 0.0, 0.0],
        harness="tie-test",
        min_similarity=0.5,
        limit=5,
    )
    assert [h["id"] for h in tie_hits] == [r_tie2["id"], r_tie1["id"]]

    # When a matching row has mismatched dimensions, RuntimeError propagates immediately.
    with pytest.raises(RuntimeError, match="Embedding dimension mismatch"):
        store.query_outcomes(query_embedding=[1.0, 0.0, 0.0], harness="opencode")


def test_strip_think_outer_fences_and_reasoning_fallback():
    """Verify <think> stripping, single outer fence unwrapping, and reasoning_content fallback."""
    assert (
        strip_think_and_outer_fences("<THINK>secret thought</THINK>\n\nActionable plan")
        == "Actionable plan"
    )

    nested = (
        "<think>step 0</think>\n"
        "```markdown\n"
        "1. Fix check\n"
        "```python\n"
        "if age <= limit:\n"
        "    return True\n"
        "```\n"
        "2. Re-run pytest\n"
        "```"
    )
    assert strip_think_and_outer_fences(nested) == (
        "1. Fix check\n"
        "```python\n"
        "if age <= limit:\n"
        "    return True\n"
        "```\n"
        "2. Re-run pytest"
    )

    # Two separate fenced blocks must NOT be unwrapped.
    two_blocks = "```python\na = 1\n```\nThen verify:\n```bash\npytest -q\n```"
    assert strip_think_and_outer_fences(two_blocks) == two_blocks

    # reasoning_content fallback triggers ONLY when content is empty/whitespace/None.
    text1, fb1 = extract_and_clean_llm_message(
        {
            "content": "  Final answer  ",
            "reasoning_content": "Hidden chain",
            "reasoning": "Ollama reasoning",
        }
    )
    assert (text1, fb1) == ("Final answer", False)

    for empty_content in ("", "   \n ", None):
        text_fb, is_fb = extract_and_clean_llm_message(
            {
                "content": empty_content,
                "reasoning_content": "<think>ignored</think>\n```text\nUse fallback\n```",
                "reasoning": "Lower-precedence Ollama reasoning",
            }
        )
        assert (text_fb, is_fb) == ("Use fallback", True)

    # Ollama `reasoning` fallback triggers when both `content` and `reasoning_content` are empty/missing.
    for empty_val in ("", "   \t\n ", None):
        ollama_text, ollama_fb = extract_and_clean_llm_message(
            {
                "content": empty_val,
                "reasoning_content": empty_val,
                "reasoning": "<think>scratchpad</think>\n```markdown\nUse Ollama reasoning\n```",
            }
        )
        assert (ollama_text, ollama_fb) == ("Use Ollama reasoning", True)

    ollama_only, ollama_only_fb = extract_and_clean_llm_message(
        {"content": "", "reasoning": "Direct Ollama reasoning"}
    )
    assert (ollama_only, ollama_only_fb) == ("Direct Ollama reasoning", True)

    assert extract_and_clean_llm_message({}) == ("", False)
    assert extract_and_clean_llm_message({"content": " ", "reasoning_content": "", "reasoning": " \n "}) == ("", False)
    assert extract_and_clean_llm_message({"content": None, "reasoning_content": None, "reasoning": None}) == ("", False)


def test_lm_studio_client_post_json_error_handling():
    """Verify LMStudioClient._post_json translates HTTP, network, timeout, and JSON errors cleanly."""
    cfg = TaskOutcomeConfig(base_url="http://mock-lm.local/v1", timeout_sec=12.5)

    async def _post_with_handler(handler: Any, endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            client = LMStudioClient(cfg, client=http_client)
            return await client._post_json(endpoint, payload)

    # 1. HTTP 404 with JSON error payload
    def handler_404(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            request=request,
            json={"error": {"message": "model 'gemma4:e4b' not found"}},
        )

    with pytest.raises(RuntimeError) as exc_404:
        asyncio.run(_post_with_handler(handler_404, "/chat/completions", {"model": "gemma4:e4b"}))
    assert "LLM API HTTP 404 error from http://mock-lm.local/v1/chat/completions:" in str(exc_404.value)
    assert "model 'gemma4:e4b' not found" in str(exc_404.value)
    assert isinstance(exc_404.value.__cause__, httpx.HTTPStatusError)

    # 2. HTTP 500 with huge multiline plain-text body (collapsed, length-bounded)
    huge_body = "line one\n   line   two \t " + ("x" * 700)

    def handler_500_text(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request, text=huge_body)

    with pytest.raises(RuntimeError) as exc_500_text:
        asyncio.run(_post_with_handler(handler_500_text, "/embeddings", {"input": "abc"}))
    msg_500_text = str(exc_500_text.value)
    prefix_500 = "LLM API HTTP 500 error from http://mock-lm.local/v1/embeddings: "
    assert msg_500_text.startswith(prefix_500)
    detail_500 = msg_500_text[len(prefix_500) :]
    assert len(detail_500) <= 500
    assert detail_500.endswith("...")
    assert detail_500.startswith("line one line two ")

    # Direct surrogate sanitization check for _format_http_error_detail
    stub_resp = type("_StubResp", (), {"text": "err \ud800\n detail", "reason_phrase": ""})()
    assert memory_mcp_server._format_http_error_detail(stub_resp) == "err \ufffd detail"

    # 3. HTTP 500 with empty/whitespace body falls back to reason_phrase
    def handler_500_empty(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request, text="   \n  ")

    with pytest.raises(RuntimeError) as exc_500_empty:
        asyncio.run(_post_with_handler(handler_500_empty, "/embeddings", {"input": "abc"}))
    assert str(exc_500_empty.value) == (
        "LLM API HTTP 500 error from http://mock-lm.local/v1/embeddings: Internal Server Error"
    )

    # 4. ConnectError
    def handler_connect_err(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(RuntimeError) as exc_conn:
        asyncio.run(_post_with_handler(handler_connect_err, "/embeddings", {"input": "abc"}))
    assert (
        str(exc_conn.value)
        == "Connection error calling http://mock-lm.local/v1/embeddings (ConnectError): connection refused"
    )
    assert isinstance(exc_conn.value.__cause__, httpx.ConnectError)

    # 5. ReadTimeout
    def handler_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out reading", request=request)

    with pytest.raises(RuntimeError) as exc_to:
        asyncio.run(_post_with_handler(handler_timeout, "/chat/completions", {"messages": []}))
    assert (
        str(exc_to.value)
        == "Timed out after 12.5s calling http://mock-lm.local/v1/chat/completions (ReadTimeout): timed out reading"
    )
    assert isinstance(exc_to.value.__cause__, httpx.ReadTimeout)

    # 6. Invalid JSON 200 response
    def handler_bad_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, request=request, content=b"<html>not json</html>")

    with pytest.raises(RuntimeError) as exc_json:
        asyncio.run(_post_with_handler(handler_bad_json, "/embeddings", {"input": "abc"}))
    assert "Invalid JSON response from LLM API /embeddings (http://mock-lm.local/v1/embeddings):" in str(
        exc_json.value
    )
    assert isinstance(exc_json.value.__cause__, ValueError)

    # 7. Non-dict JSON 200 response
    def handler_list_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, request=request, json=[1, 2, 3])

    with pytest.raises(RuntimeError, match=r"Expected JSON object from LM Studio /embeddings, got list\."):
        asyncio.run(_post_with_handler(handler_list_json, "/embeddings", {"input": "abc"}))


def test_prepare_retry_plan_service_and_lm_studio_client(tmp_path: Path):
    """Verify LMStudioClient requests/headers and TaskOutcomeService.prepare_retry_plan."""
    captured_requests: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={"data": [{"embedding": _deterministic_embed(body["input"])}]},
            )
        assert body["max_tokens"] == 512
        assert body["temperature"] == 0.2
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "   ",
                            "reasoning_content": "<think>hmm</think>\n```md\nFix off-by-one boundary\n```",
                        }
                    }
                ]
            },
        )

    cfg = TaskOutcomeConfig(
        base_url="http://mock-lm.local/v1",
        max_tokens=512,
        timeout_sec=45.0,
        api_key="secret-key",
        db_path=str(tmp_path / "svc.db"),
    )
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = TaskOutcomeService(
        config=cfg,
        llm_client=LMStudioClient(cfg, client=mock_http),
    )

    async def _run() -> Dict[str, Any]:
        try:
            await service.record_outcome(
                task_text="Fix token validator",
                outcome_text="AssertionError: expected False at boundary",
                status="failed",
                harness="claude_code",
                metadata={"suite": "auth", "strict": True},
            )
            return await service.prepare_retry_plan(
                task_text="Fix token validator",
                latest_error="AssertionError at expiry == now",
                status="failed",
                harness="claude_code",
                metadata_filter={"suite": "auth"},
            )
        finally:
            await mock_http.aclose()

    res = asyncio.run(_run())
    assert res["status"] == "success"
    assert res["retry_plan"] == "Fix off-by-one boundary"
    assert res["used_reasoning_fallback"] is True
    assert res["matched_outcomes_count"] == 1
    assert all(req.headers.get("Authorization") == "Bearer secret-key" for req in captured_requests)


def test_mcp_call_tool_record_and_recall_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify MCPServer.call_tool dispatch for record_outcome, recall_outcomes, and mismatch error."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockLMStudioHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    db_path = tmp_path / "call_tool.db"
    monkeypatch.setenv("LM_STUDIO_BASE_URL", f"http://127.0.0.1:{port}/v1")
    monkeypatch.setenv("TASK_OUTCOME_DB_PATH", str(db_path))

    try:
        rec_res = asyncio.run(
            memory_mcp_server.mcp_server.call_tool(
                "record_outcome",
                {
                    "task_text": "Fix auth token boundary",
                    "outcome_text": "Rejected valid boundary token",
                    "status": "failed",
                    "harness": "claude_code",
                    "metadata": {"suite": "auth", "strict": True},
                },
            )
        )
        assert rec_res.is_error is False
        rec_payload = _parse_call_tool_json(rec_res)
        assert rec_payload["status"] == "success"
        assert rec_payload["embedding_dim"] == 4

        recall_res = asyncio.run(
            memory_mcp_server.mcp_server.call_tool(
                "recall_outcomes",
                {
                    "query": "auth token boundary",
                    "status": "failed",
                    "harness": "claude_code",
                    "metadata_filter": {"suite": "auth", "strict": True},
                    "limit": 3,
                },
            )
        )
        assert recall_res.is_error is False
        recall_payload = _parse_call_tool_json(recall_res)
        assert recall_payload["count"] == 1
        assert recall_payload["outcomes"][0]["id"] == rec_payload["id"]

        # Inject a 2-d embedding directly into SQLite to verify MCP call_tool surfaces error
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                "INSERT INTO task_outcomes (task_text, outcome_text, status, harness, metadata_json, embedding, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "Bad dim row",
                    "Wrong embed dim",
                    "failed",
                    "broken_dim",
                    "{}",
                    struct.pack("<2f", 1.0, 0.0),
                    "2026-01-01T00:00:00Z",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # Direct tool function propagates RuntimeError immediately
        with pytest.raises(RuntimeError, match="Embedding dimension mismatch"):
            asyncio.run(
                memory_mcp_server.recall_outcomes(query="Bad dim row", harness="broken_dim")
            )

        # In-process MCPServer.call_tool preserves deliberate ToolError text instead of UnexpectedToolError
        with pytest.raises(ToolError) as exc_info:
            asyncio.run(
                memory_mcp_server.mcp_server.call_tool(
                    "recall_outcomes",
                    {"query": "Bad dim row", "harness": "broken_dim"},
                )
            )
        assert not isinstance(exc_info.value, UnexpectedToolError)
        assert "Embedding dimension mismatch" in str(exc_info.value)
        assert isinstance(exc_info.value.__cause__, RuntimeError)
        assert "Embedding dimension mismatch" in str(exc_info.value.__cause__)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_stderr_only_logging_and_optional_log_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify configure_logging writes exclusively to stderr (never stdout) + optional log file."""
    fake_stdout = io.StringIO()
    fake_stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setattr(sys, "stderr", fake_stderr)

    log_file = tmp_path / "nested" / "task_outcome.log"
    lgr = configure_logging(level="INFO", log_file=log_file)
    try:
        assert lgr.propagate is False
        lgr.info("stderr-only diagnostic line")

        assert fake_stdout.getvalue() == ""
        assert "stderr-only diagnostic line" in fake_stderr.getvalue()
        assert log_file.exists()
        assert "stderr-only diagnostic line" in log_file.read_text(encoding="utf-8")
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("httpcore").level == logging.WARNING
    finally:
        for h in list(lgr.handlers):
            lgr.removeHandler(h)
            if isinstance(h, logging.FileHandler):
                h.close()


def test_mcp_registration_cli_isolation_and_example_configs(monkeypatch: pytest.MonkeyPatch):
    """Verify TaskOutcomeMemory MCP tools, CLI memory-start, core server isolation, and example configs."""
    assert isinstance(memory_mcp_server.mcp_server, MCPServer)
    mem_tools = asyncio.run(memory_mcp_server.mcp_server.list_tools())
    mem_tool_names = {t.name for t in mem_tools}
    assert mem_tool_names == {"record_outcome", "recall_outcomes", "prepare_retry_plan"}
    for tool in mem_tools:
        assert isinstance(tool.description, str) and tool.description.strip()
        assert tool.input_schema.get("type") == "object"

    # Repository invariant: core HarnessForge MCP server retains its exact 21 tools.
    core_tools = asyncio.run(core_mcp_server.list_tools())
    assert len(core_tools) == 21

    # CLI `mcp memory-start` calls memory_mcp_server.main cleanly without changing `mcp start`.
    invoked: List[str] = []
    monkeypatch.setattr(memory_mcp_server, "main", lambda: invoked.append("memory-start"))
    runner = CliRunner()
    cli_res = runner.invoke(cli_app, ["mcp", "memory-start"])
    assert cli_res.exit_code == 0, cli_res.output
    assert invoked == ["memory-start"]

    # Example client configs match expected Antigravity, OpenCode v1, and OpenCode v2 schemas.
    examples_dir = Path(__file__).resolve().parents[2] / "docs" / "examples"
    agy_cfg = json.loads((examples_dir / "antigravity.mcp_config.json").read_text(encoding="utf-8"))
    assert agy_cfg["mcpServers"]["task-outcome-memory"]["timeout"] == 240000
    assert agy_cfg["mcpServers"]["task-outcome-memory"]["args"] == ["-m", "app.mcp.memory_mcp_server"]

    oc1_cfg = json.loads((examples_dir / "opencode.v1.json").read_text(encoding="utf-8"))
    assert oc1_cfg["mcp"]["task-outcome-memory"]["type"] == "local"
    assert oc1_cfg["mcp"]["task-outcome-memory"]["timeout"] == 240000
    assert "environment" in oc1_cfg["mcp"]["task-outcome-memory"]

    oc2_cfg = json.loads((examples_dir / "opencode.v2.json").read_text(encoding="utf-8"))
    assert oc2_cfg["mcp"]["servers"]["task-outcome-memory"]["type"] == "local"
    assert oc2_cfg["mcp"]["servers"]["task-outcome-memory"]["timeout"] == 240000
    assert "environment" in oc2_cfg["mcp"]["servers"]["task-outcome-memory"]


def test_agent_loop_unit_retry_and_exhaustion():
    """Verify unit agent_loop retry guidance flow, exhaustion, and _parse_call_tool_json."""

    class _FakeSession:
        def __init__(self) -> None:
            self.calls: List[Tuple[str, Dict[str, Any]]] = []
            self._next_id = 1

        async def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> CallToolResult:
            args = dict(arguments or {})
            self.calls.append((name, args))
            if name == "record_outcome":
                oid = self._next_id
                self._next_id += 1
                payload = {"status": "success", "id": oid}
            elif name == "prepare_retry_plan":
                payload = {
                    "status": "success",
                    "retry_plan": "Check boundary <= condition before returning.",
                    "used_reasoning_fallback": False,
                    "matched_outcomes_count": 1,
                    "matched_outcomes": [],
                }
            else:
                raise AssertionError(f"Unexpected tool: {name}")
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps(payload))],
                isError=False,
            )

    # 1. Fail attempt 1, receive retry guidance on attempt 2, succeed.
    session_ok = _FakeSession()
    seen_guidance: List[Optional[str]] = []

    def step_recover(task: str, attempt: int, guidance: Optional[str]) -> StepExecutionResult:
        seen_guidance.append(guidance)
        if attempt == 1:
            return StepExecutionResult(
                success=False,
                outcome_text="Attempt 1 test failure",
                error_text="AssertionError: off-by-one",
                metadata={"step_tag": "initial"},
            )
        return StepExecutionResult(
            success=True,
            outcome_text=f"Fixed on attempt {attempt}",
            metadata={"step_tag": "patched"},
        )

    res_ok: AgentLoopResult = asyncio.run(
        run_agent_loop_with_session(
            session_ok,
            "Fix token off-by-one",
            step_recover,
            max_attempts=3,
            harness="antigravity",
            metadata={"project": "auth"},
            metadata_filter={"project": "auth"},
        )
    )
    assert res_ok.success is True
    assert res_ok.total_attempts == 2
    assert seen_guidance == [None, "Check boundary <= condition before returning."]
    assert [c[0] for c in session_ok.calls] == ["record_outcome", "prepare_retry_plan", "record_outcome"]
    plan_call_args = session_ok.calls[1][1]
    assert plan_call_args["status"] == "failed"
    assert plan_call_args["harness"] == "antigravity"
    assert plan_call_args["metadata_filter"] == {"project": "auth"}
    assert "AssertionError: off-by-one" in plan_call_args["latest_error"]

    # 2. Exhaustion after max_attempts
    session_fail = _FakeSession()

    async def step_always_fail(task: str, attempt: int, guidance: Optional[str]) -> StepExecutionResult:
        return StepExecutionResult(
            success=False,
            outcome_text=f"Still failing at {attempt}",
            error_text=f"Err-{attempt}",
        )

    res_fail = asyncio.run(
        run_agent_loop_with_session(
            session_fail,
            "Unresolved issue",
            step_always_fail,
            max_attempts=2,
            harness="opencode",
        )
    )
    assert res_fail.success is False
    assert res_fail.total_attempts == 2
    assert [a.status for a in res_fail.attempts] == ["failed", "failed"]

    # 3. _parse_call_tool_json error & structured_content handling
    err_res = CallToolResult(
        content=[TextContent(type="text", text="Dimension mismatch")],
        isError=True,
    )
    with pytest.raises(RuntimeError, match="Dimension mismatch"):
        _parse_call_tool_json(err_res)

    struct_res = CallToolResult(
        content=[],
        structuredContent={"result": json.dumps({"status": "success", "id": 9})},
        isError=False,
    )
    assert _parse_call_tool_json(struct_res) == {"status": "success", "id": 9}


def test_stdio_e2e_agent_loop_with_loopback_mock_lm_studio(tmp_path: Path):
    """End-to-end stdio ClientSession test spawning memory_mcp_server against loopback HTTP server."""
    _MockLMStudioHandler.recorded_requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockLMStudioHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    db_path = tmp_path / "e2e_task_outcomes.db"
    log_path = tmp_path / "logs" / "e2e_mcp.log"
    params = default_server_parameters(
        env={
            "LM_STUDIO_BASE_URL": f"http://127.0.0.1:{port}/v1",
            "LM_STUDIO_TIMEOUT_SEC": "15.0",
            "TASK_OUTCOME_DB_PATH": str(db_path),
            "TASK_OUTCOME_LOG_FILE": str(log_path),
            "TASK_OUTCOME_LOG_LEVEL": "INFO",
        }
    )

    observed_guidances: List[Optional[str]] = []

    async def e2e_step(task_text: str, attempt: int, retry_guidance: Optional[str]) -> StepExecutionResult:
        observed_guidances.append(retry_guidance)
        if attempt == 1:
            return StepExecutionResult(
                success=False,
                outcome_text="Auth boundary test failed on attempt 1",
                error_text="Token expiry off-by-one at boundary",
            )
        assert retry_guidance is not None
        assert "<think>" not in retry_guidance.lower()
        assert "Validate expiry with <= instead of <" in retry_guidance
        assert "```python" in retry_guidance
        return StepExecutionResult(
            success=True,
            outcome_text="Auth boundary fixed and verified",
        )

    try:
        result = asyncio.run(
            run_agent_loop(
                "Fix token expiry boundary check",
                e2e_step,
                max_attempts=3,
                harness="antigravity",
                metadata={"component": "auth", "strict": True},
                metadata_filter={"component": "auth", "strict": True},
                server_params=params,
            )
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    assert result.success is True
    assert result.total_attempts == 2
    assert observed_guidances[0] is None
    assert observed_guidances[1] is not None
    assert not observed_guidances[1].startswith("```markdown")
    assert "```python" in observed_guidances[1]

    # Verify SQLite persistence across stdio process
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT id, status, harness, metadata_json, length(embedding) FROM task_outcomes ORDER BY id"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 2
    assert rows[0][1] == "failed" and rows[0][2] == "antigravity" and rows[0][4] == 16
    assert rows[1][1] == "succeeded" and rows[1][2] == "antigravity" and rows[1][4] == 16
    assert json.loads(rows[0][3])["attempt"] == 1
    assert json.loads(rows[1][3])["attempt"] == 2
    assert log_path.exists()
    assert "Starting TaskOutcomeMemory MCP server" in log_path.read_text(encoding="utf-8")


def _unused_loopback_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _extract_runtime_errors(exc: BaseException) -> List[RuntimeError]:
    if isinstance(exc, BaseExceptionGroup):
        found: List[RuntimeError] = []
        for sub in exc.exceptions:
            found.extend(_extract_runtime_errors(sub))
        return found
    if isinstance(exc, RuntimeError):
        return [exc]
    return []


def test_task_outcome_error_subclasses_and_validation_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify ToolError subclasses and verbatim validation error propagation in MCP + stdio."""
    assert issubclass(TaskOutcomeToolError, (ToolError, RuntimeError))
    assert issubclass(TaskOutcomeValidationError, (ToolError, ValueError))
    assert not issubclass(TaskOutcomeToolError, UnexpectedToolError)
    assert not issubclass(TaskOutcomeValidationError, UnexpectedToolError)

    db_path = tmp_path / "validation.db"
    monkeypatch.setenv("LM_STUDIO_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("TASK_OUTCOME_DB_PATH", str(db_path))

    # Direct async tool call raises TaskOutcomeValidationError (a ValueError & ToolError)
    with pytest.raises(TaskOutcomeValidationError, match="metadata must be a valid JSON object string"):
        asyncio.run(
            memory_mcp_server.record_outcome(
                task_text="Fix bug",
                outcome_text="Failed",
                status="failed",
                metadata="{not-json",
            )
        )

    # In-process MCPServer.call_tool surfaces exact validation message without UnexpectedToolError
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(
            memory_mcp_server.mcp_server.call_tool(
                "recall_outcomes",
                {"query": "Fix bug", "metadata_filter": "{not-json"},
            )
        )
    assert not isinstance(exc_info.value, UnexpectedToolError)
    assert isinstance(exc_info.value.__cause__, TaskOutcomeValidationError)
    assert "metadata_filter must be a valid JSON object string" in str(exc_info.value)

    # Stdio ClientSession surfaces exact validation text in CallToolResult(is_error=True)
    params = default_server_parameters(
        env={
            "LM_STUDIO_BASE_URL": "http://127.0.0.1:1/v1",
            "TASK_OUTCOME_DB_PATH": str(db_path),
        }
    )

    async def _call_invalid_over_stdio() -> CallToolResult:
        async with stdio_client(params, errlog=_resolve_errlog(None)) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                return await session.call_tool(
                    "record_outcome",
                    arguments={
                        "task_text": "Fix bug",
                        "outcome_text": "Failed",
                        "status": "failed",
                        "metadata": "{not-json",
                    },
                )

    stdio_res = asyncio.run(_call_invalid_over_stdio())
    assert stdio_res.is_error is True
    err_texts = [getattr(block, "text", "") for block in stdio_res.content]
    combined = "\n".join(err_texts)
    assert "metadata must be a valid JSON object string" in combined
    assert combined != "Error executing tool record_outcome"


def test_mcp_and_stdio_surface_http_404_and_connection_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify HTTP 404 model-not-found and connection errors propagate verbatim in call_tool & stdio."""

    class _Chat404Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            payload = json.loads(raw_body) if raw_body else {}
            if self.path.endswith("/embeddings"):
                if payload.get("model") == "missing-embed":
                    status = 404
                    resp_obj: Dict[str, Any] = {"error": {"message": "model 'missing-embed' not found"}}
                else:
                    status = 200
                    resp_obj = {
                        "object": "list",
                        "data": [
                            {
                                "object": "embedding",
                                "index": 0,
                                "embedding": _deterministic_embed(str(payload.get("input", ""))),
                            }
                        ],
                    }
            elif self.path.endswith("/chat/completions"):
                status = 404
                resp_obj = {"error": {"message": "model 'gemma4:e4b' not found"}}
            else:
                status = 404
                resp_obj = {"error": f"Unknown path {self.path}"}

            encoded = json.dumps(resp_obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Chat404Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    db_path = tmp_path / "errors.db"
    base_url = f"http://127.0.0.1:{port}/v1"

    try:
        # 1. In-process call_tool: prepare_retry_plan 404 on /chat/completions
        monkeypatch.setenv("LM_STUDIO_BASE_URL", base_url)
        monkeypatch.setenv("LM_STUDIO_MODEL", "gemma4:e4b")
        monkeypatch.setenv("LM_STUDIO_EMBED_MODEL", "ok-embed")
        monkeypatch.setenv("TASK_OUTCOME_DB_PATH", str(db_path))

        with pytest.raises(ToolError) as exc_plan_404:
            asyncio.run(
                memory_mcp_server.mcp_server.call_tool(
                    "prepare_retry_plan",
                    {"task_text": "Fix auth bug", "latest_error": "Token expired"},
                )
            )
        assert not isinstance(exc_plan_404.value, UnexpectedToolError)
        assert isinstance(exc_plan_404.value.__cause__, TaskOutcomeToolError)
        assert "LLM API HTTP 404 error" in str(exc_plan_404.value)
        assert "model 'gemma4:e4b' not found" in str(exc_plan_404.value)

        # 2. In-process call_tool: record_outcome 404 on /embeddings
        monkeypatch.setenv("LM_STUDIO_EMBED_MODEL", "missing-embed")
        with pytest.raises(ToolError) as exc_rec_404:
            asyncio.run(
                memory_mcp_server.mcp_server.call_tool(
                    "record_outcome",
                    {"task_text": "Fix auth bug", "outcome_text": "Failed", "status": "failed"},
                )
            )
        assert not isinstance(exc_rec_404.value, UnexpectedToolError)
        assert "LLM API HTTP 404 error" in str(exc_rec_404.value)
        assert "model 'missing-embed' not found" in str(exc_rec_404.value)

        # 3. Stdio run_agent_loop: prepare_retry_plan 404 surfaces detailed error instead of opaque wrapper
        stdio_params_404 = default_server_parameters(
            env={
                "LM_STUDIO_BASE_URL": base_url,
                "LM_STUDIO_EMBED_MODEL": "ok-embed",
                "LM_STUDIO_MODEL": "gemma4:e4b",
                "LM_STUDIO_TIMEOUT_SEC": "10.0",
                "TASK_OUTCOME_DB_PATH": str(tmp_path / "stdio_404_plan.db"),
            }
        )

        def _fail_once(task: str, attempt: int, guidance: Optional[str]) -> StepExecutionResult:
            return StepExecutionResult(success=False, outcome_text="Attempt failed", error_text="Err")

        with pytest.raises((RuntimeError, BaseExceptionGroup)) as exc_stdio_plan:
            asyncio.run(
                run_agent_loop(
                    "Fix auth bug",
                    _fail_once,
                    max_attempts=2,
                    server_params=stdio_params_404,
                )
            )
        plan_errs = _extract_runtime_errors(exc_stdio_plan.value)
        assert any(
            "LLM API HTTP 404 error" in str(err) and "model 'gemma4:e4b' not found" in str(err)
            for err in plan_errs
        )

        # 4. Stdio run_agent_loop: record_outcome 404 on /embeddings
        stdio_params_rec_404 = default_server_parameters(
            env={
                "LM_STUDIO_BASE_URL": base_url,
                "LM_STUDIO_EMBED_MODEL": "missing-embed",
                "LM_STUDIO_TIMEOUT_SEC": "10.0",
                "TASK_OUTCOME_DB_PATH": str(tmp_path / "stdio_404_rec.db"),
            }
        )
        with pytest.raises((RuntimeError, BaseExceptionGroup)) as exc_stdio_rec:
            asyncio.run(
                run_agent_loop(
                    "Fix auth bug",
                    _fail_once,
                    max_attempts=2,
                    server_params=stdio_params_rec_404,
                )
            )
        rec_errs = _extract_runtime_errors(exc_stdio_rec.value)
        assert any(
            "LLM API HTTP 404 error" in str(err) and "model 'missing-embed' not found" in str(err)
            for err in rec_errs
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    # 5. Connection error in both mcp_server.call_tool and stdio run_agent_loop
    dead_url = f"http://127.0.0.1:{_unused_loopback_port()}/v1"
    monkeypatch.setenv("LM_STUDIO_BASE_URL", dead_url)
    monkeypatch.setenv("LM_STUDIO_TIMEOUT_SEC", "5.0")
    monkeypatch.setenv("TASK_OUTCOME_DB_PATH", str(tmp_path / "conn_err.db"))

    with pytest.raises(ToolError) as exc_conn_tool:
        asyncio.run(
            memory_mcp_server.mcp_server.call_tool(
                "prepare_retry_plan",
                {"task_text": "Fix auth bug"},
            )
        )
    assert not isinstance(exc_conn_tool.value, UnexpectedToolError)
    assert f"Connection error calling {dead_url}/embeddings (ConnectError)" in str(exc_conn_tool.value)

    dead_params = default_server_parameters(
        env={
            "LM_STUDIO_BASE_URL": dead_url,
            "LM_STUDIO_TIMEOUT_SEC": "5.0",
            "TASK_OUTCOME_DB_PATH": str(tmp_path / "stdio_conn_err.db"),
        }
    )
    with pytest.raises((RuntimeError, BaseExceptionGroup)) as exc_stdio_conn:
        asyncio.run(
            run_agent_loop(
                "Fix auth bug",
                lambda task, attempt, guidance: StepExecutionResult(success=False, outcome_text="Fail"),
                max_attempts=2,
                server_params=dead_params,
            )
        )
    conn_errs = _extract_runtime_errors(exc_stdio_conn.value)
    assert any(
        f"Connection error calling {dead_url}/embeddings (ConnectError)" in str(err)
        for err in conn_errs
    )


def test_prepare_retry_plan_ollama_reasoning_fallback_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify prepare_retry_plan succeeds via call_tool and stdio when Ollama sets message.reasoning."""

    class _OllamaReasoningHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            payload = json.loads(raw_body) if raw_body else {}
            if self.path.endswith("/embeddings"):
                resp_obj: Dict[str, Any] = {
                    "object": "list",
                    "data": [
                        {
                            "object": "embedding",
                            "index": 0,
                            "embedding": _deterministic_embed(str(payload.get("input", ""))),
                        }
                    ],
                }
            else:
                resp_obj = {
                    "id": "chatcmpl-ollama-1",
                    "object": "chat.completion",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning": (
                                    "<think>Evaluating token check</think>\n"
                                    "```markdown\n"
                                    "Compare age <= max_age before rejecting token\n"
                                    "```"
                                ),
                            },
                            "finish_reason": "stop",
                        }
                    ],
                }
            encoded = json.dumps(resp_obj).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaReasoningHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}/v1"
    monkeypatch.setenv("LM_STUDIO_BASE_URL", base_url)
    monkeypatch.setenv("TASK_OUTCOME_DB_PATH", str(tmp_path / "ollama_tool.db"))

    try:
        plan_res = asyncio.run(
            memory_mcp_server.mcp_server.call_tool(
                "prepare_retry_plan",
                {"task_text": "Fix token expiry boundary", "latest_error": "Token rejected"},
            )
        )
        assert plan_res.is_error is False
        plan_payload = _parse_call_tool_json(plan_res)
        assert plan_payload["status"] == "success"
        assert plan_payload["used_reasoning_fallback"] is True
        assert plan_payload["retry_plan"] == "Compare age <= max_age before rejecting token"

        seen_guidances: List[Optional[str]] = []

        def _step(task: str, attempt: int, guidance: Optional[str]) -> StepExecutionResult:
            seen_guidances.append(guidance)
            if attempt == 1:
                return StepExecutionResult(
                    success=False,
                    outcome_text="Boundary failure",
                    error_text="age == max_age rejected",
                )
            return StepExecutionResult(success=True, outcome_text="Boundary fixed")

        loop_res = asyncio.run(
            run_agent_loop(
                "Fix token expiry boundary",
                _step,
                max_attempts=2,
                server_params=default_server_parameters(
                    env={
                        "LM_STUDIO_BASE_URL": base_url,
                        "LM_STUDIO_TIMEOUT_SEC": "10.0",
                        "TASK_OUTCOME_DB_PATH": str(tmp_path / "ollama_stdio.db"),
                    }
                ),
            )
        )
        assert loop_res.success is True
        assert loop_res.total_attempts == 2
        assert seen_guidances == [None, "Compare age <= max_age before rejecting token"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
