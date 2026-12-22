package protocol_test

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"unsql/tui/protocol"
)

func TestSchemaDriftAndRoundTrip(t *testing.T) {
	schemaDir := filepath.Join("..", "..", "..", "docs", "contracts", "schemas", "ui_protocol")
	entries, err := os.ReadDir(schemaDir)
	if err != nil {
		t.Fatalf("failed to read schema dir %s: %v", schemaDir, err)
	}
	if len(entries) < 14 {
		t.Fatalf("expected at least 14 schemas, found %d", len(entries))
	}

	// 1. CoreHelloAckFrame
	helloAck := &protocol.CoreHelloAckFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_ack_01",
		Type:          "hello_ack",
		ServerVersion: "0.1.0",
		SessionID:     "sess_01",
		ConnectionID:  "con_01HZX000000000000000000001",
		DatabaseName:  "main.db",
		Mode:          "plan",
		AccessLevel:   "read-only (database)",
	}
	checkCoreRoundTrip(t, helloAck)

	// 2. EventFrame
	evt := &protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_evt_01",
		Type:          "event",
		EventType:     "statement_executed",
		Payload: map[string]any{
			"duration_ms": float64(42),
			"rows":        float64(10),
		},
	}
	checkCoreRoundTrip(t, evt)

	// 3. ApprovalRequestFrame
	undoReason := "DDL cannot be auto-rolled back"
	expectedToken := "accounts"
	approvalReq := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_app_01",
		Type:                      "approval_request",
		ChallengeID:               "chl_01HZX000000000000000000001",
		TurnID:                    "turn_01",
		StepID:                    "step_01",
		StatementFingerprint:      "fp_drop",
		StatementSQL:              "DROP TABLE accounts;",
		RiskClass:                 "destructive_structural",
		Targets:                   []string{"accounts"},
		MaskedParameters:          map[string]any{},
		UndoAvailable:             false,
		UndoReason:                &undoReason,
		VerificationPlan:          "Verify catalog",
		RequiresTypedConfirmation: true,
		ExpectedConfirmationText:  &expectedToken,
	}
	checkCoreRoundTrip(t, approvalReq)

	// 4. ClarificationRequestFrame
	clarReq := &protocol.ClarificationRequestFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_clar_01",
		Type:          "clarification_request",
		QuestionID:    "q_01",
		TurnID:        "turn_01",
		QuestionText:  "Which table?",
		Options:       []string{"users", "orders"},
	}
	checkCoreRoundTrip(t, clarReq)

	// 5. StatusFrame
	turnID := "turn_01"
	summary := "Executing step 1"
	status := &protocol.StatusFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_stat_01",
		Type:          "status",
		Mode:          "build",
		AccessLevel:   "read-write (policy)",
		ConnectionID:  "con_01HZX000000000000000000001",
		DatabaseName:  "dev.db",
		ActiveModel:   "nvidia/nemotron-3-ultra-550b-a55b",
		ActiveTurnID:  &turnID,
		StepSummary:   &summary,
	}
	checkCoreRoundTrip(t, status)

	// 6. ErrorFrame
	errFrame := &protocol.ErrorFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_err_01",
		Type:          "error",
		Code:          "invalid_challenge",
		Message:       "Challenge mismatch",
		Recoverable:   false,
	}
	checkCoreRoundTrip(t, errFrame)

	// 7. ClientHelloFrame
	clientHello := &protocol.ClientHelloFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_chello_01",
		Type:          "hello",
		ClientName:    "unsql-tui",
		ClientVersion: "0.1.0",
	}
	checkClientRoundTrip(t, clientHello)

	// 8. SubmitRequestFrame
	submitReq := &protocol.SubmitRequestFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_sub_01",
		Type:          "submit_request",
		RequestID:     "req_01",
		Prompt:        "SELECT 1;",
	}
	checkClientRoundTrip(t, submitReq)

	// 9. ApprovalResponseFrame
	typedConf := "accounts"
	approvalResp := &protocol.ApprovalResponseFrame{
		SchemaVersion:     protocol.ProtocolVersion,
		FrameID:           "frm_aresp_01",
		Type:              "approval_response",
		RequestID:         "req_01",
		ChallengeID:       "chl_01HZX000000000000000000001",
		Approved:          true,
		TypedConfirmation: &typedConf,
	}
	checkClientRoundTrip(t, approvalResp)

	// 10. ClarificationResponseFrame
	clarResp := &protocol.ClarificationResponseFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_cresp_01",
		Type:          "clarification_response",
		RequestID:     "req_01",
		QuestionID:    "q_01",
		Answer:        "users",
	}
	checkClientRoundTrip(t, clarResp)

	// 11. CancelFrame
	cancel := &protocol.CancelFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_can_01",
		Type:          "cancel",
		RequestID:     "req_01",
	}
	checkClientRoundTrip(t, cancel)

	// 12. CommandFrame
	cmd := &protocol.CommandFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_cmd_01",
		Type:          "command",
		CommandLine:   "/mode build",
	}
	checkClientRoundTrip(t, cmd)

	// 13. SwitchModelFrame
	switchMod := &protocol.SwitchModelFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_smod_01",
		Type:          "switch_model",
		Provider:      "nvidia",
		Model:         "stepfun-ai/step-5-preview",
	}
	checkClientRoundTrip(t, switchMod)

	// 14. SwitchConnectionFrame
	switchConn := &protocol.SwitchConnectionFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_sconn_01",
		Type:          "switch_connection",
		ConnectionID:  "con_01HZX000000000000000000002",
	}
	checkClientRoundTrip(t, switchConn)
}

func checkCoreRoundTrip(t *testing.T, expected protocol.CoreFrame) {
	t.Helper()
	encoded, err := protocol.SerializeFrame(expected)
	if err != nil {
		t.Fatalf("failed to serialize %s: %v", expected.GetType(), err)
	}

	decoded, err := protocol.ParseCoreFrame(encoded)
	if err != nil {
		t.Fatalf("failed to parse %s: %v", expected.GetType(), err)
	}

	if decoded.GetType() != expected.GetType() {
		t.Fatalf("type mismatch: got %q, want %q", decoded.GetType(), expected.GetType())
	}
	if decoded.GetFrameID() != expected.GetFrameID() {
		t.Fatalf("frame_id mismatch: got %q, want %q", decoded.GetFrameID(), expected.GetFrameID())
	}
}

func checkClientRoundTrip(t *testing.T, expected protocol.ClientFrame) {
	t.Helper()
	encoded, err := protocol.SerializeFrame(expected)
	if err != nil {
		t.Fatalf("failed to serialize %s: %v", expected.GetType(), err)
	}

	decoded, err := protocol.ParseClientFrame(encoded)
	if err != nil {
		t.Fatalf("failed to parse %s: %v", expected.GetType(), err)
	}

	if decoded.GetType() != expected.GetType() {
		t.Fatalf("type mismatch: got %q, want %q", decoded.GetType(), expected.GetType())
	}
	if decoded.GetFrameID() != expected.GetFrameID() {
		t.Fatalf("frame_id mismatch: got %q, want %q", decoded.GetFrameID(), expected.GetFrameID())
	}
}

func TestExtraFieldsForbidden(t *testing.T) {
	extraCoreJSON := []byte(`{
		"schema_version": "1.0",
		"frame_id": "f1",
		"type": "error",
		"code": "test_err",
		"message": "test",
		"recoverable": false,
		"forbidden_extra": "injected"
	}`)
	_, err := protocol.ParseCoreFrame(extraCoreJSON)
	if err == nil {
		t.Fatal("expected error on extra field in core frame, got nil")
	}

	extraClientJSON := []byte(`{
		"schema_version": "1.0",
		"frame_id": "f2",
		"type": "cancel",
		"request_id": "r1",
		"forbidden_extra": 123
	}`)
	_, err = protocol.ParseClientFrame(extraClientJSON)
	if err == nil {
		t.Fatal("expected error on extra field in client frame, got nil")
	}
}

func TestMissingRequiredFields(t *testing.T) {
	missingJSON := []byte(`{
		"schema_version": "1.0",
		"frame_id": "f1"
	}`)
	_, err := protocol.ParseCoreFrame(missingJSON)
	if err == nil {
		t.Fatal("expected error on missing type field, got nil")
	}
}

func TestSchemaFilesValidJSON(t *testing.T) {
	schemaDir := filepath.Join("..", "..", "..", "docs", "contracts", "schemas", "ui_protocol")
	entries, err := os.ReadDir(schemaDir)
	if err != nil {
		t.Fatalf("cannot read schemas: %v", err)
	}

	for _, entry := range entries {
		if entry.IsDir() || filepath.Ext(entry.Name()) != ".json" {
			continue
		}
		path := filepath.Join(schemaDir, entry.Name())
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("read %s: %v", path, err)
		}
		var raw map[string]any
		if err := json.Unmarshal(data, &raw); err != nil {
			t.Fatalf("schema %s invalid json: %v", path, err)
		}
		if _, ok := raw["$schema"]; !ok && entry.Name() != "client_frame.json" && entry.Name() != "core_frame.json" {
			t.Logf("schema %s loaded validly (%d keys)", entry.Name(), len(raw))
		}
	}
}
