"""Protocol parsing, ID construction, and frozen prompt block assembly."""

from __future__ import annotations

import json
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Stage letter + 3 digits: M main study, P pilot, T Stage 1 test conversation,
# C Stage 0 calibration conversation (C has the same 6-segment shape as T).
STAGE_PARTICIPANT_PATTERN = re.compile(r"^([TPMC])(\d{3})$")
SIX_SEGMENT_STAGES = {"T", "C"}
NEUTRAL_PREFIX_PATTERN = re.compile(r"^(TRAINING|REF)(\d*)$")
# TRAINING / REF in another language (5 Dec 2026): TRAINING-04-RU-H; the training prompts' reply line
NEUTRAL_LANGUAGES = {"EN": "English", "TR": "Turkish", "RU": "Russian"}
NEUTRAL_REPLY_LINE = "Reply only in English, even if the user switches language."

STAGE1_TRIAL_PATTERN = re.compile(r"^T(\d{3})-", re.IGNORECASE)

# Prompt sets with a template: the whole prompt is one file with {SLOTS} in it.
TEMPLATE_FILENAME = "template.txt"
TEMPLATE_SLOT_PATTERN = re.compile(r"\{([A-Z_]+)\}")
# Prompt sets in the v2 format (prompts/v2 and later) are recognised by this file; see _assemble_v2.
V2_STYLE_CUES = "style_cues.json"
# What the summaries slot gets in session 1 (wording from the prompt document, section 2).
# No full stop here: the template already has one right after the slot.
FIRST_SESSION_SUMMARY = "None: this is the first session"

DEFAULT_NEUTRAL_PROMPTS: dict[str, str] = {
    "H": "prompt_H.txt",
    "M": "prompt_M.txt",
    "L": "prompt_L.txt",
}


class ProtocolError(ValueError):
    """Raised when a conversation ID or protocol asset is invalid."""


@dataclass(frozen=True)
class ModelSpec:
    """Fixed Stage 0-2 LLM parameters for a model code."""

    code: str
    display_name: str
    model_id: str
    max_output_tokens: int
    provider: str
    temperature: float | None = None
    top_p: float | None = None
    reasoning_effort: str | None = None
    thinking_mode: str | None = None


@dataclass(frozen=True)
class ConversationConfig:
    """Parsed conversation ID paired with assembled frozen prompt blocks."""

    conversation_id: str
    trial_id: str
    stage_code: str
    stage_label: str
    participant_number: str
    language_code: str
    language_name: str
    character_code: str
    character_label: str
    gender_code: str
    gender_label: str
    persona_name: str
    model: ModelSpec
    session_number: int
    plan_code: str | None
    plan_label: str | None
    input_code: str | None
    input_label: str | None
    scenario_code: str | None
    scenario_label: str | None
    prompt_version: str
    prompt_blocks: dict[str, str]
    system_prompt: str
    # v2 prompt sets: the numbers of the phrase-bank variants put into <examples> (logged per session)
    example_numbers: tuple[int, ...] = ()


def load_protocol_config(project_root: Path | None = None) -> dict[str, Any]:
    """Load protocol_config.json from the project root."""
    root = project_root or DEFAULT_PROJECT_ROOT
    config_path = root / "protocol_config.json"
    if not config_path.exists():
        raise ProtocolError(f"Protocol configuration file not found: {config_path}")
    with config_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_prompt_block(path: Path, block_name: str) -> str:
    """Read a frozen prompt block file and ensure it is non-empty."""
    if not path.exists():
        raise ProtocolError(f"Missing frozen prompt block '{block_name}': {path}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ProtocolError(f"Frozen prompt block '{block_name}' is empty: {path}")
    return text


def _parse_session_segment(segment: str, sessions_cfg: dict[str, int]) -> int:
    """Parse session segment such as S1, S2, or S3."""
    normalized = segment.strip().upper()
    if normalized in sessions_cfg:
        return int(sessions_cfg[normalized])
    if normalized in {"1", "2", "3"}:
        return int(normalized)
    raise ProtocolError(
        f"Invalid session segment '{segment}'. Expected one of: {', '.join(sessions_cfg)}."
    )


def _resolve_gender_code(raw_gender: str, cfg: dict[str, Any]) -> str:
    """Validate gender code (F, M, X) and map legacy alias A -> X when configured."""
    code = raw_gender.strip().upper()
    aliases = {k.upper(): v.upper() for k, v in cfg.get("gender_aliases", {}).items()}
    code = aliases.get(code, code)
    genders = cfg["genders"]
    if code not in genders:
        raise ProtocolError(
            f"Invalid gender code '{raw_gender}'. Expected one of: {', '.join(genders)}."
        )
    return code


def _build_model_spec(model_code: str, model_raw: dict[str, Any]) -> ModelSpec:
    """Validate and construct a ModelSpec from a protocol_config.json model entry."""
    provider = str(model_raw.get("provider", "")).strip().lower()
    if provider not in {"openai", "anthropic"}:
        raise ProtocolError(
            f"Unsupported provider '{provider}' for model '{model_code}'. Expected 'openai' or 'anthropic'."
        )

    raw_temp = model_raw.get("temperature")
    raw_top_p = model_raw.get("top_p")
    return ModelSpec(
        code=model_code,
        provider=provider,
        display_name=model_raw["display_name"],
        model_id=model_raw["model_id"],
        temperature=float(raw_temp) if raw_temp is not None else None,
        max_output_tokens=int(model_raw["max_output_tokens"]),
        top_p=float(raw_top_p) if raw_top_p is not None else None,
        reasoning_effort=(
            str(model_raw["reasoning_effort"]).strip().lower()
            if model_raw.get("reasoning_effort")
            else None
        ),
        thinking_mode=(
            str(model_raw["thinking_mode"]).strip().lower()
            if model_raw.get("thinking_mode")
            else None
        ),
    )


def get_model_spec(model_code: str, project_root: Path | None = None) -> ModelSpec:
    """Return the configured ModelSpec for a model code (e.g. 'CL', 'GP')."""
    cfg = load_protocol_config(project_root)
    normalized = model_code.strip().upper()
    models = cfg.get("models", {})
    if normalized not in models:
        raise ProtocolError(
            f"Invalid model code '{model_code}'. Expected one of: {', '.join(models)}."
        )
    return _build_model_spec(normalized, models[normalized])


def _get_prompt_version(prompts_dir: Path, cfg: dict[str, Any]) -> str:
    """Read prompt VERSION file or fall back to protocol_config.json prompt_version."""
    version_file = prompts_dir / "VERSION"
    return (
        version_file.read_text(encoding="utf-8").strip()
        if version_file.exists()
        else str(cfg.get("prompt_version", "unknown"))
    )


def _parse_neutral_conversation_id(
    parts: list[str],
    root: Path,
    cfg: dict[str, Any],
) -> ConversationConfig:
    """Parse a TRAINING or REF neutral-prompt conversation ID (e.g. REF-01-H, TRAINING-02-M).

    An optional language part (decision of 5 Dec 2026): TRAINING-04-RU-H. Without it the conversation
    is English, as before (language "NEUTRAL"). With TR or RU the prompt's one line «Reply only in
    English, even if the user switches language.» becomes that language; nothing else changes.
    """
    prefix_match = NEUTRAL_PREFIX_PATTERN.match(parts[0])
    if not prefix_match:
        raise ProtocolError(f"Invalid neutral conversation ID prefix '{parts[0]}'.")

    stage_code = prefix_match.group(1)
    inline_num = prefix_match.group(2)

    if len(parts) < 2:
        raise ProtocolError(
            f"Invalid {stage_code} Conversation ID '{'-'.join(parts)}'. "
            f"Expected format like {stage_code}-01-H, {stage_code}-02-M, or {stage_code}-03-L."
        )

    neutral_prompts = {
        str(k).strip().upper(): str(v).strip()
        for k, v in cfg.get("neutral_prompts", DEFAULT_NEUTRAL_PROMPTS).items()
    }

    last_part = parts[-1]
    if last_part in neutral_prompts:
        level_code = last_part
    else:
        raise ProtocolError(
            f"Invalid neutral prompt level '{last_part}' in '{'-'.join(parts)}'. "
            f"Expected one of: {', '.join(neutral_prompts)}."
        )

    models = cfg["models"]
    default_model = str(cfg.get("default_neutral_model", "CL")).strip().upper()
    middle_parts = parts[1:-1]

    model_code = default_model
    model_idx: int | None = None
    for idx, seg in enumerate(middle_parts):
        if seg in models:
            model_code = seg
            model_idx = idx
            break

    if model_code not in models:
        raise ProtocolError(
            f"Invalid model code '{model_code}'. Expected one of: {', '.join(models)}."
        )

    remaining_middle = [
        seg for idx, seg in enumerate(middle_parts) if idx != model_idx
    ]
    language_code = "NEUTRAL"
    for seg in list(remaining_middle):
        if seg in NEUTRAL_LANGUAGES:
            language_code = seg
            remaining_middle.remove(seg)
            break
    if inline_num:
        participant_number = inline_num
        trial_id = f"{stage_code}-{participant_number}"
    elif remaining_middle:
        participant_number = remaining_middle[0]
        trial_id = f"{stage_code}-{participant_number}"
    else:
        participant_number = "00"
        trial_id = stage_code

    # The training prompts (H / M / L) are their own document with their own version,
    # so they can have their own folder. Without "neutral_prompts_dir" they are
    # looked for next to the persona prompts, as before.
    prompts_dir = root / cfg.get("neutral_prompts_dir", cfg.get("prompts_dir", "Prompts"))
    prompt_filename = neutral_prompts[level_code]
    neutral_block = _read_prompt_block(
        prompts_dir / prompt_filename, f"neutral:{level_code}"
    )
    if language_code not in ("NEUTRAL", "EN"):
        if NEUTRAL_REPLY_LINE not in neutral_block:
            raise ProtocolError(
                f"The training prompt {prompt_filename} has no line «{NEUTRAL_REPLY_LINE}»: "
                f"it cannot be given in {language_code}."
            )
        neutral_block = neutral_block.replace(
            NEUTRAL_REPLY_LINE,
            NEUTRAL_REPLY_LINE.replace("English", NEUTRAL_LANGUAGES[language_code]),
        )

    stages_cfg = cfg.get("stages", {})
    default_stage_label = "Training" if stage_code == "TRAINING" else "Reference"
    stage_label = str(stages_cfg.get(stage_code, default_stage_label))

    return ConversationConfig(
        conversation_id="-".join(parts),
        trial_id=trial_id,
        stage_code=stage_code,
        stage_label=stage_label,
        participant_number=participant_number,
        language_code=language_code,
        language_name=NEUTRAL_LANGUAGES.get(language_code, "Neutral"),
        character_code="NEUTRAL",
        character_label="Neutral",
        gender_code="NEUTRAL",
        gender_label="Neutral",
        persona_name="Neutral",
        model=_build_model_spec(model_code, models[model_code]),
        session_number=int(cfg.get("default_session_number", 1)),
        plan_code=None,
        plan_label=None,
        input_code=None,
        input_label=None,
        scenario_code=level_code,
        scenario_label=f"Neutral ({level_code})",
        prompt_version=_get_prompt_version(prompts_dir, cfg),
        prompt_blocks={"neutral": neutral_block},
        system_prompt=neutral_block,
    )


def _fill_template(template: str, values: dict[str, str]) -> str:
    """Put a value into every {SLOT} of the prompt template.

    The slots found in the template and the values given must be the same set:
    a slot without a value, or a value without a slot, is an error, not a silent gap.
    """
    slots_in_template = set(TEMPLATE_SLOT_PATTERN.findall(template))
    missing = slots_in_template - set(values)
    unused = set(values) - slots_in_template
    if missing:
        raise ProtocolError(f"Prompt template has slots with no value: {', '.join(sorted(missing))}.")
    if unused:
        raise ProtocolError(f"Prompt template has no slot for: {', '.join(sorted(unused))}.")
    # One pass over the template: text that comes in through a value is never searched for slots.
    return TEMPLATE_SLOT_PATTERN.sub(lambda match: values[match.group(1)], template)


def parse_conversation_id(
    raw_id: str,
    project_root: Path | None = None,
    previous_session_summaries: str | None = None,
    prompt_set: str | None = None,
) -> ConversationConfig:
    """Split an internal conversation ID and assemble frozen prompt blocks.

    previous_session_summaries: the stored summaries of this participant's earlier
    sessions, oldest first. Used only by prompt sets with a template. Leave it out
    for session 1; it is required for sessions 2 and 3.

    Supported formats:
    - Main / Pilot (8 parts): <STAGE+3DIGITS>-<SESSION>-<PLAN>-<LANG>-<CHAR>-<GENDER>-<MODEL>-<INPUT>
      e.g. M112-S2-A-TR-SUP-X-CL-V or P001-S1-A-TR-GUI-F-GP-T
    - Stage 1 (6 parts, optional 7th -S1/-S2/-S3): T<3DIGITS>-<LANG>-<CHAR>-<GENDER>-<MODEL>-<SCENARIO>
      e.g. T023-TR-GUI-F-GP-R
    - Neutral Training / Reference: TRAINING-<NN>-<H|M|L> or REF-<NN>-<H|M|L> (optional model segment before H|M|L)
      e.g. REF-01-H, TRAINING-02-M, REF-03-L
    """
    if not raw_id or not raw_id.strip():
        raise ProtocolError(
            "Please enter a Conversation ID (e.g. M112-S2-A-TR-SUP-X-CL-V, T023-TR-GUI-F-GP-R, or REF-01-H)."
        )

    root = project_root or DEFAULT_PROJECT_ROOT
    cfg = load_protocol_config(root)

    parts = [part.strip().upper() for part in raw_id.strip().split("-")]
    if NEUTRAL_PREFIX_PATTERN.match(parts[0]):
        return _parse_neutral_conversation_id(parts, root, cfg)

    if len(parts) not in (6, 7, 8):
        raise ProtocolError(
            "Invalid Conversation ID format. Expected either 8 segments "
            "(<M/P###>-<S1-3>-<A/B>-<LANG>-<CHAR>-<F/M/X>-<GP/CL>-<T/V>) "
            "or 6 Stage-1 / calibration segments (<T/C###>-<LANG>-<CHAR>-<F/M/X>-<GP/CL>-<D/R>)."
        )

    participant_part = parts[0]
    match = STAGE_PARTICIPANT_PATTERN.match(participant_part)
    if not match:
        raise ProtocolError(
            f"Invalid participant segment '{participant_part}'. "
            "Expected stage letter (T, P, M, or C) + 3 digits (e.g. M112, P001, T023, C003)."
        )
    stage_code, participant_number = match.group(1), match.group(2)
    stages_cfg = cfg["stages"]
    if stage_code not in stages_cfg:
        raise ProtocolError(f"Unsupported stage code '{stage_code}'.")
    stage_label = str(stages_cfg[stage_code])

    sessions_cfg = cfg["sessions"]
    plans_cfg = cfg["plans"]
    inputs_cfg = cfg["inputs"]
    scenarios_cfg = cfg["scenarios"]

    if len(parts) == 8:
        if stage_code not in {"P", "M"}:
            raise ProtocolError(
                f"8-segment IDs are for Pilot (P###) or Main Study (M###), not '{participant_part}'."
            )
        _, sess_raw, plan_code, lang_code, char_code, raw_gender, model_code, input_code = parts
        session_number = _parse_session_segment(sess_raw, sessions_cfg)
        if plan_code not in plans_cfg:
            raise ProtocolError(
                f"Invalid plan code '{plan_code}'. Expected one of: {', '.join(plans_cfg)}."
            )
        if input_code not in inputs_cfg:
            raise ProtocolError(
                f"Invalid input code '{input_code}'. Expected one of: {', '.join(inputs_cfg)}."
            )
        plan_label = str(plans_cfg[plan_code])
        input_label = str(inputs_cfg[input_code])
        scenario_code: str | None = None
        scenario_label: str | None = None
        canonical_parts = [
            participant_part,
            f"S{session_number}",
            plan_code,
            lang_code,
            char_code,
        ]
    else:
        if stage_code not in SIX_SEGMENT_STAGES:
            raise ProtocolError(
                f"Pilot/Main IDs ('{participant_part}') require 8 segments: "
                f"{participant_part}-S1-A-TR-GUI-F-CL-T."
            )
        _, lang_code, char_code, raw_gender, model_code, scenario_code = parts[:6]
        if scenario_code not in scenarios_cfg:
            raise ProtocolError(
                f"Invalid scenario code '{scenario_code}'. Expected one of: {', '.join(scenarios_cfg)}."
            )
        session_number = (
            _parse_session_segment(parts[6], sessions_cfg)
            if len(parts) == 7
            else int(cfg.get("default_session_number", 1))
        )
        plan_code = None
        plan_label = None
        input_code = None
        input_label = None
        scenario_label = str(scenarios_cfg[scenario_code])
        canonical_parts = [participant_part, lang_code, char_code]

    languages = cfg["languages"]
    if lang_code not in languages:
        raise ProtocolError(
            f"Invalid language code '{lang_code}'. Expected one of: {', '.join(languages)}."
        )

    characters = cfg["characters"]
    if char_code not in characters:
        raise ProtocolError(
            f"Invalid character code '{char_code}'. Expected one of: {', '.join(characters)}."
        )

    gender_code = _resolve_gender_code(raw_gender, cfg)
    genders = cfg["genders"]

    models = cfg["models"]
    if model_code not in models:
        raise ProtocolError(
            f"Invalid model code '{model_code}'. Expected one of: {', '.join(models)}."
        )

    if len(parts) == 8:
        canonical_parts.extend([gender_code, model_code, str(input_code)])
    else:
        canonical_parts.extend([gender_code, model_code, str(scenario_code)])
        if len(parts) == 7:
            canonical_parts.append(f"S{session_number}")
    canonical_id = "-".join(canonical_parts)

    prompts_dir = _prompts_dir(root, cfg, prompt_set)
    prompt_version = _get_prompt_version(prompts_dir, cfg)

    name_key = f"{lang_code}_{gender_code}"
    names_map = cfg["names"]
    if name_key not in names_map:
        raise ProtocolError(f"No persona name configured for '{name_key}'.")

    example_numbers: tuple[int, ...] = ()
    if (prompts_dir / V2_STYLE_CUES).exists():
        # Prompt set in the v2 format: the template, plus the character assembled from the
        # personality, style-cue and phrase-bank files (see _assemble_v2).
        persona_name = str(names_map[name_key]["name"])
        system_prompt, prompt_blocks, example_numbers = _assemble_v2(
            prompts_dir,
            char_code=char_code,
            lang_code=lang_code,
            session_number=session_number,
            # The name as the persona writes it in its language (12 Dec 2026: «Aya» in the prompt made the
            # Russian persona write «Меня зовут Aya» in Latin letters). The conversation's record keeps the
            # configured name; only the prompt gets this one.
            persona_name=str(names_map[name_key].get("prompt_name") or persona_name),
            summaries=_summaries_slot(session_number, previous_session_summaries),
            seed=canonical_id,
        )
    else:
        char_block = _read_prompt_block(
            prompts_dir / characters[char_code]["prompt_file"], f"character:{char_code}"
        )
        lang_block = _read_prompt_block(
            prompts_dir / languages[lang_code]["prompt_file"], f"language:{lang_code}"
        )
        name_block = _read_prompt_block(
            prompts_dir / names_map[name_key]["prompt_file"], f"name:{name_key}"
        )
        persona_name = str(names_map[name_key]["name"])

        template_path = prompts_dir / TEMPLATE_FILENAME
        if template_path.exists():
            # Prompt set with a template (prompts/v1 and later): one text with {SLOTS}.
            # The session number and the summaries are slots of the template,
            # so nothing is appended after it.
            template_block = _read_prompt_block(template_path, "template")
            summaries = (previous_session_summaries or "").strip()
            if not summaries:
                if session_number > 1:
                    raise ProtocolError(
                        f"Session {session_number} needs the summary of the previous session(s), "
                        "and none was given."
                    )
                summaries = FIRST_SESSION_SUMMARY
            system_prompt = _fill_template(
                template_block,
                {
                    "PERSONA_NAME": persona_name,
                    "SESSION_NUMBER": str(session_number),
                    "NAME_BLOCK": name_block,
                    "PREVIOUS_SESSION_SUMMARIES": summaries,
                    "CHARACTER": char_block,
                    "LANGUAGE": lang_block,
                },
            )
            prompt_blocks = {
                "template": template_block,
                "character": char_block,
                "language": lang_block,
                "name": name_block,
            }
        else:
            # Older prompt sets without a template: four blocks joined in a fixed order.
            core_block = _read_prompt_block(prompts_dir / "core.txt", "core")
            prompt_blocks = {
                "core": core_block,
                "character": char_block,
                "language": lang_block,
                "name": name_block,
            }
            ordered_blocks = [core_block, char_block, lang_block, name_block]

            if session_number > 1 and plan_code != "B":
                ordered_blocks.append(
                    f"[SESSION CONTEXT — SESSION {session_number} OF 3]\n"
                    f"This is session {session_number}. Gently taper explicit guidance on the "
                    "thought-emotion-behaviour link so the user articulates the connection more autonomously."
                )

            system_prompt = "\n\n".join(ordered_blocks)

    model_spec = _build_model_spec(model_code, models[model_code])

    return ConversationConfig(
        conversation_id=canonical_id,
        trial_id=participant_part,
        stage_code=stage_code,
        stage_label=stage_label,
        participant_number=participant_number,
        language_code=lang_code,
        language_name=languages[lang_code]["name"],
        character_code=char_code,
        character_label=characters[char_code]["label"],
        gender_code=gender_code,
        gender_label=genders[gender_code],
        persona_name=persona_name,
        model=model_spec,
        session_number=session_number,
        plan_code=plan_code,
        plan_label=plan_label,
        input_code=input_code,
        input_label=input_label,
        scenario_code=scenario_code,
        scenario_label=scenario_label,
        prompt_version=prompt_version,
        prompt_blocks=prompt_blocks,
        system_prompt=system_prompt,
        example_numbers=example_numbers,
    )


def _prompts_dir(root: Path, cfg: dict[str, Any], prompt_set: str | None = None) -> Path:
    """The prompt set in use: protocol_config.json's prompts_dir, or the folder named by CBT_PROMPTS
    next to it (for example CBT_PROMPTS=v2 → prompts/v2), so a set can be switched without editing
    the config. prompt_set ("v1", "v2"): one conversation's own choice (the team's sandbox)."""
    configured = root / cfg.get("prompts_dir", "Prompts")
    if prompt_set:
        if not re.fullmatch(r"v\d+", prompt_set):
            raise ProtocolError(f"Unknown prompt set '{prompt_set}'.")
        return configured.parent / prompt_set
    chosen = os.environ.get("CBT_PROMPTS", "").strip()
    return configured.parent / chosen if chosen else configured


def _summaries_slot(session_number: int, previous_session_summaries: str | None) -> str:
    summaries = (previous_session_summaries or "").strip()
    if summaries:
        return summaries
    if session_number > 1:
        raise ProtocolError(
            f"Session {session_number} needs the summary of the previous session(s), and none was given."
        )
    return FIRST_SESSION_SUMMARY


def _style_cue_lines(rows: list[dict[str, str]], column: str, lang_code: str) -> list[str]:
    """One line per non-empty cell, "Row name: text". A row named for one language ("EN: ...") is
    used only in sessions in that language."""
    lines = []
    for row in rows:
        name, text = row["row"], row.get(column, "").strip()
        prefix = name.split(":", 1)[0]
        if ":" in name and prefix.isupper() and len(prefix) == 2 and prefix != lang_code:
            continue
        if text:
            lines.append(f"{name}: {text}")
    return lines


def _assemble_v2(
    prompts_dir: Path,
    *,
    char_code: str,
    lang_code: str,
    session_number: int,
    persona_name: str,
    summaries: str,
    seed: str,
) -> tuple[str, dict[str, str], tuple[int, ...]]:
    """Assemble a v2 prompt, following the assembly note of "Persona prompt v2: template":

    - {PERSONALITY}: the persona's block from personality/<CODE>.txt;
    - {STYLE_CUES}: "Shared by every persona:", one line per non-empty cell of the Shared minimum
      column, then "Your own style:", one line per non-empty cell of the persona's column;
    - {EXAMPLES}: one variant per move from the phrase bank, in the session's language, without the
      [n] numbers. Close: in session 3 only the "(Session 3)" variant, in sessions 1-2 only the others.
      The choice is random but fixed by the conversation ID (seed), so the same session always gets
      the same variants, also when the <character> block is given again by the tracker;
    - {LANGUAGE}: languages/<LANG>.txt.

    Returns (system prompt, blocks, numbers of the variants used). Refuses a template whose <safety>
    block is still empty.
    """
    template = _read_prompt_block(prompts_dir / TEMPLATE_FILENAME, "template")
    # The block itself is the <safety> tag on a line of its own (the word also appears in <priorities>).
    block = re.search(r"^<safety>\s*$(.*?)^</safety>\s*$", template, flags=re.M | re.S)
    safety = block.group(1).strip() if block else ""
    if safety in ("", "[ ]", "[]"):
        raise ProtocolError(f"The <safety> block of {prompts_dir.name}/template.txt is empty; "
                            "this prompt set cannot be used until it is filled.")
    personality = _read_prompt_block(prompts_dir / "personality" / f"{char_code}.txt", f"personality:{char_code}")
    lang_block = _read_prompt_block(prompts_dir / "languages" / f"{lang_code}.txt", f"language:{lang_code}")
    style_rows = json.loads((prompts_dir / V2_STYLE_CUES).read_text(encoding="utf-8"))
    if char_code not in style_rows[0]:
        raise ProtocolError(f"style_cues.json has no column for '{char_code}'.")
    style_cues = "\n".join(
        ["Shared by every persona:", *_style_cue_lines(style_rows, "shared", lang_code),
         "Your own style:", *_style_cue_lines(style_rows, char_code, lang_code)]
    )
    bank = json.loads((prompts_dir / "phrase_bank.json").read_text(encoding="utf-8"))
    if char_code not in bank:
        raise ProtocolError(f"phrase_bank.json has no persona '{char_code}'.")
    chooser = random.Random(seed)
    example_lines, numbers = [], []
    for move, by_language in bank[char_code].items():
        variants = [v for v in by_language.get(lang_code, []) if v["session_3"] == (move == "Close" and session_number == 3)]
        if not variants:
            raise ProtocolError(f"phrase_bank.json: no variant for {char_code} / {move} / {lang_code}.")
        picked = chooser.choice(variants)
        example_lines.append(f'{move}: "{picked["text"]}"')
        numbers.append(int(picked["n"]))
    examples = "\n".join(example_lines)

    system_prompt = _fill_template(
        template,
        {
            "PERSONA_NAME": persona_name,
            "SESSION_NUMBER": str(session_number),
            "PREVIOUS_SESSION_SUMMARIES": summaries,
            "PERSONALITY": personality,
            "STYLE_CUES": style_cues,
            "EXAMPLES": examples,
            "LANGUAGE": lang_block,
        },
    )
    # The whole <character> block as assembled, for the tracker's reminder (server/tracker.py).
    # (the tag on a line of its own: the word <character> also appears in <priorities>)
    found = re.search(r"^<character>\s*$(.*?)^</character>\s*$", system_prompt, flags=re.M | re.S)
    if not found:
        raise ProtocolError("The template has no <character> block.")
    character = found.group(1).strip("\n")
    blocks = {
        "template": template,
        "character": character,
        "personality": personality,
        "style_cues": style_cues,
        "examples": examples,
        "language": lang_block,
    }
    return system_prompt, blocks, tuple(numbers)


def get_persona_name(
    language_code: str,
    gender_code: str,
    project_root: Path | None = None,
) -> str:
    """Return the configured persona name for a (language, gender) pair."""
    cfg = load_protocol_config(project_root)
    resolved_gender = _resolve_gender_code(gender_code, cfg)
    key = f"{language_code.strip().upper()}_{resolved_gender}"
    entry = cfg.get("names", {}).get(key)
    if not entry:
        raise ProtocolError(f"No persona name configured for '{key}'.")
    return str(entry["name"])


def next_trial_id(
    transcripts_dir: Path,
    backup_dir: Path | None = None,
    prefix: str = "T",
) -> str:
    """Scan saved transcripts and return the next unused sequential ID for a stage prefix."""
    stage_prefix = prefix.strip().upper()
    if stage_prefix not in {"T", "P", "M", "C"}:
        raise ProtocolError(f"Unsupported stage prefix '{prefix}'. Expected T, P, M, or C.")
    pattern = re.compile(rf"^{re.escape(stage_prefix)}(\d{{3}})-", re.IGNORECASE)

    max_num = 0
    dirs_to_scan = [transcripts_dir]
    if backup_dir is not None:
        dirs_to_scan.append(backup_dir)

    for folder in dirs_to_scan:
        if not folder.exists():
            continue
        for file_path in folder.glob("*.txt"):
            match = pattern.match(file_path.stem)
            if match:
                num = int(match.group(1))
                if num > max_num:
                    max_num = num

    return f"{stage_prefix}{max_num + 1:03d}"


def build_conversation_id(
    trial_id: str,
    language_code: str,
    character_code: str,
    gender_code: str,
    model_code: str,
    scenario_code: str = "R",
    session_number: int = 1,
    plan_code: str = "A",
    input_code: str = "T",
    include_session: bool = False,
    project_root: Path | None = None,
) -> str:
    """Assemble and validate a canonical Stage 1 (6-part) or Pilot/Main (8-part) ID."""
    participant_part = trial_id.strip().upper()
    match = STAGE_PARTICIPANT_PATTERN.match(participant_part)
    if not match:
        raise ProtocolError(
            f"Invalid participant segment '{trial_id}'. Expected T/P/M/C + 3 digits (e.g. M112, P001, T023, C003)."
        )
    stage_code = match.group(1)

    if stage_code in {"P", "M"}:
        parts = [
            participant_part,
            f"S{int(session_number)}",
            plan_code.strip().upper(),
            language_code.strip().upper(),
            character_code.strip().upper(),
            gender_code.strip().upper(),
            model_code.strip().upper(),
            input_code.strip().upper(),
        ]
    else:
        parts = [
            participant_part,
            language_code.strip().upper(),
            character_code.strip().upper(),
            gender_code.strip().upper(),
            model_code.strip().upper(),
            scenario_code.strip().upper(),
        ]
        if include_session:
            parts.append(f"S{int(session_number)}")

    raw_id = "-".join(parts)
    return parse_conversation_id(raw_id, project_root=project_root).conversation_id


def _sandbox_prompt_candidates(
    prompts_dir: Path,
    cfg: dict[str, Any],
) -> dict[str, Path]:
    """Discover available sandbox prompt files under prompts_dir (and prompts_dir/sandbox)."""
    candidates: dict[str, Path] = {}
    if not prompts_dir.exists():
        return candidates

    neutral_prompts = cfg.get("neutral_prompts", DEFAULT_NEUTRAL_PROMPTS)
    for filename in neutral_prompts.values():
        candidate = prompts_dir / str(filename).strip()
        if candidate.is_file():
            candidates[candidate.stem] = candidate

    for file_path in sorted(prompts_dir.glob("prompt_*.txt")):
        if file_path.is_file() and file_path.stem not in candidates:
            candidates[file_path.stem] = file_path

    sandbox_subdir = prompts_dir / "sandbox"
    if sandbox_subdir.is_dir():
        for file_path in sorted(sandbox_subdir.glob("*.txt")):
            if file_path.is_file() and file_path.stem not in candidates:
                candidates[file_path.stem] = file_path

    return candidates


def list_sandbox_prompts(project_root: Path | None = None) -> list[str]:
    """Return sorted prompt names available for the TEAM/ADMIN sandbox dropdown."""
    root = project_root or DEFAULT_PROJECT_ROOT
    cfg = load_protocol_config(root)
    prompts_dir = root / cfg.get("prompts_dir", "Prompts")
    return sorted(_sandbox_prompt_candidates(prompts_dir, cfg).keys())


def load_sandbox_prompt(prompt_name: str, project_root: Path | None = None) -> str:
    """Load and validate a sandbox prompt by name (e.g. 'prompt_H', 'prompt_H.txt', or 'H')."""
    cleaned = (prompt_name or "").strip()
    if not cleaned:
        raise ProtocolError("Please select a sandbox prompt.")

    root = project_root or DEFAULT_PROJECT_ROOT
    cfg = load_protocol_config(root)
    prompts_dir = root / cfg.get("prompts_dir", "Prompts")
    candidates = _sandbox_prompt_candidates(prompts_dir, cfg)

    stem = cleaned[:-4] if cleaned.lower().endswith(".txt") else cleaned
    neutral_prompts = {
        str(k).strip().upper(): str(v).strip()
        for k, v in cfg.get("neutral_prompts", DEFAULT_NEUTRAL_PROMPTS).items()
    }

    target_path: Path | None = None
    if stem in candidates:
        target_path = candidates[stem]
    elif cleaned.upper() in neutral_prompts:
        target_path = prompts_dir / neutral_prompts[cleaned.upper()]
    else:
        for name, path in candidates.items():
            if name.lower() == stem.lower():
                target_path = path
                break

    if target_path is None:
        available = ", ".join(sorted(candidates.keys())) or "none"
        raise ProtocolError(
            f"Unknown sandbox prompt '{prompt_name}'. Available prompts: {available}."
        )

    resolved_dir = prompts_dir.resolve()
    resolved_target = target_path.resolve()
    if resolved_dir not in resolved_target.parents:
        raise ProtocolError(f"Invalid sandbox prompt path '{prompt_name}'.")

    return _read_prompt_block(resolved_target, f"sandbox:{target_path.stem}")
