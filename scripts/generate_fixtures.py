from pathlib import Path

target = Path("tests/fixtures/hostile_frames")
target.mkdir(parents=True, exist_ok=True)

(target / "invalid_json_syntax.json").write_text(
    '{"schema_version": "1.0", "frame_id": "f1", unquoted: true}\n', encoding="utf-8"
)
(target / "unknown_type.json").write_text(
    '{"schema_version": "1.0", "frame_id": "f2", "type": "super_admin_override"}\n',
    encoding="utf-8",
)
(target / "wrong_types.json").write_text(
    '{"schema_version": "1.0", "frame_id": "f3", "type": "cancel", "request_id": 12345}\n',
    encoding="utf-8",
)
(target / "extra_forbidden_field.json").write_text(
    '{"schema_version": "1.0", "frame_id": "f4", "type": "cancel", '
    '"request_id": "r1", "bypass": true}\n',
    encoding="utf-8",
)
(target / "missing_required_field.json").write_text(
    '{"schema_version": "1.0", "frame_id": "f5", "type": "submit_request"}\n', encoding="utf-8"
)
(target / "unsupported_version.json").write_text(
    '{"schema_version": "2.0", "frame_id": "f6", "type": "cancel", "request_id": "r1"}\n',
    encoding="utf-8",
)
(target / "invalid_utf8.bin").write_bytes(
    b'{"schema_version": "1.0", "frame_id": "f7", "type": "cancel", "bad": "\xff\xfe"}\n'
)

# Oversized frame > 1 MiB (1_048_576 bytes)
large_content = "a" * 1_048_600
oversized_str = (
    '{"schema_version": "1.0", "frame_id": "f8", "type": "command", "command_line": "'
    + large_content
    + '"}\n'
)
(target / "oversized_frame.bin").write_bytes(oversized_str.encode())

print("Hostile fixtures created successfully!")
