"""Standalone TaskOutcomeMemory MCP Server backed by SQLite and LM Studio.

Provides semantic task-outcome recording, filtered vector recall, and LLM-synthesized
retry planning over stdio MCP transport without modifying HarnessForge's core 21-tool server.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
import struct
import sys
import threading
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Generator, List, Mapping, Optional, Sequence, Tuple, Union

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.config import DATA_DIR
from app.utils.unicode import (
    json_dumps_sanitized,
    json_loads_sanitized,
    sanitize_surrogates,
    sanitize_unicode_data,
)

LOGGER_NAME = "task_outcome_memory"
_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?</think>", flags=re.IGNORECASE)
_FENCE_OPEN_RE = re.compile(r"^(`{3,})([^\r\n]*)$")
_FENCE_INNER_OPEN_RE = re.compile(r"^(`{3,})(\S[^\r\n]*)$")
_FENCE_CLOSE_RE = re.compile(r"^(`{3,})\s*$")

logger = logging.getLogger(LOGGER_NAME)


class TaskOutcomeToolError(ToolError, RuntimeError):
    """Anticipated runtime failure surfaced verbatim to MCP clients."""


class TaskOutcomeValidationError(ToolError, ValueError):
    """Anticipated validation failure surfaced verbatim to MCP clients."""


def configure_logging(
    level: Optional[Union[str, int]] = None,
    log_file: Optional[Union[str, Path]] = None,
) -> logging.Logger:
    """Configure strict stderr-only logging (plus optional log file) for TaskOutcomeMemory."""
    target_logger = logging.getLogger(LOGGER_NAME)
    target_logger.propagate = False

    if level is None:
        raw_level: Union[str, int] = os.environ.get("TASK_OUTCOME_LOG_LEVEL", "INFO")
    else:
        raw_level = level

    if isinstance(raw_level, int) and not isinstance(raw_level, bool):
        resolved_level = raw_level
    else:
        level_name = str(raw_level).strip().upper() or "INFO"
        resolved_level = logging.getLevelNamesMapping().get(level_name, logging.INFO)

    target_logger.setLevel(resolved_level)

    for existing in list(target_logger.handlers):
        target_logger.removeHandler(existing)
        if isinstance(existing, logging.FileHandler):
            existing.close()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(resolved_level)
    stderr_handler.setFormatter(formatter)
    target_logger.addHandler(stderr_handler)

    resolved_log_file = (
        os.environ.get("TASK_OUTCOME_LOG_FILE", "")
        if log_file is None
        else str(log_file)
    ).strip()
    if resolved_log_file:
        log_path = Path(resolved_log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(resolved_level)
        file_handler.setFormatter(formatter)
        target_logger.addHandler(file_handler)

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return target_logger


@dataclass(frozen=True)
class TaskOutcomeConfig:
    """Immutable runtime configuration for TaskOutcomeMemory."""

    base_url: str = "http://localhost:1234/v1"
    embed_model: str = "text-embedding-qwen3-embedding-0.6b"
    chat_model: str = "deepseek/deepseek-r1-0528-qwen3-8b"
    max_tokens: int = 768
    timeout_sec: float = 180.0
    api_key: str = ""
    db_path: str = str(DATA_DIR / "task_outcomes.db")
    log_file: str = ""
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        cleaned_url = str(self.base_url).strip().rstrip("/")
        if not cleaned_url:
            raise ValueError("LM_STUDIO_BASE_URL must not be empty.")
        object.__setattr__(self, "base_url", cleaned_url)

        cleaned_embed = str(self.embed_model).strip()
        if not cleaned_embed:
            raise ValueError("LM_STUDIO_EMBED_MODEL must not be empty.")
        object.__setattr__(self, "embed_model", cleaned_embed)

        cleaned_chat = str(self.chat_model).strip()
        if not cleaned_chat:
            raise ValueError("LM_STUDIO_MODEL must not be empty.")
        object.__setattr__(self, "chat_model", cleaned_chat)

        if isinstance(self.max_tokens, bool):
            raise ValueError("LM_STUDIO_MAX_TOKENS must be an integer >= 1.")
        parsed_max_tokens = int(self.max_tokens)
        if parsed_max_tokens < 1:
            raise ValueError(f"LM_STUDIO_MAX_TOKENS must be >= 1, got {parsed_max_tokens}.")
        object.__setattr__(self, "max_tokens", parsed_max_tokens)

        if isinstance(self.timeout_sec, bool):
            raise ValueError("LM_STUDIO_TIMEOUT_SEC must be a finite float > 0.0.")
        parsed_timeout = float(self.timeout_sec)
        if not math.isfinite(parsed_timeout) or parsed_timeout <= 0.0:
            raise ValueError(f"LM_STUDIO_TIMEOUT_SEC must be > 0.0, got {parsed_timeout}.")
        object.__setattr__(self, "timeout_sec", parsed_timeout)

        object.__setattr__(self, "api_key", str(self.api_key or "").strip())

        cleaned_db = str(self.db_path).strip()
        if not cleaned_db:
            raise ValueError("TASK_OUTCOME_DB_PATH must not be empty.")
        object.__setattr__(self, "db_path", cleaned_db)

        object.__setattr__(self, "log_file", str(self.log_file or "").strip())
        object.__setattr__(
            self,
            "log_level",
            (str(self.log_level or "INFO").strip().upper() or "INFO"),
        )

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "TaskOutcomeConfig":
        """Build a validated TaskOutcomeConfig from environment variables."""
        source = env if env is not None else os.environ

        raw_max_tokens = (source.get("LM_STUDIO_MAX_TOKENS") or "768").strip()
        try:
            max_tokens = int(raw_max_tokens)
        except ValueError as exc:
            raise ValueError(
                f"Invalid LM_STUDIO_MAX_TOKENS={raw_max_tokens!r}: expected integer >= 1."
            ) from exc

        raw_timeout = (source.get("LM_STUDIO_TIMEOUT_SEC") or "180.0").strip()
        try:
            timeout_sec = float(raw_timeout)
        except ValueError as exc:
            raise ValueError(
                f"Invalid LM_STUDIO_TIMEOUT_SEC={raw_timeout!r}: expected float > 0.0."
            ) from exc

        return cls(
            base_url=(source.get("LM_STUDIO_BASE_URL") or "http://localhost:1234/v1").strip().rstrip("/"),
            embed_model=(source.get("LM_STUDIO_EMBED_MODEL") or "text-embedding-qwen3-embedding-0.6b").strip(),
            chat_model=(source.get("LM_STUDIO_MODEL") or "deepseek/deepseek-r1-0528-qwen3-8b").strip(),
            max_tokens=max_tokens,
            timeout_sec=timeout_sec,
            api_key=(source.get("LM_STUDIO_API_KEY") or "").strip(),
            db_path=(source.get("TASK_OUTCOME_DB_PATH") or str(DATA_DIR / "task_outcomes.db")).strip(),
            log_file=(source.get("TASK_OUTCOME_LOG_FILE") or "").strip(),
            log_level=(source.get("TASK_OUTCOME_LOG_LEVEL") or "INFO").strip().upper(),
        )


def normalize_vector(values: Sequence[float]) -> List[float]:
    """Validate and L2-normalize a non-empty finite float vector."""
    if not values:
        raise ValueError("Embedding vector must not be empty.")
    floats: List[float] = []
    for raw in values:
        if isinstance(raw, bool):
            raise ValueError("Embedding vector must contain numeric values, not bool.")
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError(f"Embedding vector contains non-finite value: {raw!r}.")
        floats.append(val)

    norm = math.sqrt(sum(v * v for v in floats))
    if not math.isfinite(norm) or norm <= 0.0:
        raise ValueError("Embedding vector has zero norm and cannot be normalized.")
    return [v / norm for v in floats]


def pack_embedding(values: Sequence[float]) -> bytes:
    """L2-normalize an embedding vector and pack it as little-endian float32 bytes."""
    normed = normalize_vector(values)
    return struct.pack(f"<{len(normed)}f", *normed)


def unpack_embedding(
    blob: bytes,
    *,
    expected_dim: int,
    row_id: Optional[int] = None,
) -> Tuple[float, ...]:
    """Unpack a float32 embedding BLOB and fail fast on dimension mismatch."""
    if not blob or len(blob) % 4 != 0:
        raise ValueError(
            f"Invalid embedding blob for outcome id={row_id}: length {len(blob) if blob else 0} is not a positive multiple of 4."
        )
    stored_dim = len(blob) // 4
    if stored_dim != expected_dim:
        raise RuntimeError(
            f"Embedding dimension mismatch for outcome id={row_id}: "
            f"stored {stored_dim}-d vector does not match {expected_dim}-d query vector."
        )
    return struct.unpack(f"<{stored_dim}f", blob)


def cosine_similarity_unit(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute clamped dot-product cosine similarity between two unit-length vectors."""
    if len(a) != len(b):
        raise RuntimeError(
            f"Embedding dimension mismatch during similarity computation: {len(a)} != {len(b)}."
        )
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    return max(-1.0, min(1.0, dot))


def _values_match(actual: Any, expected: Any) -> bool:
    """Recursively match metadata values while distinguishing bool from int."""
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return metadata_matches(actual, expected)
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return False
        return all(_values_match(a, e) for a, e in zip(actual, expected))
    return actual == expected


def metadata_matches(row_metadata: Dict[str, Any], filter_dict: Dict[str, Any]) -> bool:
    """Return True iff every key/value (recursively for nested dicts) in filter_dict matches row_metadata."""
    for key, expected in filter_dict.items():
        if key not in row_metadata:
            return False
        if not _values_match(row_metadata[key], expected):
            return False
    return True


def _parse_optional_dict(
    value: Optional[Union[Dict[str, Any], str]],
    field_name: str,
) -> Optional[Dict[str, Any]]:
    """Parse an optional dict or JSON-object string into a sanitized dictionary."""
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            parsed = json_loads_sanitized(stripped)
        except Exception as exc:
            raise ValueError(f"{field_name} must be a valid JSON object string: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"{field_name} must decode to a JSON object.")
        return parsed
    if isinstance(value, dict):
        return sanitize_unicode_data(dict(value))
    raise ValueError(f"{field_name} must be a dict or JSON object string.")


def strip_think_and_outer_fences(text: str) -> str:
    """Strip <think>...</think> blocks and unwrap a single enclosing outer markdown fence."""
    cleaned = _THINK_BLOCK_RE.sub("", text).strip()
    if not cleaned:
        return ""

    lines = cleaned.splitlines()
    if len(lines) < 2:
        return cleaned

    open_match = _FENCE_OPEN_RE.match(lines[0].strip())
    close_match = _FENCE_CLOSE_RE.match(lines[-1].strip())
    if not open_match or not close_match:
        return cleaned

    outer_fence_len = len(open_match.group(1))
    if len(close_match.group(1)) < outer_fence_len:
        return cleaned

    # Track fence depth across interior lines so two separate fenced blocks are never unwrapped.
    depth = 1
    for line in lines[1:-1]:
        stripped = line.strip()
        inner_open = _FENCE_INNER_OPEN_RE.match(stripped)
        if inner_open:
            depth += 1
            continue
        inner_close = _FENCE_CLOSE_RE.match(stripped)
        if inner_close:
            if depth > 1:
                depth -= 1
            elif len(inner_close.group(1)) >= outer_fence_len:
                return cleaned

    if depth != 1:
        return cleaned
    return "\n".join(lines[1:-1]).strip()


def extract_and_clean_llm_message(message: Dict[str, Any]) -> Tuple[str, bool]:
    """Extract cleaned LLM text, falling back to reasoning fields only when content is empty."""
    raw_content = message.get("content")
    if isinstance(raw_content, str) and raw_content.strip():
        return (strip_think_and_outer_fences(sanitize_surrogates(raw_content)), False)

    for key in ("reasoning_content", "reasoning"):
        raw_reasoning = message.get(key)
        if isinstance(raw_reasoning, str) and raw_reasoning.strip():
            return (strip_think_and_outer_fences(sanitize_surrogates(raw_reasoning)), True)

    return ("", False)


class TaskOutcomeStore:
    """Thread-safe SQLite store for semantic task outcomes and normalized embeddings."""

    def __init__(self, db_path: Union[str, Path]) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self.ensure_schema()

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def ensure_schema(self) -> None:
        """Create table, auto-migrate missing columns on legacy DBs, and create indexes."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_outcomes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_text TEXT NOT NULL,
                    outcome_text TEXT NOT NULL,
                    status TEXT NOT NULL,
                    harness TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    embedding BLOB NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cols = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(task_outcomes)").fetchall()
            }
            if "harness" not in cols:
                conn.execute(
                    "ALTER TABLE task_outcomes ADD COLUMN harness TEXT NOT NULL DEFAULT ''"
                )
            if "metadata_json" not in cols:
                conn.execute(
                    "ALTER TABLE task_outcomes ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_outcomes_status ON task_outcomes(status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_outcomes_harness ON task_outcomes(harness)"
            )

    def insert_outcome(
        self,
        task_text: str,
        outcome_text: str,
        status: str,
        embedding: Sequence[float],
        harness: str = "",
        metadata: Optional[Dict[str, Any]] = None,
        created_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist a task outcome and normalized float32 embedding into SQLite."""
        clean_task = sanitize_surrogates(task_text)
        if not clean_task.strip():
            raise ValueError("task_text must not be empty.")
        clean_outcome = sanitize_surrogates(outcome_text)
        clean_status = sanitize_surrogates(status.strip())
        if not clean_status:
            raise ValueError("status must not be empty.")
        clean_harness = sanitize_surrogates((harness or "").strip())
        meta_dict = sanitize_unicode_data(dict(metadata)) if metadata is not None else {}
        meta_json = json_dumps_sanitized(meta_dict)
        blob = pack_embedding(embedding)
        ts = created_at or datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO task_outcomes (
                    task_text, outcome_text, status, harness, metadata_json, embedding, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (clean_task, clean_outcome, clean_status, clean_harness, meta_json, blob, ts),
            )
            row_id = int(cursor.lastrowid)

        return {
            "id": row_id,
            "task_text": clean_task,
            "outcome_text": clean_outcome,
            "status": clean_status,
            "harness": clean_harness,
            "metadata": meta_dict,
            "embedding_dim": len(embedding),
            "created_at": ts,
        }

    def query_outcomes(
        self,
        query_embedding: Sequence[float],
        limit: int = 5,
        status: Optional[str] = None,
        harness: Optional[str] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
        min_similarity: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve and rank task outcomes by cosine similarity with SQL + metadata filtering."""
        if isinstance(limit, bool) or int(limit) < 1:
            raise ValueError(f"limit must be >= 1, got {limit!r}.")
        resolved_limit = int(limit)

        query_vec = normalize_vector(query_embedding)
        expected_dim = len(query_vec)

        clauses: List[str] = []
        params: List[Any] = []
        if status is not None and status.strip():
            clauses.append("status = ?")
            params.append(sanitize_surrogates(status.strip()))
        if harness is not None and harness.strip():
            clauses.append("harness = ?")
            params.append(sanitize_surrogates(harness.strip()))

        sql = (
            "SELECT id, task_text, outcome_text, status, harness, metadata_json, embedding, created_at "
            "FROM task_outcomes"
        )
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        matches: List[Dict[str, Any]] = []
        for row in rows:
            raw_meta = row["metadata_json"] or "{}"
            parsed_meta = json_loads_sanitized(raw_meta)
            row_metadata = parsed_meta if isinstance(parsed_meta, dict) else {}

            if metadata_filter and not metadata_matches(row_metadata, metadata_filter):
                continue

            row_id = int(row["id"])
            row_vec = unpack_embedding(
                row["embedding"],
                expected_dim=expected_dim,
                row_id=row_id,
            )
            similarity = cosine_similarity_unit(query_vec, row_vec)
            if min_similarity is not None and similarity < min_similarity:
                continue

            matches.append(
                {
                    "id": row_id,
                    "task_text": row["task_text"],
                    "outcome_text": row["outcome_text"],
                    "status": row["status"],
                    "harness": row["harness"],
                    "metadata": row_metadata,
                    "similarity": similarity,
                    "created_at": row["created_at"],
                }
            )

        matches.sort(key=lambda item: (-item["similarity"], -item["id"]))
        return matches[:resolved_limit]


def _format_http_error_detail(response: httpx.Response, max_chars: int = 500) -> str:
    """Extract a sanitized, whitespace-collapsed, length-bounded HTTP error snippet."""
    raw_text = ""
    try:
        raw_text = response.text or ""
    except Exception:
        raw_text = ""
    collapsed = " ".join(sanitize_surrogates(raw_text).split())
    if not collapsed:
        collapsed = " ".join(sanitize_surrogates(response.reason_phrase or "").split())
    if not collapsed:
        return "no response body"
    if len(collapsed) > max_chars:
        return collapsed[: max_chars - 3].rstrip() + "..."
    return collapsed


class LMStudioClient:
    """Async OpenAI-compatible HTTP client for LM Studio embeddings and retry planning."""

    def __init__(
        self,
        config: TaskOutcomeConfig,
        client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.config = config
        self._client = client

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    async def _post_json(self, endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.config.base_url}{endpoint}"
        headers = self._headers()
        client_cm = (
            nullcontext(self._client)
            if self._client is not None
            else httpx.AsyncClient(timeout=self.config.timeout_sec)
        )
        try:
            async with client_cm as http_client:
                response = await http_client.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self.config.timeout_sec,
                )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = _format_http_error_detail(exc.response)
            raise RuntimeError(
                f"LLM API HTTP {exc.response.status_code} error from {url}: {detail}"
            ) from exc
        except httpx.TimeoutException as exc:
            raise RuntimeError(
                f"Timed out after {self.config.timeout_sec}s calling {url} ({type(exc).__name__}): {exc}"
            ) from exc
        except httpx.RequestError as exc:
            raise RuntimeError(
                f"Connection error calling {url} ({type(exc).__name__}): {exc}"
            ) from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"Invalid JSON response from LLM API {endpoint} ({url}): {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"Expected JSON object from LM Studio {endpoint}, got {type(data).__name__}.")
        return data

    async def embed(self, text: str) -> List[float]:
        """Request an embedding vector from LM Studio and return an L2-normalized list."""
        clean_text = sanitize_surrogates(text)
        if not clean_text.strip():
            raise ValueError("Text to embed must not be empty.")
        data = await self._post_json(
            "/embeddings",
            {
                "model": self.config.embed_model,
                "input": clean_text,
            },
        )
        items = data.get("data")
        if not isinstance(items, list) or not items:
            raise RuntimeError("LM Studio /embeddings response missing non-empty 'data' list.")
        first = items[0]
        if not isinstance(first, dict) or not isinstance(first.get("embedding"), list):
            raise RuntimeError("LM Studio /embeddings response missing 'data[0].embedding' list.")
        return normalize_vector(first["embedding"])

    async def generate_retry_plan(self, messages: List[Dict[str, str]]) -> Tuple[str, bool]:
        """Synthesize a cleaned retry plan from LM Studio /chat/completions."""
        payload = {
            "model": self.config.chat_model,
            "messages": sanitize_unicode_data(messages),
            "max_tokens": self.config.max_tokens,
            "temperature": 0.2,
        }
        data = await self._post_json("/chat/completions", payload)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("LM Studio /chat/completions response missing non-empty 'choices' list.")
        first = choices[0]
        if not isinstance(first, dict) or not isinstance(first.get("message"), dict):
            raise RuntimeError("LM Studio /chat/completions response missing 'choices[0].message'.")
        return extract_and_clean_llm_message(first["message"])


def _build_retry_messages(
    task_text: str,
    latest_error: str,
    prior_outcomes: List[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Construct concise system and user messages for retry-plan synthesis."""
    system_prompt = (
        "You are an engineering retry strategist. Given a task description, the latest failure, "
        "and semantically similar past outcomes, produce concise, actionable instructions for the "
        "next attempt: identify the likely root cause, concrete steps to take differently, and "
        "specific pitfalls to avoid."
    )
    sections: List[str] = [f"## Task\n{sanitize_surrogates(task_text).strip()}"]
    if latest_error.strip():
        sections.append(f"## Latest Error\n{sanitize_surrogates(latest_error).strip()}")
    if prior_outcomes:
        lines: List[str] = ["## Similar Prior Outcomes"]
        for idx, item in enumerate(prior_outcomes, start=1):
            meta_summary = json_dumps_sanitized(item.get("metadata") or {})
            lines.append(
                f"{idx}. [id={item['id']} | status={item['status']} | harness={item['harness'] or 'any'} "
                f"| similarity={item['similarity']:.4f} | metadata={meta_summary}]\n"
                f"   Task: {item['task_text']}\n"
                f"   Outcome: {item['outcome_text']}"
            )
        sections.append("\n".join(lines))
    else:
        sections.append("## Similar Prior Outcomes\nNo matching prior outcomes were found.")

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(sections)},
    ]


class TaskOutcomeService:
    """High-level orchestration layer backing the TaskOutcomeMemory MCP tools."""

    def __init__(
        self,
        config: Optional[TaskOutcomeConfig] = None,
        store: Optional[TaskOutcomeStore] = None,
        llm_client: Optional[LMStudioClient] = None,
    ) -> None:
        self.config = config or TaskOutcomeConfig.from_env()
        self.store = store or TaskOutcomeStore(self.config.db_path)
        self.llm_client = llm_client or LMStudioClient(self.config)

    async def record_outcome(
        self,
        task_text: str,
        outcome_text: str,
        status: str,
        harness: str = "",
        metadata: Optional[Union[Dict[str, Any], str]] = None,
    ) -> Dict[str, Any]:
        """Embed and store a task execution outcome."""
        meta_dict = _parse_optional_dict(metadata, "metadata") or {}
        embed_input = (
            f"{task_text.strip()}\n\n{outcome_text.strip()}"
            if outcome_text.strip()
            else task_text.strip()
        )
        embedding = await self.llm_client.embed(embed_input)
        record = self.store.insert_outcome(
            task_text=task_text,
            outcome_text=outcome_text,
            status=status,
            embedding=embedding,
            harness=harness,
            metadata=meta_dict,
        )
        logger.info(
            "Recorded outcome id=%s status=%s harness=%s dim=%s",
            record["id"],
            record["status"],
            record["harness"] or "-",
            record["embedding_dim"],
        )
        return {
            "status": "success",
            "id": record["id"],
            "outcome_status": record["status"],
            "harness": record["harness"],
            "metadata": record["metadata"],
            "embedding_dim": record["embedding_dim"],
            "created_at": record["created_at"],
        }

    async def recall_outcomes(
        self,
        query: str,
        limit: int = 5,
        status: Optional[str] = None,
        harness: Optional[str] = None,
        metadata_filter: Optional[Union[Dict[str, Any], str]] = None,
        min_similarity: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Embed a query and return semantically similar stored outcomes."""
        filter_dict = _parse_optional_dict(metadata_filter, "metadata_filter")
        query_embedding = await self.llm_client.embed(query)
        matches = self.store.query_outcomes(
            query_embedding=query_embedding,
            limit=limit,
            status=status,
            harness=harness,
            metadata_filter=filter_dict,
            min_similarity=min_similarity,
        )
        logger.info("Recalled %d outcome(s) for query", len(matches))
        return {
            "status": "success",
            "count": len(matches),
            "outcomes": matches,
        }

    async def prepare_retry_plan(
        self,
        task_text: str,
        latest_error: str = "",
        limit: int = 5,
        status: Optional[str] = "failed",
        harness: Optional[str] = None,
        metadata_filter: Optional[Union[Dict[str, Any], str]] = None,
    ) -> Dict[str, Any]:
        """Recall relevant prior outcomes and synthesize a clean retry plan via LM Studio."""
        filter_dict = _parse_optional_dict(metadata_filter, "metadata_filter")
        query_text = (
            f"{task_text.strip()}\n\nLatest error:\n{latest_error.strip()}"
            if latest_error.strip()
            else task_text.strip()
        )
        query_embedding = await self.llm_client.embed(query_text)
        prior_outcomes = self.store.query_outcomes(
            query_embedding=query_embedding,
            limit=limit,
            status=status,
            harness=harness,
            metadata_filter=filter_dict,
        )
        messages = _build_retry_messages(task_text, latest_error, prior_outcomes)
        retry_plan, used_reasoning_fallback = await self.llm_client.generate_retry_plan(messages)
        logger.info(
            "Prepared retry plan (matched_outcomes=%d, reasoning_fallback=%s)",
            len(prior_outcomes),
            used_reasoning_fallback,
        )
        return {
            "status": "success",
            "retry_plan": retry_plan,
            "used_reasoning_fallback": used_reasoning_fallback,
            "matched_outcomes_count": len(prior_outcomes),
            "matched_outcomes": prior_outcomes,
        }


_service_cache_lock = threading.RLock()
_cached_config: Optional[TaskOutcomeConfig] = None
_cached_service: Optional[TaskOutcomeService] = None


def get_service() -> TaskOutcomeService:
    """Return a lazily initialized TaskOutcomeService keyed to the current environment config."""
    global _cached_config, _cached_service
    cfg = TaskOutcomeConfig.from_env()
    with _service_cache_lock:
        if _cached_service is None or _cached_config != cfg:
            _cached_config = cfg
            _cached_service = TaskOutcomeService(cfg)
        return _cached_service


mcp_server = MCPServer(
    "TaskOutcomeMemory",
    instructions=(
        "Semantic TaskOutcomeMemory MCP Server: record task execution outcomes with vector embeddings, "
        "recall filtered prior outcomes by semantic similarity, and prepare LLM-synthesized retry plans."
    ),
)


async def _run_tool_json(
    tool_name: str,
    action: Callable[[], Awaitable[Dict[str, Any]]],
) -> str:
    """Execute an async MCP tool action and translate errors into anticipated ToolError subclasses."""
    try:
        result = await action()
        return json_dumps_sanitized(result)
    except ToolError:
        raise
    except ValueError as exc:
        logger.warning("Tool %s validation failed: %s", tool_name, exc)
        raise TaskOutcomeValidationError(str(exc)) from exc
    except Exception as exc:
        logger.error("Tool %s failed: %s", tool_name, exc)
        raise TaskOutcomeToolError(str(exc)) from exc


@mcp_server.tool()
async def record_outcome(
    task_text: str,
    outcome_text: str,
    status: str,
    harness: str = "",
    metadata: Optional[Union[Dict[str, Any], str]] = None,
) -> str:
    """Record a task execution outcome with its semantic embedding and metadata."""
    return await _run_tool_json(
        "record_outcome",
        lambda: get_service().record_outcome(
            task_text=task_text,
            outcome_text=outcome_text,
            status=status,
            harness=harness,
            metadata=metadata,
        ),
    )


@mcp_server.tool()
async def recall_outcomes(
    query: str,
    limit: int = 5,
    status: Optional[str] = None,
    harness: Optional[str] = None,
    metadata_filter: Optional[Union[Dict[str, Any], str]] = None,
    min_similarity: Optional[float] = None,
) -> str:
    """Recall stored task outcomes semantically similar to query with optional filters."""
    return await _run_tool_json(
        "recall_outcomes",
        lambda: get_service().recall_outcomes(
            query=query,
            limit=limit,
            status=status,
            harness=harness,
            metadata_filter=metadata_filter,
            min_similarity=min_similarity,
        ),
    )


@mcp_server.tool()
async def prepare_retry_plan(
    task_text: str,
    latest_error: str = "",
    limit: int = 5,
    status: Optional[str] = "failed",
    harness: Optional[str] = None,
    metadata_filter: Optional[Union[Dict[str, Any], str]] = None,
) -> str:
    """Recall prior failed outcomes and synthesize actionable retry guidance via LM Studio."""
    return await _run_tool_json(
        "prepare_retry_plan",
        lambda: get_service().prepare_retry_plan(
            task_text=task_text,
            latest_error=latest_error,
            limit=limit,
            status=status,
            harness=harness,
            metadata_filter=metadata_filter,
        ),
    )


def main() -> None:
    """Entrypoint for the TaskOutcomeMemory stdio MCP server."""
    global _cached_config, _cached_service
    cfg = TaskOutcomeConfig.from_env()
    configure_logging(level=cfg.log_level, log_file=cfg.log_file)
    store = TaskOutcomeStore(cfg.db_path)
    with _service_cache_lock:
        _cached_config = cfg
        _cached_service = TaskOutcomeService(cfg, store=store)
    logger.info("Starting TaskOutcomeMemory MCP server (db=%s)", cfg.db_path)
    mcp_server.run(transport="stdio")


if __name__ == "__main__":
    main()
