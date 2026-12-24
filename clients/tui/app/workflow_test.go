package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestConnectionChangeClearsOldResultsAndKeepsDraft(t *testing.T) {
	m := New(session.NewMockSession())
	m.ConnectionID, m.DatabaseName = "previous", "old_database"
	m.Stage, m.Focus = StageWorkstation, FocusInspector
	m.LastSQL = "SELECT private_value"
	m.LastPrompt = "old request"
	m.Cards = []Card{{Type: CardTable, Columns: []string{"private_value"}, Rows: [][]string{{"old row"}}}}
	m.Grid = NewGridModel(m.Cards[0].Columns, m.Cards[0].Rows, "plan")
	m.Input.SetValue("draft")
	m.handleCoreFrame(&protocol.StatusFrame{ConnectionID: "current", DatabaseName: "next_database", Mode: "plan"})
	if m.Stage != StageHome || m.Focus != FocusInput || m.Grid.TotalRows() != 0 ||
		len(m.Cards) != 0 || m.findLatestSQLCode() != "" || m.Input.Value() != "draft" {
		t.Fatal("connection switch kept old workspace data or lost the editor draft")
	}
}

// TestTabPlanBuildToggle verifies that pressing Tab toggles workflow mode between
// "plan" and "build" and dispatches a CommandFrame to the core while staying on StageHome (D-115, HOMESCREEN.md §5.1).
func TestTabPlanBuildToggle(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.Mode = "plan"

	// 1. Press Tab: toggles from "plan" to "build" while remaining on StageHome
	newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyTab})
	m = newM.(Model)
	if m.Mode != "build" {
		t.Fatalf("expected Mode='build', got %q", m.Mode)
	}
	if m.Stage != StageHome {
		t.Fatalf("expected StageHome preserved on Tab toggle, got %v", m.Stage)
	}
	if cmd == nil {
		t.Fatal("expected cmd to send command frame upon Tab")
	}
	_ = cmd()

	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	cmdFrame, ok := sent[0].(*protocol.CommandFrame)
	if !ok {
		t.Fatalf("expected *protocol.CommandFrame, got %T", sent[0])
	}
	if cmdFrame.CommandLine != "/mode build" {
		t.Fatalf("expected command '/mode build', got %q", cmdFrame.CommandLine)
	}

	// 2. Press Tab again: toggles from "build" back to "plan"
	newM, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyTab})
	m = newM.(Model)
	if m.Mode != "plan" {
		t.Fatalf("expected Mode='plan', got %q", m.Mode)
	}
	if cmd == nil {
		t.Fatal("expected cmd to send command frame upon second Tab")
	}
	_ = cmd()

	sent = mockSess.SentFrames()
	if len(sent) != 2 {
		t.Fatalf("expected 2 sent frames, got %d", len(sent))
	}
	cmdFrame2 := sent[1].(*protocol.CommandFrame)
	if cmdFrame2.CommandLine != "/mode plan" {
		t.Fatalf("expected command '/mode plan', got %q", cmdFrame2.CommandLine)
	}
}

// TestTwoAxisStatusLineReflection verifies that status updates from the core
// immediately reflect both workflow and safety axes in the UI (D-115, Packet 10.11).
func TestTwoAxisStatusLineReflection(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.Width = 100

	// Core sends status update with custom mode and access level
	m.handleCoreFrame(&protocol.StatusFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_status_axis",
		Type:          "status",
		Mode:          "build",
		AccessLevel:   "unrestricted",
		ConnectionID:  "con_01HZX000000000000000000001",
		DatabaseName:  "production_replica",
		ActiveModel:   "stepfun-ai/step-5-preview",
	})

	if m.Mode != "build" {
		t.Errorf("expected Mode='build', got %q", m.Mode)
	}
	if m.AccessLevel != "unrestricted" {
		t.Errorf("expected AccessLevel='unrestricted', got %q", m.AccessLevel)
	}

	view := m.View().Content
	if !strings.Contains(view, "Build") || !strings.Contains(view, "stepfun-ai/step-5-preview") || !strings.Contains(view, "unrestricted") || !strings.Contains(view, "production_replica") {
		t.Errorf("view did not reflect two-axis state (Build mode, model, db, access):\n%s", view)
	}
}

// TestSourceDiffViewForReplacedCode verifies that code replacement events
// generate a CardSourceDiff with clear before/after diff views (Packet 10.11).
func TestSourceDiffViewForReplacedCode(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected

	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_diff_1",
		Type:          "event",
		EventType:     "source_diff",
		Payload: map[string]any{
			"object_name": "fn_calculate_discount",
			"deletions":   []any{"-  RETURN total * 0.10;"},
			"additions":   []any{"+  RETURN total * 0.15;"},
		},
	})

	if len(m.Cards) != 1 {
		t.Fatalf("expected 1 card, got %d", len(m.Cards))
	}
	c := m.Cards[0]
	if c.Type != CardSourceDiff {
		t.Fatalf("expected CardSourceDiff, got %v", c.Type)
	}
	if !strings.Contains(c.Header, "fn_calculate_discount") {
		t.Fatalf("expected object name in header, got %q", c.Header)
	}

	view := m.View().Content
	if !strings.Contains(view, "-  RETURN total * 0.10;") || !strings.Contains(view, "+  RETURN total * 0.15;") {
		t.Errorf("view missing source diff lines:\n%s", view)
	}
}

// TestUndoAvailabilityOnApprovals verifies that rollback/undo feasibility is explicitly
// communicated on approval dialogs (Packet 10.11).
func TestUndoAvailabilityOnApprovals(t *testing.T) {
	reqAvailable := &protocol.ApprovalRequestFrame{
		SchemaVersion:        protocol.ProtocolVersion,
		FrameID:              "frm_app_undo_1",
		Type:                 "approval_request",
		ChallengeID:          "chl_undo_1",
		TurnID:               "turn_1",
		StepID:               "step_1",
		StatementFingerprint: "fp_update",
		StatementSQL:         "UPDATE inventory SET qty = 5 WHERE item_id = 42;",
		RiskClass:            "data_mutation",
		Targets:              []string{"inventory"},
		UndoAvailable:        true,
		VerificationPlan:     "Check inventory count",
	}
	stateAvail := NewApprovalState(reqAvailable)
	renderedAvail := stateAvail.Render(80)
	if !strings.Contains(renderedAvail, "Undo / Rollback:") || !strings.Contains(renderedAvail, "Available (transactional rollback)") {
		t.Errorf("missing available rollback line in:\n%s", renderedAvail)
	}

	reason := "DDL statements commit implicitly in SQLite/MySQL"
	reqUnavailable := &protocol.ApprovalRequestFrame{
		SchemaVersion:        protocol.ProtocolVersion,
		FrameID:              "frm_app_undo_2",
		Type:                 "approval_request",
		ChallengeID:          "chl_undo_2",
		TurnID:               "turn_2",
		StepID:               "step_2",
		StatementFingerprint: "fp_truncate",
		StatementSQL:         "TRUNCATE TABLE staging_events;",
		RiskClass:            "destructive",
		Targets:              []string{"staging_events"},
		UndoAvailable:        false,
		UndoReason:           &reason,
		VerificationPlan:     "Verify table is empty",
	}
	stateUnavail := NewApprovalState(reqUnavailable)
	renderedUnavail := stateUnavail.Render(80)
	if !strings.Contains(renderedUnavail, "UNAVAILABLE (DDL statements commit implicitly in SQLite/MySQL)") {
		t.Errorf("missing unavailable rollback reason in:\n%s", renderedUnavail)
	}
}

// TestSlashCommandsForwardedWithZeroClientLogic verifies that Phase 19 and D-128
// slash commands are forwarded verbatim as CommandFrames with zero local business logic (Packet 10.11).
func TestSlashCommandsForwardedWithZeroClientLogic(t *testing.T) {
	commands := []string{
		"/plan index optimization",
		"/undo",
		"/report execution_summary",
		"/describe users",
		"/tables",
		"/triggers orders",
		"/routines",
		"/sequences",
		"/source calculate_total",
		"/errors",
		"/more",
		"/prev",
		"/explain SELECT * FROM users;",
	}

	for _, cmdStr := range commands {
		mockSess := session.NewMockSession()
		m := New(mockSess)
		m.State = StateConnected
		m.Input.SetValue(cmdStr)

		newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
		_ = newM
		if cmd == nil {
			t.Fatalf("expected cmd for slash command %q", cmdStr)
		}
		_ = cmd()

		sent := mockSess.SentFrames()
		if len(sent) != 1 {
			t.Fatalf("expected 1 sent frame for %q, got %d", cmdStr, len(sent))
		}
		cmdFrame, ok := sent[0].(*protocol.CommandFrame)
		if !ok {
			t.Fatalf("expected CommandFrame for %q, got %T", cmdStr, sent[0])
		}
		if cmdFrame.CommandLine != cmdStr {
			t.Fatalf("expected CommandLine=%q, got %q", cmdStr, cmdFrame.CommandLine)
		}
	}
}

// TestExportCommandOpensDialogAndForwardsQuery verifies that bare /export opens
// the query popup dialog while inline /export forwards as a CommandFrame.
func TestExportCommandOpensDialogAndForwardsQuery(t *testing.T) {
	for _, bareCmd := range []string{"/export", "export", "/to_csv", "to_csv"} {
		mockSess := session.NewMockSession()
		m := New(mockSess)
		m.State = StateConnected
		m.Input.SetValue(bareCmd)

		newM, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
		m = newM.(Model)
		if m.ActiveExportDialog == nil {
			t.Fatalf("expected ActiveExportDialog opened for %q", bareCmd)
		}
	}

	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	cmdStr := "/export payees.csv SELECT * FROM payees;"
	m.Input.SetValue(cmdStr)

	newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	_ = newM
	if cmd == nil {
		t.Fatalf("expected cmd for inline export %q", cmdStr)
	}
	_ = cmd()

	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame for inline export, got %d", len(sent))
	}
	cmdFrame, ok := sent[0].(*protocol.CommandFrame)
	if !ok || cmdFrame.CommandLine != cmdStr {
		t.Fatalf("expected CommandFrame for %q, got %+v", cmdStr, sent[0])
	}
}

// TestExitCommandQuitsOnlyClient verifies that 'exit' or '/exit' quits the client
// cleanly without dispatching frames to the core (Packet 10.13(g)).
func TestExitCommandQuitsOnlyClient(t *testing.T) {
	for _, exitInput := range []string{"exit", "/exit", "quit", "/quit"} {
		mockSess := session.NewMockSession()
		m := New(mockSess)
		m.State = StateConnected
		m.Input.SetValue(exitInput)

		newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
		m = newM.(Model)
		if !m.Done {
			t.Fatalf("expected Done=true after typing %q", exitInput)
		}
		if cmd == nil {
			t.Fatalf("expected tea.Quit command after typing %q", exitInput)
		}
		if len(mockSess.SentFrames()) != 0 {
			t.Fatalf("exit command should never be sent to core, got frames: %v", mockSess.SentFrames())
		}
	}
}

func TestQuitAfterCoreDisconnect(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.InFlightTurn = true
	updated, _ := m.Update(CoreDisconnectedMsg{})
	m = updated.(Model)
	m.Input.SetValue("/quit")

	updated, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if !updated.(Model).Done || cmd == nil {
		t.Fatal("expected /quit to exit after the core disconnected")
	}
	if _, ok := cmd().(tea.QuitMsg); !ok {
		t.Fatal("expected a local quit command")
	}
	if len(mockSess.SentFrames()) != 0 {
		t.Fatal("/quit must not send a frame to the disconnected core")
	}
}

func TestBrowseResultsFromOneTurn(t *testing.T) {
	m := New(session.NewMockSession())
	result := func(turn, sql string, rows []any) {
		m.processEventFrame(&protocol.EventFrame{
			EventType: "query_result",
			Payload: map[string]any{
				"turn_id": turn, "sql": sql, "columns": []any{"name"}, "rows": rows,
			},
		})
	}
	result("previous", "SELECT name FROM old_table", []any{[]any{"Previous result"}})
	result("current", "SELECT name FROM restaurants", []any{[]any{"The Golden Fork"}})
	result("current", "SELECT name FROM menu_items", nil)

	view := m.RenderWorkstation(120, 40)
	if !strings.Contains(view, "Results 2/2") || !strings.Contains(view, "menu_items") {
		t.Fatalf("expected the last result and its position:\n%s", view)
	}
	updated, _ := m.Update(tea.KeyPressMsg{Code: '[', Text: "["})
	m = updated.(Model)
	view = m.RenderWorkstation(120, 40)
	if !strings.Contains(view, "Results 1/2") || !strings.Contains(view, "The Golden Fork") || !strings.Contains(view, "restaurants") {
		t.Fatalf("expected the earlier result and its SQL:\n%s", view)
	}
	if sql := m.getLastSelectQuery(); sql != "SELECT name FROM restaurants" {
		t.Fatalf("export SQL = %q", sql)
	}
	updated, _ = m.Update(tea.KeyPressMsg{Code: '[', Text: "["})
	m = updated.(Model)
	if view = m.RenderWorkstation(120, 40); !strings.Contains(view, "The Golden Fork") || strings.Contains(view, "Previous result") {
		t.Fatalf("expected navigation to stay in the current turn:\n%s", view)
	}
	updated, _ = m.Update(tea.KeyPressMsg{Code: ']', Text: "]"})
	m = updated.(Model)
	if view = m.RenderWorkstation(120, 40); !strings.Contains(view, "Results 2/2") || !strings.Contains(view, "0 rows returned") {
		t.Fatalf("expected navigation back to the empty result:\n%s", view)
	}
}
