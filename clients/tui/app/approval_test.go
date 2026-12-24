package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestBusyStatusPreservesApprovalAndSendFailureShowsUnknown(t *testing.T) {
	m := New(session.NewMockSession())
	m.InFlightTurn = true
	m.State = StateAwaitingApproval
	m.PendingApproval = NewApprovalState(&protocol.ApprovalRequestFrame{StatementSQL: "UPDATE sample SET v=1"})
	turn := "active"
	m.handleCoreFrame(&protocol.StatusFrame{ActiveTurnID: &turn})
	m.handleCoreFrame(&protocol.ErrorFrame{Code: "busy", Message: "Wait for the active request."})
	if m.State != StateAwaitingApproval || m.PendingApproval == nil || !m.InFlightTurn {
		t.Fatal("a nonterminal status or busy error dismissed the approval")
	}
	updated, _ := m.Update(coreSendErrorMsg{})
	m = updated.(Model)
	if m.LastOutcome != OutcomeUnknown || m.PendingApproval != nil || m.State != StateDisconnected {
		t.Fatal("a write-side transport failure did not show an unknown outcome")
	}
}

func TestApprovalNonCoerciveDefaultDeny(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_approval_1"

	expToken := "DROP customers"
	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_req_1",
		Type:                      "approval_request",
		ChallengeID:               "chl_01HZX000000000000000000001",
		TurnID:                    "turn_approval_1",
		StepID:                    "step_1",
		StatementFingerprint:      "fp_drop_table",
		StatementSQL:              "DROP TABLE customers;",
		RiskClass:                 "destructive",
		Targets:                   []string{"customers"},
		MaskedParameters:          map[string]any{},
		UndoAvailable:             false,
		VerificationPlan:          "Verify table dropped",
		RequiresTypedConfirmation: true,
		ExpectedConfirmationText:  &expToken,
	}

	// Model receives approval request
	updatedM, _ := m.Update(CoreFrameMsg{Frame: req})
	model := updatedM.(Model)

	if model.State != StateAwaitingApproval {
		t.Fatalf("expected state AwaitingApproval, got %v", model.State)
	}
	if model.PendingApproval == nil {
		t.Fatal("expected PendingApproval to be populated")
	}

	// Invariant: Non-coercive choice MUST default to DENY
	if model.PendingApproval.Choice != "deny" {
		t.Fatalf("expected default choice to be deny, got %q", model.PendingApproval.Choice)
	}

	// User immediately hits Enter on default choice
	deniedM, cmd := model.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if cmd == nil {
		t.Fatal("expected approval response cmd upon hitting enter on Deny")
	}

	_ = cmd()
	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	resp := sent[0].(*protocol.ApprovalResponseFrame)
	if resp.Approved {
		t.Fatal("expected approval response to be false (denied)")
	}
	if resp.ChallengeID != "chl_01HZX000000000000000000001" {
		t.Fatalf("expected challenge ID chl_01HZX000000000000000000001, got %s", resp.ChallengeID)
	}

	modelAfterDenial := deniedM.(Model)
	if modelAfterDenial.PendingApproval != nil {
		t.Fatal("expected PendingApproval to be cleared after response")
	}
}

func TestApprovalModelUpdateUnderResume(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.ActiveRequestID = "" // Command like /resume does not set ActiveRequestID!
	m.ActiveTurnID = ""

	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_req_res",
		Type:                      "approval_request",
		ChallengeID:               "chl_01HZX000000000000000000RES",
		TurnID:                    "trn_resume_turn_123",
		StepID:                    "step_1",
		StatementFingerprint:      "fp_insert",
		StatementSQL:              "INSERT INTO tbl VALUES (1);",
		RiskClass:                 "broad_write",
		Targets:                   []string{"tbl"},
		RequiresTypedConfirmation: false,
		VerificationPlan:          "Verify insert",
	}

	updatedM, _ := m.Update(CoreFrameMsg{Frame: req})
	model := updatedM.(Model)

	if model.State != StateAwaitingApproval {
		t.Fatalf("expected StateAwaitingApproval, got %v", model.State)
	}

	// Operator presses 'y' to approve
	_, cmd := model.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	if cmd == nil {
		t.Fatal("expected approval response cmd upon 'y'")
	}
	_ = cmd()

	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	resp := sent[0].(*protocol.ApprovalResponseFrame)
	if !resp.Approved {
		t.Fatal("expected Approved=true")
	}
	if resp.RequestID == "" {
		t.Fatal("expected non-empty RequestID in ApprovalResponseFrame even under /resume")
	}
	if resp.RequestID != "trn_resume_turn_123" {
		t.Fatalf("expected RequestID trn_resume_turn_123, got %q", resp.RequestID)
	}
}

func TestApprovalSingleKeyApprove(t *testing.T) {
	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_req_y",
		Type:                      "approval_request",
		ChallengeID:               "chl_01HZX00000000000000000000Y",
		TurnID:                    "turn_approval_y",
		StepID:                    "step_1",
		StatementFingerprint:      "fp_insert",
		StatementSQL:              "INSERT INTO tbl VALUES (1);",
		RiskClass:                 "broad_write",
		Targets:                   []string{"tbl"},
		RequiresTypedConfirmation: false,
		VerificationPlan:          "Verify insert",
	}

	appState := NewApprovalState(req)
	res, _ := appState.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	if res == nil {
		t.Fatal("expected approval result upon pressing y")
	}
	if !res.Approved {
		t.Fatal("expected Approved=true upon pressing y")
	}
}

func TestApprovalSingleKeyDoesNotApproveDestructive(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_approval_2"

	expToken := "DROP customers"
	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_req_2",
		Type:                      "approval_request",
		ChallengeID:               "chl_01HZX000000000000000000002",
		TurnID:                    "turn_approval_2",
		StepID:                    "step_1",
		StatementFingerprint:      "fp_drop",
		StatementSQL:              "DROP TABLE customers;",
		RiskClass:                 "destructive",
		Targets:                   []string{"customers"},
		RequiresTypedConfirmation: true,
		ExpectedConfirmationText:  &expToken,
		VerificationPlan:          "Verify table dropped",
	}

	updatedM, _ := m.Update(CoreFrameMsg{Frame: req})
	model := updatedM.(Model)

	// User presses 'y' - in non-destructive apps this might approve, but here it must NOT approve!
	afterYM, cmd := model.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	if cmd != nil {
		// Only textinput blink/update cmd allowed, not a send frame cmd
		_ = cmd()
	}

	sent := mockSess.SentFrames()
	if len(sent) > 0 {
		t.Fatal("single key 'y' must NOT approve destructive action (D-168, D-100)")
	}

	modelAfterY := afterYM.(Model)
	if modelAfterY.PendingApproval == nil {
		t.Fatal("expected approval challenge still pending after single key 'y'")
	}
}

func TestApprovalTypedConfirmationMismatchFails(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_approval_3"

	expToken := "DROP customers"
	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_req_3",
		Type:                      "approval_request",
		ChallengeID:               "chl_01HZX000000000000000000003",
		TurnID:                    "turn_approval_3",
		StepID:                    "step_1",
		StatementFingerprint:      "fp_drop",
		StatementSQL:              "DROP TABLE customers;",
		RiskClass:                 "destructive",
		Targets:                   []string{"customers"},
		RequiresTypedConfirmation: true,
		ExpectedConfirmationText:  &expToken,
		VerificationPlan:          "Verify table dropped",
	}

	updatedM, _ := m.Update(CoreFrameMsg{Frame: req})
	model := updatedM.(Model)

	// Switch choice to "approve"
	model.PendingApproval.Choice = "approve"

	// Type wrong token into input
	model.PendingApproval.TypedInput.SetValue("wrong_token")

	// Press Enter
	afterEnterM, _ := model.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	modelAfterEnter := afterEnterM.(Model)

	// Sent frames must still be 0
	if len(mockSess.SentFrames()) > 0 {
		t.Fatal("approval must not be dispatched when typed confirmation does not match")
	}

	if modelAfterEnter.PendingApproval.ErrorMessage == "" {
		t.Fatal("expected error message explaining confirmation mismatch")
	}
	if !strings.Contains(modelAfterEnter.PendingApproval.ErrorMessage, "DROP customers") {
		t.Fatalf("expected error message to mention expected token, got: %s", modelAfterEnter.PendingApproval.ErrorMessage)
	}
}

func TestApprovalTypedConfirmationExactMatchSuccess(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_approval_4"

	expToken := "DROP Chain"
	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_req_4",
		Type:                      "approval_request",
		ChallengeID:               "chl_01HZX000000000000000000004",
		TurnID:                    "turn_approval_4",
		StepID:                    "step_1",
		StatementFingerprint:      "fp_drop",
		StatementSQL:              "DROP TABLE customers;",
		RiskClass:                 "destructive",
		Targets:                   []string{"customers"},
		RequiresTypedConfirmation: true,
		ExpectedConfirmationText:  &expToken,
		VerificationPlan:          "Verify table dropped",
	}

	updatedM, _ := m.Update(CoreFrameMsg{Frame: req})
	model := updatedM.(Model)

	for _, char := range expToken {
		updated, _ := model.Update(tea.KeyPressMsg{Code: char, Text: string(char)})
		model = updated.(Model)
		if model.PendingApproval == nil {
			t.Fatalf("typing %q unexpectedly dismissed the approval", char)
		}
	}

	// User switches choice to "approve"
	model.PendingApproval.Choice = "approve"

	// Press Enter to confirm approval
	_, cmd := model.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if cmd == nil {
		t.Fatal("expected approval response cmd upon exact confirmation match")
	}

	_ = cmd()
	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}

	resp := sent[0].(*protocol.ApprovalResponseFrame)
	if !resp.Approved {
		t.Fatal("expected approval response to be Approved=true")
	}
	if resp.ChallengeID != "chl_01HZX000000000000000000004" {
		t.Fatalf("expected challenge ID chl_01HZX000000000000000000004, got %s", resp.ChallengeID)
	}
	if resp.TypedConfirmation == nil || *resp.TypedConfirmation != expToken {
		t.Fatalf("expected typed confirmation %q, got %v", expToken, resp.TypedConfirmation)
	}
}

func TestApprovalEscDenialShortcut(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_approval_5"

	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:        protocol.ProtocolVersion,
		FrameID:              "frm_req_5",
		Type:                 "approval_request",
		ChallengeID:          "chl_01HZX000000000000000000005",
		TurnID:               "turn_approval_5",
		StepID:               "step_1",
		StatementFingerprint: "fp_update",
		StatementSQL:         "UPDATE config SET value = 1;",
		RiskClass:            "data_mutation",
		Targets:              []string{"config"},
		VerificationPlan:     "Verify row updated",
	}

	updatedM, _ := m.Update(CoreFrameMsg{Frame: req})
	model := updatedM.(Model)

	// Press Esc to deny
	_, cmd := model.Update(tea.KeyPressMsg{Code: tea.KeyEsc})
	if cmd == nil {
		t.Fatal("expected cmd on Esc denial")
	}

	_ = cmd()
	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	resp := sent[0].(*protocol.ApprovalResponseFrame)
	if resp.Approved {
		t.Fatal("expected Approved=false on Esc denial")
	}
}

func TestApprovalDialogGoldenAesthetic(t *testing.T) {
	expToken := "DELETE FROM audit_log"
	req := &protocol.ApprovalRequestFrame{
		SchemaVersion:             protocol.ProtocolVersion,
		FrameID:                   "frm_req_6",
		Type:                      "approval_request",
		ChallengeID:               "chl_golden",
		TurnID:                    "turn_golden",
		StepID:                    "step_1",
		StatementFingerprint:      "fp_delete",
		StatementSQL:              "DELETE FROM audit_log WHERE timestamp < 1000;",
		RiskClass:                 "destructive",
		Targets:                   []string{"audit_log"},
		RequiresTypedConfirmation: true,
		ExpectedConfirmationText:  &expToken,
		VerificationPlan:          "Check row count in audit_log",
	}

	appState := NewApprovalState(req)
	rendered := appState.Render(80)

	if !strings.Contains(rendered, "[APPROVAL REQUIRED - HUMAN OPERATOR GATE]") {
		t.Fatalf("missing approval title banner in rendered dialog:\n%s", rendered)
	}
	if !strings.Contains(rendered, "Action:    DELETE FROM audit_log WHERE timestamp < 1000;") {
		t.Fatalf("missing action SQL in dialog:\n%s", rendered)
	}
	if !strings.Contains(rendered, "Risk:      DESTRUCTIVE") {
		t.Fatalf("missing risk class in dialog:\n%s", rendered)
	}
	if !strings.Contains(rendered, ">> [ DENY ] <<") {
		t.Fatalf("expected DENY button to be focused by default:\n%s", rendered)
	}

	assertRestrainedAesthetic(t, "approval_dialog", rendered)
}
