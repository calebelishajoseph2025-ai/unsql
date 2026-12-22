"""Generate JSON Schemas for UI Protocol frames (D-10, Packet 10.3)."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from unsql.uiserver.protocol import (
    ApprovalRequestFrame,
    ApprovalResponseFrame,
    CancelFrame,
    ClarificationRequestFrame,
    ClarificationResponseFrame,
    ClientHelloFrame,
    CommandFrame,
    CoreHelloAckFrame,
    ErrorFrame,
    EventFrame,
    StatusFrame,
    SubmitRequestFrame,
    SwitchConnectionFrame,
    SwitchModelFrame,
    client_frame_adapter,
    core_frame_adapter,
)

TARGET_DIR = Path("docs/contracts/schemas/ui_protocol")


def main() -> int:
    TARGET_DIR.mkdir(parents=True, exist_ok=True)

    models: list[tuple[str, type[BaseModel]]] = [
        ("client_hello", ClientHelloFrame),
        ("submit_request", SubmitRequestFrame),
        ("approval_response", ApprovalResponseFrame),
        ("clarification_response", ClarificationResponseFrame),
        ("cancel", CancelFrame),
        ("command", CommandFrame),
        ("switch_model", SwitchModelFrame),
        ("switch_connection", SwitchConnectionFrame),
        ("core_hello_ack", CoreHelloAckFrame),
        ("event", EventFrame),
        ("approval_request", ApprovalRequestFrame),
        ("clarification_request", ClarificationRequestFrame),
        ("status", StatusFrame),
        ("error", ErrorFrame),
    ]

    for name, model_cls in models:
        schema = model_cls.model_json_schema()
        out_path = TARGET_DIR / f"{name}.json"
        out_path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Wrote {out_path}")

    # Full union schemas
    client_union = client_frame_adapter.json_schema()
    (TARGET_DIR / "client_frame.json").write_text(
        json.dumps(client_union, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"Wrote {TARGET_DIR / 'client_frame.json'}")

    core_union = core_frame_adapter.json_schema()
    (TARGET_DIR / "core_frame.json").write_text(
        json.dumps(core_union, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"Wrote {TARGET_DIR / 'core_frame.json'}")

    print("All UI Protocol schemas generated successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
