"""Transcript writer (transcripts/<ID>.txt), blind export, and telemetry logger."""

from __future__ import annotations

import csv
import json
import shutil
import statistics
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from cbt_chat.llm_client import ReplyResult
from cbt_chat.protocol import ConversationConfig

_WRITE_LOCK = threading.Lock()

CSV_COLUMNS = [
    "conversation_id",
    "external_participant_code",
    "external_transcript_code",
    "stage_code",
    "turn_index",
    "prompt_version",
    "trial_id",
    "session_number",
    "plan_code",
    "language_code",
    "character_code",
    "gender_code",
    "persona_name",
    "model_code",
    "model_id",
    "temperature",
    "max_output_tokens",
    "input_code",
    "scenario_code",
    "time_sent",
    "time_received",
    "latency_s",
    "latency_ms",
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "thinking_tokens",
    "total_tokens",
    "finish_reason",
    "user_chars",
    "agent_chars",
    "agent_words",
]


def _safe_transcript_path(base_dir: Path, stem_name: str) -> Path:
    """Resolve <base_dir>/<stem_name>.txt and ensure path stays inside base_dir."""
    base_dir.mkdir(parents=True, exist_ok=True)
    target = (base_dir / f"{stem_name}.txt").resolve()
    if base_dir.resolve() not in target.parents:
        raise ValueError(f"Unsafe transcript path resolved outside {base_dir}: {target}")
    return target


def prepare_transcript_file(
    config: ConversationConfig,
    transcripts_dir: Path,
    backup_dir: Path,
    external_participant_code: str = "",
    external_transcript_code: str = "",
) -> tuple[Path, Path | None]:
    """Initialize transcripts/<ID>.txt for a new session, backing up any prior non-empty file."""
    with _WRITE_LOCK:
        target = _safe_transcript_path(transcripts_dir, config.conversation_id)
        backup_path: Path | None = None
        if target.exists() and target.stat().st_size > 0:
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = backup_dir / f"{config.conversation_id}_{stamp}.txt"
            shutil.move(str(target), str(backup_path))

        started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        content = format_transcript(
            config=config,
            turns=[],
            turn_metrics=[],
            started_at=started_at,
            updated_at=started_at,
            external_participant_code=external_participant_code,
            external_transcript_code=external_transcript_code,
        )
        target.write_text(content, encoding="utf-8")
        return target, backup_path


def _format_turns(turns: list[dict[str, str]]) -> str:
    turn_blocks: list[str] = []
    for turn in turns:
        role = turn.get("role", "user")
        speaker = "AGENT" if role == "assistant" else "USER"
        text = str(turn.get("content", "")).strip()
        turn_blocks.append(f"{speaker}: {text}")
    return "\n\n".join(turn_blocks)


def format_transcript(
    config: ConversationConfig,
    turns: list[dict[str, str]],
    turn_metrics: list[dict[str, Any]],
    started_at: str,
    updated_at: str | None = None,
    external_participant_code: str = "",
    external_transcript_code: str = "",
) -> str:
    """Render the protocol transcript format: header + USER: / AGENT: turns."""
    updated = updated_at or datetime.now().astimezone().isoformat(timespec="seconds")
    total_in = sum(int(m.get("input_tokens", 0)) for m in turn_metrics)
    total_out = sum(int(m.get("output_tokens", 0)) for m in turn_metrics)
    latencies = [float(m["latency_s"]) for m in turn_metrics if "latency_s" in m]
    median_lat = f"{statistics.median(latencies):.4f}" if latencies else "N/A"
    agent_turns = sum(1 for t in turns if t.get("role") == "assistant")
    temp_display = (
        f"{config.model.temperature}"
        if config.model.temperature is not None
        else "N/A (API default)"
    )

    header_lines = [
        "=" * 80,
        f"CONVERSATION_ID: {config.conversation_id}",
    ]
    if external_participant_code:
        header_lines.append(f"EXTERNAL_PARTICIPANT_CODE: {external_participant_code}")
    if external_transcript_code:
        header_lines.append(f"EXTERNAL_TRANSCRIPT_CODE: {external_transcript_code}")

    header_lines.extend(
        [
            f"PROMPT_VERSION: {config.prompt_version}",
            f"STAGE: {config.stage_code} ({config.stage_label})",
            f"PARTICIPANT: {config.trial_id}",
            f"SESSION_NUMBER: {config.session_number}",
        ]
    )
    if config.plan_code:
        header_lines.append(f"PLAN: {config.plan_code} ({config.plan_label})")
    header_lines.extend(
        [
            f"LANGUAGE: {config.language_code} ({config.language_name})",
            f"CHARACTER: {config.character_code} ({config.character_label})",
            f"GENDER: {config.gender_code} ({config.gender_label})",
            f"PERSONA_NAME: {config.persona_name}",
            *([f"EXAMPLES: {', '.join(str(n) for n in config.example_numbers)}"]
              if getattr(config, "example_numbers", ()) else []),
            f"MODEL_CODE: {config.model.code}",
            f"MODEL_ID: {config.model.model_id}",
            f"TEMPERATURE: {temp_display}",
            f"MAX_OUTPUT_TOKENS: {config.model.max_output_tokens}",
        ]
    )
    if config.input_code:
        header_lines.append(f"INPUT_MODE: {config.input_code} ({config.input_label})")
    if config.scenario_code:
        header_lines.append(f"SCENARIO: {config.scenario_code} ({config.scenario_label})")
    header_lines.extend(
        [
            f"STARTED_AT: {started_at}",
            f"UPDATED_AT: {updated}",
            f"AGENT_REPLIES: {agent_turns}",
            f"TOTAL_INPUT_TOKENS: {total_in}",
            f"TOTAL_OUTPUT_TOKENS: {total_out}",
            f"MEDIAN_LATENCY_S: {median_lat}",
            "=" * 80,
        ]
    )

    turns_text = _format_turns(turns)
    if turns_text:
        return "\n".join(header_lines) + "\n\n" + turns_text + "\n"
    return "\n".join(header_lines) + "\n"


def format_blind_transcript(
    config: ConversationConfig,
    turns: list[dict[str, str]],
    external_participant_code: str,
    external_transcript_code: str,
) -> str:
    """Render an anonymized transcript for blind CTRS raters (no condition leaks).

    The header shows only the transcript code and the language. The participant code
    and the session number are left out on purpose: with them a rater could link the
    sessions of one person. (external_participant_code stays a parameter so callers
    do not change; it is not written.)
    """
    header_lines = [
        "=" * 80,
        f"TRANSCRIPT_CODE: {external_transcript_code}",
        f"LANGUAGE: {config.language_code}",
        "=" * 80,
    ]
    turns_text = _format_turns(turns)
    if turns_text:
        return "\n".join(header_lines) + "\n\n" + turns_text + "\n"
    return "\n".join(header_lines) + "\n"


def save_transcript(
    config: ConversationConfig,
    turns: list[dict[str, str]],
    turn_metrics: list[dict[str, Any]],
    transcripts_dir: Path,
    started_at: str,
    external_participant_code: str = "",
    external_transcript_code: str = "",
) -> Path:
    """Persist the formatted transcript to transcripts/<ID>.txt (and blind copy if coded)."""
    with _WRITE_LOCK:
        target = _safe_transcript_path(transcripts_dir, config.conversation_id)
        rendered = format_transcript(
            config=config,
            turns=turns,
            turn_metrics=turn_metrics,
            started_at=started_at,
            external_participant_code=external_participant_code,
            external_transcript_code=external_transcript_code,
        )
        temp_path = target.with_suffix(".txt.tmp")
        temp_path.write_text(rendered, encoding="utf-8")
        temp_path.replace(target)

        if external_transcript_code and external_participant_code:
            blind_dir = transcripts_dir / "blind"
            blind_target = _safe_transcript_path(blind_dir, external_transcript_code)
            blind_rendered = format_blind_transcript(
                config=config,
                turns=turns,
                external_participant_code=external_participant_code,
                external_transcript_code=external_transcript_code,
            )
            blind_tmp = blind_target.with_suffix(".txt.tmp")
            blind_tmp.write_text(blind_rendered, encoding="utf-8")
            blind_tmp.replace(blind_target)

        return target


def log_turn_telemetry(
    config: ConversationConfig,
    turn_index: int,
    user_message: str,
    reply: ReplyResult,
    logs_dir: Path,
    external_participant_code: str = "",
    external_transcript_code: str = "",
) -> dict[str, Any]:
    """Append per-reply timestamps, latency, and token metrics to JSONL and CSV logs."""
    record: dict[str, Any] = {
        "conversation_id": config.conversation_id,
        "external_participant_code": external_participant_code,
        "external_transcript_code": external_transcript_code,
        "stage_code": config.stage_code,
        "turn_index": turn_index,
        "prompt_version": config.prompt_version,
        "trial_id": config.trial_id,
        "session_number": config.session_number,
        "plan_code": config.plan_code or "",
        "language_code": config.language_code,
        "character_code": config.character_code,
        "gender_code": config.gender_code,
        "persona_name": config.persona_name,
        "model_code": config.model.code,
        "model_id": reply.model_id,
        "temperature": config.model.temperature,
        "max_output_tokens": config.model.max_output_tokens,
        "input_code": config.input_code or "",
        "scenario_code": config.scenario_code or "",
        "time_sent": reply.time_sent,
        "time_received": reply.time_received,
        "latency_s": reply.latency_s,
        "latency_ms": reply.latency_ms,
        "input_tokens": reply.input_tokens,
        "cache_read_tokens": reply.cache_read_tokens,
        "cache_write_tokens": reply.cache_write_tokens,
        "output_tokens": reply.output_tokens,
        "thinking_tokens": reply.thinking_tokens,
        "total_tokens": reply.total_tokens,
        "finish_reason": reply.finish_reason,
        "user_chars": len(user_message.strip()),
        "agent_chars": len(reply.text),
        "agent_words": len(reply.text.split()),
    }

    with _WRITE_LOCK:
        logs_dir.mkdir(parents=True, exist_ok=True)
        per_conv_jsonl = logs_dir / f"{config.conversation_id}_telemetry.jsonl"
        all_jsonl = logs_dir / "all_turns.jsonl"
        all_csv = logs_dir / "all_turns.csv"

        line = json.dumps(record, ensure_ascii=False) + "\n"
        with per_conv_jsonl.open("a", encoding="utf-8") as handle:
            handle.write(line)
        with all_jsonl.open("a", encoding="utf-8") as handle:
            handle.write(line)

        # A file written with older columns is set aside (never mixed): its rows would not line up.
        if all_csv.exists() and all_csv.stat().st_size > 0:
            with all_csv.open("r", encoding="utf-8", newline="") as handle:
                old_header = next(csv.reader(handle), [])
            if old_header != CSV_COLUMNS:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                all_csv.rename(all_csv.with_name(f"all_turns_old_columns_{stamp}.csv"))

        write_header = not all_csv.exists() or all_csv.stat().st_size == 0
        with all_csv.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            if write_header:
                writer.writeheader()
            writer.writerow(record)

    return record
