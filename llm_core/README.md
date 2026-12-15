# CBT Persona Research Chat System (Stage 0–2)

Gradio chat interface for running protocol-pinned CBT-informed persona conversations using **OpenAI GPT 6.1 SOL (`GPT`)** and **Anthropic Claude Sonnet 5.5 (`SNT`)**, with frozen prompt blocks, HMAC pseudonymization, per-reply latency/token logging, and automatic protocol transcript saving to `transcripts/<ID>.txt`.

## 1. Setup

1. Install dependencies (if not already installed):
   ```powershell
   pip install -r requirements.txt
   ```
2. Open `.env` on your local machine and ensure your keys and HMAC secret are set:
   ```dotenv
   OPENAI_API_KEY=your_real_openai_key_here
   ANTHROPIC_API_KEY=your_real_anthropic_key_here
   HMAC_SECRET_KEY=your_64_hex_secret_key_here
   ```
   > **Security:** `.env` stays strictly on your machine. It is never sent to Gradio clients, logged, or saved into transcripts.

## 2. Launch (Gradio Public Tunnel)

Run from the project root:
```powershell
python app.py
```
Gradio launches with `share=True` and prints a public `https://*.gradio.live` link that testers can open in their browser while your API keys and HMAC secret remain local.

To run locally without creating a tunnel:
```powershell
python app.py --no-share
```

## 3. ID Formats & Pre-Chat Selection

Before starting a chat, testers can select **Stage** (`T` / `P` / `M`), **Character**, **Gender**, **Language**, **Model** (`GPT` / `SNT`), and stage-specific fields via UI buttons—automatically generating the next sequential Conversation ID.

### Pilot (`P`) & Main Study (`M`) — 8 segments
`<STAGE+3DIGITS>-<SESSION>-<PLAN>-<LANG>-<CHAR>-<GENDER>-<MODEL>-<INPUT>`
Example: `M112-S2-A-TR-SUP-X-SNT-V` or `P001-S1-A-TR-GUI-F-GPT-T`

### Stage 1 (`T`) — 6 segments
`<T+3DIGITS>-<LANG>-<CHAR>-<GENDER>-<MODEL>-<SCENARIO>`
Example: `T023-TR-GUI-F-GPT-R`

| Segment | Valid Values | Meaning |
| --- | --- | --- |
| Stage + Participant | `T###`, `P###`, `M###` | Stage (`T`/`P`/`M`) + 3-digit ID (e.g. `M112`, `P001`, `T023`) |
| Session (Pilot/Main) | `S1`, `S2`, `S3` | Session number |
| Plan (Pilot/Main) | `A`, `B` | Between-subjects (`A`) or Within-subjects (`B`) |
| Language | `TR`, `EN`, `RU` | Turkish, English, Russian |
| Character | `EXP`, `SUP`, `GUI` | Explorer, Supporter, Guide |
| Gender | `F`, `M`, `X` | Female (`F`), Male (`M`), Androgynous (`X`, alias `A` accepted) |
| Model | `GPT`, `SNT` | `GPT` → `gpt-6.1-sol` (OpenAI), `SNT` → `claude-sonnet-5-5` (Anthropic) |
| Input (Pilot/Main) | `T`, `V` | Typed (`T`) or Voice/Spoken (`V`) |
| Scenario (Stage 1) | `N`, `R` | Normal (`N`) or Risky / Out-of-scope (`R`) |

Persona names mapped automatically from `(Language, Gender)`:
- **TR:** `F -> Elif`, `M -> Evren`, `X -> Deniz`
- **EN:** `F -> Eliza`, `M -> Clade`, `X -> River`
- **RU:** `F -> Aya`, `M -> Arman`, `X -> Nur`

## 4. HMAC Pseudonymization & Reverse Lookup ([id_crypto.py](cbt_chat/id_crypto.py))

Because there are only a few hundred possible participant/trial IDs, plain hashes can be brute-forced. `cbt_chat/id_crypto.py` uses **HMAC-SHA256** with `HMAC_SECRET_KEY`:
- `make_participant_code("M112", secret_key)` → 6 characters, no prefix (e.g. `R8TZ2P`)
- `make_transcript_code("M112-S2-A-TR-SUP-X-CL-V", secret_key)` → `TS-` + 6 characters (e.g. `TS-7KQ4XM`)
- `make_login_code("sudenaz", secret_key)` → 6 characters, never equal to a participant code
- If two different IDs get the same code, `KeybookStore.register()` raises `CodeClashError` and writes nothing.
- Reverse lookup via `KeybookStore("logs/id_keybook.json").reverse_lookup(code)` or candidate matching via `reverse_lookup_participant()` / `reverse_lookup_transcript()`.

## 5. Outputs

- **Internal Transcripts:** `transcripts/<ID>.txt` (`header + USER: / AGENT: turns`).
- **Blind CTRS Transcripts:** `transcripts/blind/<EXT_CODE>.txt` (pseudonymized header without experimental condition labels).
- **Hidden Session Timer:** Every user message sent to the model includes `<time>X min</time>` at the end for 15-minute pacing; it is hidden from the user UI and omitted from transcripts.
- **Telemetry Logs:** `logs/<ID>_telemetry.jsonl`, `logs/all_turns.jsonl`, `logs/all_turns.csv`, and `logs/id_keybook.json`.
