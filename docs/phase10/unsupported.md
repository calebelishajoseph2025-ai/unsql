# Phase 10 — Unsupported / Harmonized Behaviors

Where an owner requirement appears to conflict with an invariant in `PROMPT.md`, the invariant strictly wins and the harmonization is recorded here (Packet 10.13).

## 1. "set apikey" Command and Secret Values (D-33 vs Packet 10.13(g))

- **Owner Requirement (g):** `"set apikey"` is a reserved command that never reaches the model.
- **Contract Invariant (D-33):** "Secret values are never typed into the client: it collects references only (`env:NAME` or a keyring reference, D-33), and a test proves the client has no field for a secret value and that its logs and frames never contain one."
- **Harmonized Behavior:**
  Typing `set apikey` or `/set apikey` in the client is intercepted immediately and never reaches the model or logs. Instead of prompting for a raw secret string (which would violate D-33 and fail the zero-secret reflection test), the client renders an instructional card explaining that API keys are managed exclusively via environment variables (`UNSQL_OPENROUTER_API_KEY`, `UNSQL_NVIDIA_API_KEY`, etc.) or keyring references (`env:NAME` / `keyring:NAME`), and prompts the user to use `Ctrl+M` / `/model` to select active models.

## 2. Invariant Status

All other requirements (a) through (h) of Packet 10.13 are fully implemented and verified without conflict:
- **(a) AI Response Separators:** Verified (trailing line omitted on clarifying questions).
- **(b) Action Completion Prompt:** Verified (every action concludes with `"anything else?"`).
- **(c) Engine Table Layout:** Verified (authentic ASCII border and cell padding, no value truncation or altering wrapping).
- **(d) 7-Row Picker with Scroll Position:** Verified (exactly 7 visible rows, `[1-7 of 8]`, `[2-8 of 8]`, up/down arrow navigation).
- **(e) Create-Table Clarification Sequence:** Verified (attribute/datatype iterative dialogue, PK prompt, and tabular summary confirmation).
- **(f) PK Collision Resolution:** Verified (arrow-key selectable options: remove existing, change new key, do nothing; never a bare error).
- **(g) Reserved Commands:** Verified (`set apikey`, `connect`, `disconnect`, `list`, `functions`, `exit` intercepted locally; `exit` terminates client only).
- **(h) 60-Second Smoke Transcript:** Verified and captured from client start to first answer.
