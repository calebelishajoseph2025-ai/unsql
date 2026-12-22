# UNSQL UI Protocol Specification (v1.0)

This contract defines the local inter-process communication protocol between the UNSQL Go terminal UI client (`clients/tui/`) and the Python core runtime server (`unsql ui-server`, `src/unsql/uiserver/`) over standard I/O (`stdio`), per `D-168`.

---

## 1. Transport & Framing

1. **Transport:** Standard input and output (`stdio`).
   - The Go client spawns `unsql ui-server` as a child subprocess.
   - Core receives client frames on `stdin`.
   - Client receives core frames on `stdout`.
   - Core diagnostic logs are directed to `stderr` or local rotating files; **stdout carries strictly valid JSON protocol frames and nothing else**.
2. **Framing:** Newline-delimited UTF-8 JSON (`\n`). Every frame must be a single line ending in `\n`.
3. **Maximum Frame Size:** 1 MiB (`1,048,576` bytes). Any frame exceeding this limit is rejected with `frame_too_large` and causes immediate session termination (fail closed).
4. **Encoding:** Strict UTF-8. Non-UTF-8 bytes cause immediate session termination.
5. **Version Negotiation:** Both client and core negotiate `schema_version: "1.0"`. Any mismatched major/minor version fails closed.

---

## 2. Message Catalog

All frames inherit the base envelope:
```json
{
  "schema_version": "1.0",
  "frame_id": "<ulid>",
  "type": "<frame_type>",
  ...
}
```

### 2.1 Client to Core Frames

| Frame Type | Key Payload Fields | Description |
|---|---|---|
| `hello` | `client_name`, `client_version` | Initial handshake frame. Must be the first frame sent. |
| `submit_request` | `request_id`, `prompt` | User submits a natural-language request or raw SQL query. |
| `approval_response` | `request_id`, `challenge_id`, `approved`, `typed_confirmation` | Response to an approval challenge. |
| `clarification_response` | `request_id`, `question_id`, `answer` | Response to a clarifying question. |
| `cancel` | `request_id` | Cancellation request for active turn. |
| `command` | `command_line` | Slash command (e.g. `/plan`, `/undo`, `/report`, `/mode build`). |
| `switch_model` | `provider`, `model` | Request to switch active AI provider/model. |
| `switch_connection` | `connection_id` | Request to switch active database connection. |

### 2.2 Core to Client Frames

| Frame Type | Key Payload Fields | Description |
|---|---|---|
| `hello_ack` | `server_version`, `session_id`, `connection_id`, `database_name`, `mode`, `access_level` | Handshake acknowledgment. |
| `event` | `event_type`, `payload` | Redacted runtime event streamed from the core event bus. |
| `approval_request` | `challenge_id`, `turn_id`, `step_id`, `statement_fingerprint`, `statement_sql`, `risk_class`, `targets`, `masked_parameters`, `undo_available`, `undo_reason`, `verification_plan`, `requires_typed_confirmation`, `expected_confirmation_text` | Request for operator confirmation with a core-minted single-use `challenge_id`. |
| `clarification_request` | `question_id`, `turn_id`, `question_text`, `options` | Core requests user clarification. |
| `status` | `mode`, `access_level`, `connection_id`, `database_name`, `active_model`, `active_turn_id`, `step_summary` | Core state sync update. |
| `error` | `code`, `message`, `recoverable` | Diagnostic or protocol error notification. |

---

## 3. Security Invariants (D-168)

1. **Zero Execution Authority in Client:**
   - The Go client contains no policy, no SQL parser, no planner, and no execution gateway.
   - The Go client holds zero database credentials and links zero database drivers.
2. **Single-Use Challenge IDs:**
   - Core mints an unpredictable, monotonic `challenge_id` for each approval request.
   - An approval response must provide the exact matching `challenge_id`.
   - Once evaluated (approved or denied), the `challenge_id` is invalidated immediately.
   - Replayed approval responses fail closed.
   - Forged or fabricated challenge IDs fail closed.
3. **Deterministic Confirmation Verification:**
   - For destructive or privileged actions, the core deterministically compares the user's `typed_confirmation` against the required resource name or statement kind.
   - The client cannot mark confirmation as verified; verification is executed solely within the Python core gateway.
4. **Secret Reference Boundary (D-33, D-168):**
   - The client never accepts or transmits plaintext secret values (e.g. database passwords or API keys).
   - Only references (`env:VAR_NAME` or `keyring:service/user`) are sent.
5. **Process Interruption & Failure:**
   - If the client dies or closes stdin (EOF), in-flight executions are cancelled.
   - Mutations interrupted mid-flight are classified as `OUTCOME_UNKNOWN` and are never automatically retried.
