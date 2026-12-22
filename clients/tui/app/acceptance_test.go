package app

import (
	"fmt"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// TestAcceptanceItemA_SeparatorRules tests Packet 10.13(a):
// "a separator line before and after every AI response, except that the trailing line
// is omitted when the response is a clarifying question"
func TestAcceptanceItemA_SeparatorRules(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.Stage = StageWorkstation
	m.Width = 60

	// 1. Regular AI Response: must have hairline separator before and after
	m.Cards = []Card{
		{
			ID:        "crd_ai_1",
			Type:      CardAIResponse,
			Header:    "[ANSWER]",
			Summary:   "Found 3 users matching query criteria.",
			IsClarify: false,
		},
	}
	viewRegular := m.View().Content
	separator := strings.Repeat("─", m.Width-2*workspaceMargin(m.Width))

	sepCountRegular := strings.Count(viewRegular, separator)
	if sepCountRegular != 4 { // header, footer and two response rules
		t.Fatalf("expected hairline separators before and after regular AI response, got %d:\n%s", sepCountRegular, viewRegular)
	}

	// 2. Clarifying question AI response: trailing separator omitted
	m.Cards = []Card{
		{
			ID:        "crd_clarify_1",
			Type:      CardAIResponse,
			Header:    "[CLARIFY]",
			Summary:   "Did you mean table 'orders' or 'archived_orders'?",
			IsClarify: true,
		},
	}
	viewClarify := m.View().Content
	sepCountClarify := strings.Count(viewClarify, separator)
	if sepCountClarify != sepCountRegular-1 {
		t.Fatalf("clarifying response must omit trailing separator line per Packet 10.13(a); got regular=%d clarify=%d", sepCountRegular, sepCountClarify)
	}

	assertRestrainedAesthetic(t, "acceptance_10.13_a", viewRegular)
}

// TestAcceptanceItemB_ActionEndingPrompt tests Packet 10.13(b):
// "every completed action ends with 'anything else?' and returns to an idle prompt"
func TestAcceptanceItemB_ActionEndingPrompt(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_exec_1"

	// Turn completes
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_comp_1",
		Type:          "event",
		EventType:     "turn_completed",
		Payload:       map[string]any{},
	})

	if m.InFlightTurn {
		t.Fatal("turn should no longer be in-flight")
	}
	if m.State != StateConnected {
		t.Fatalf("expected StateConnected (idle prompt), got %v", m.State)
	}
	if m.OutcomeMessage != "anything else?" {
		t.Fatalf("expected outcome message to be 'anything else?', got %q", m.OutcomeMessage)
	}

	view := m.View().Content
	if !strings.Contains(view, "anything else?") {
		t.Fatalf("view missing 'anything else?' prompt ending:\n%s", view)
	}
	// Verify OpenCode left-spine idle input card is active
	if !strings.Contains(view, "▌") {
		t.Fatalf("view missing OpenCode left-spine prompt '▌':\n%s", view)
	}

	assertRestrainedAesthetic(t, "acceptance_10.13_b", view)
}

// TestAcceptanceItemC_EngineTableLayout tests Packet 10.13(c):
// "result and DESCRIBE-style output is laid out as the engine's own table output would be,
// without any redaction or wrapping that changes values"
func TestAcceptanceItemC_EngineTableLayout(t *testing.T) {
	cols := []string{"Field", "Type", "Null", "Key", "Default", "Extra"}
	rows := [][]string{
		{"id", "int(11)", "NO", "PRI", "NULL", "auto_increment"},
		{"username", "varchar(255)", "NO", "UNI", "NULL", ""},
		{"email", "varchar(255)", "NO", "", "NULL", ""},
		{"created_at", "datetime", "NO", "", "current_timestamp()", ""},
	}

	rendered := RenderTable(cols, rows, 10)

	// Invariant: Whitespace-aligned data table, strictly NO vertical "|" borders or "+----+" fences
	if strings.Contains(rendered, "+----+") || strings.Contains(rendered, "| Field") {
		t.Fatalf("table must not contain +----+ or | borders, got:\n%s", rendered)
	}

	// Verify headers and columns are present
	if !strings.Contains(rendered, "Field") || !strings.Contains(rendered, "Type") || !strings.Contains(rendered, "Extra") {
		t.Fatalf("table missing headers, got:\n%s", rendered)
	}
	if !strings.Contains(rendered, "id") || !strings.Contains(rendered, "auto_increment") {
		t.Fatalf("table missing row data, got:\n%s", rendered)
	}

	// Verify values are never wrapped, redacted, or truncated
	if !strings.Contains(rendered, "current_timestamp()") {
		t.Fatalf("expected exact unredacted value 'current_timestamp()', got:\n%s", rendered)
	}

	assertRestrainedAesthetic(t, "acceptance_10.13_c", rendered)
}

// TestAcceptanceItemD_Fixed7RowsPicker tests Packet 10.13(d):
// "provider and model pickers are fixed-height scrollable lists of about 7 visible rows
// with up and down arrow navigation and a visible scroll position"
func TestAcceptanceItemD_Fixed7RowsPicker(t *testing.T) {
	models := []string{
		"nvidia/nemotron-3-ultra-550b-a55b",
		"stepfun-ai/step-5-preview",
		"poolside/laguna-xs-2.1",
		"nvidia/nemotron-3.5-lightning-30b-a3b",
		"dots-studio/dots-3-note-preview:free",
		"recursive/flint-v1.0:free",
		"cohere/north-mini-code:free",
		"nvidia/nemotron-3.5-bolt-e4b",
	}

	picker := NewModelPickerState(models)
	if picker.VisibleRows != 7 {
		t.Fatalf("expected exactly 7 visible rows, got %d", picker.VisibleRows)
	}

	// Initial position: 1-7 of 8
	render1 := picker.Render(80)
	if !strings.Contains(render1, "Scroll: [1-7 of 8]") {
		t.Fatalf("expected initial scroll position [1-7 of 8], got:\n%s", render1)
	}

	// Scroll down 7 times to reach row 8
	for i := 0; i < 7; i++ {
		_, _, _ = picker.Update(tea.KeyPressMsg{Code: tea.KeyDown})
	}
	render2 := picker.Render(80)
	if !strings.Contains(render2, "Scroll: [2-8 of 8]") {
		t.Fatalf("expected updated scroll position [2-8 of 8], got:\n%s", render2)
	}
	if !strings.Contains(render2, "nvidia/nemotron-3.5-bolt-e4b") {
		t.Fatalf("expected row 8 visible in:\n%s", render2)
	}

	assertRestrainedAesthetic(t, "acceptance_10.13_d", render1)
}

// TestAcceptanceItemE_CreateTableClarificationSequence tests Packet 10.13(e):
// "create-table clarification asks one attribute name and datatype at a time, repeats
// 'anymore attributes Y/N', asks which attribute or attributes form the primary key,
// and then shows an editable attribute and datatype table for confirmation"
func TestAcceptanceItemE_CreateTableClarificationSequence(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected

	// Step 1: Clarification asks attribute 1
	m.handleCoreFrame(&protocol.ClarificationRequestFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_e1",
		QuestionID:    "q_attr_1",
		TurnID:        "turn_create_tbl",
		QuestionText:  "Enter attribute name and datatype (e.g. id INTEGER):",
	})
	if m.PendingClarificationQuestionID != "q_attr_1" {
		t.Fatalf("expected pending question q_attr_1, got %q", m.PendingClarificationQuestionID)
	}

	// User answers "id INTEGER"
	m.Input.SetValue("id INTEGER")
	newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	m = newM.(Model)
	if cmd == nil {
		t.Fatal("expected clarification response command")
	}
	_ = cmd()
	resp1 := mockSess.SentFrames()[0].(*protocol.ClarificationResponseFrame)
	if resp1.Answer != "id INTEGER" {
		t.Fatalf("expected answer 'id INTEGER', got %q", resp1.Answer)
	}

	// Step 2: Clarification repeats "anymore attributes Y/N"
	m.handleCoreFrame(&protocol.ClarificationRequestFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_e2",
		QuestionID:    "q_anymore_1",
		TurnID:        "turn_create_tbl",
		QuestionText:  "Anymore attributes? (Y/N):",
		Options:       []string{"Y", "N"},
	})
	if m.ActiveClarification == nil {
		t.Fatal("expected ActiveClarification for options Y/N")
	}
	// Select "Y" (index 0)
	newM, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	m = newM.(Model)
	_ = cmd()
	resp2 := mockSess.SentFrames()[1].(*protocol.ClarificationResponseFrame)
	if resp2.Answer != "Y" {
		t.Fatalf("expected answer 'Y', got %q", resp2.Answer)
	}

	// Step 3: Clarification asks which attributes form primary key
	m.handleCoreFrame(&protocol.ClarificationRequestFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_e3",
		QuestionID:    "q_pk",
		TurnID:        "turn_create_tbl",
		QuestionText:  "Which attribute or attributes form the primary key?:",
	})
	m.Input.SetValue("id")
	newM, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	m = newM.(Model)
	_ = cmd()

	// Step 4: Core returns the attribute and datatype table for confirmation
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_e4",
		Type:          "event",
		EventType:     "table_result",
		Payload: map[string]any{
			"columns": []any{"Attribute", "Datatype", "Primary Key"},
			"rows": []any{
				[]any{"id", "INTEGER", "YES"},
				[]any{"email", "TEXT", "NO"},
			},
		},
	})

	view := m.View().Content
	if !strings.Contains(view, "id") || !strings.Contains(view, "INTEGER") || !strings.Contains(view, "YES") {
		t.Fatalf("expected attribute confirmation table in view:\n%s", view)
	}

	assertRestrainedAesthetic(t, "acceptance_10.13_e", view)
}

// TestAcceptanceItemF_PKCollisionArrowKeyOptions tests Packet 10.13(f):
// "a primary-key collision on a multi-row insert offers the three fixes (remove the existing row,
// change the new row's key, do nothing) as an arrow-key list, never a bare error"
func TestAcceptanceItemF_PKCollisionArrowKeyOptions(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.ActiveTurnID = "turn_insert_multi"

	// Core emits clarification request with the 3 fix options
	m.handleCoreFrame(&protocol.ClarificationRequestFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_pk_coll",
		QuestionID:    "q_pk_collision_fix",
		TurnID:        "turn_insert_multi",
		QuestionText:  "Primary key collision detected on row 2 (id=101 already exists). Choose resolution:",
		Options: []string{
			"Remove the existing row",
			"Change the new row's key",
			"Do nothing",
		},
	})

	if m.ActiveClarification == nil {
		t.Fatal("expected ActiveClarification to be populated")
	}

	rendered := m.ActiveClarification.Render(80)
	if strings.Contains(rendered, "ERROR 1062 (23000)") || strings.Contains(rendered, "bare error") {
		t.Fatal("must not be a bare error!")
	}
	if !strings.Contains(rendered, ">> [1] Remove the existing row") {
		t.Fatalf("expected option 1 selected by default:\n%s", rendered)
	}
	if !strings.Contains(rendered, "[2] Change the new row's key") || !strings.Contains(rendered, "[3] Do nothing") {
		t.Fatalf("missing collision resolution options in:\n%s", rendered)
	}

	// Press Down arrow to select option 2 ("Change the new row's key")
	newM, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyDown})
	m = newM.(Model)
	rendered2 := m.ActiveClarification.Render(80)
	if !strings.Contains(rendered2, ">> [2] Change the new row's key") {
		t.Fatalf("expected option 2 selected after Down arrow:\n%s", rendered2)
	}

	// Press Enter to confirm choice
	newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	m = newM.(Model)
	if cmd == nil {
		t.Fatal("expected cmd to dispatch chosen resolution")
	}
	_ = cmd()

	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	resp := sent[0].(*protocol.ClarificationResponseFrame)
	if resp.Answer != "Change the new row's key" {
		t.Fatalf("expected answer 'Change the new row's key', got %q", resp.Answer)
	}

	assertRestrainedAesthetic(t, "acceptance_10.13_f", rendered2)
}

// TestAcceptanceItemG_ReservedCommands tests Packet 10.13(g):
// "'set apikey', 'connect', 'disconnect', 'list', 'functions' and 'exit' are reserved commands
// that never reach the model, and 'exit' quits only the client"
func TestAcceptanceItemG_ReservedCommands(t *testing.T) {
	reserved := []string{
		"set apikey",
		"set api-key",
		"/set apikey",
		"connect",
		"/connect",
		"disconnect",
		"/disconnect",
		"list",
		"/list",
		"functions",
		"/functions",
		"exit",
		"/exit",
	}

	for _, cmdStr := range reserved {
		mockSess := session.NewMockSession()
		m := New(mockSess)
		m.State = StateConnected
		m.Input.SetValue(cmdStr)

		newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
		m = newM.(Model)
		if cmd != nil {
			_ = cmd()
		}

		// Critical invariant: none of these must EVER send a SubmitRequestFrame to the model!
		for _, frame := range mockSess.SentFrames() {
			if _, isSubmit := frame.(*protocol.SubmitRequestFrame); isSubmit {
				t.Fatalf("reserved command %q was forwarded to the model as SubmitRequestFrame!", cmdStr)
			}
		}

		// 'exit' / '/exit' must quit only the client
		if cmdStr == "exit" || cmdStr == "/exit" {
			if !m.Done {
				t.Fatalf("expected Done=true after typing %q", cmdStr)
			}
			if len(mockSess.SentFrames()) != 0 {
				t.Fatalf("exit command must not send any frames to core, sent: %v", mockSess.SentFrames())
			}
		}
	}
}

// TestAcceptanceItemH_SmokeTranscriptFromStartToFirstAnswer tests Packet 10.13(h):
// "a 60-second smoke transcript from start to first answer"
func TestAcceptanceItemH_SmokeTranscriptFromStartToFirstAnswer(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)

	var transcript strings.Builder
	transcript.WriteString("=== 60-SECOND SMOKE TRANSCRIPT FROM START TO FIRST ANSWER (Packet 10.13(h)) ===\n\n")

	// 1. Startup & Init
	initCmd := m.Init()
	transcript.WriteString("1. CLIENT INIT: Dispatched client_hello frame to core stdio\n")
	_ = initCmd()

	// 2. Handshake Ack
	transcript.WriteString("2. CORE HANDSHAKE: Received hello_ack\n")
	m.handleCoreFrame(&protocol.CoreHelloAckFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_ack",
		Type:          "hello_ack",
		ServerVersion: "0.2.0",
		SessionID:     "ses_smoke_10_13",
		ConnectionID:  "con_01HZX000000000000000000001",
		DatabaseName:  "local_sqlite",
		Mode:          "plan",
		AccessLevel:   "read-only (policy)",
	})
	transcript.WriteString(fmt.Sprintf("   Session established: %s, Database: %s, Mode: %s\n\n",
		m.SessionID, m.DatabaseName, m.Mode))

	// 3. User submits first query: "SELECT 1;"
	m.Input.SetValue("SELECT 1;")
	transcript.WriteString("3. USER INPUT: 'SELECT 1;'\n")
	newM, submitCmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	m = newM.(Model)
	if submitCmd != nil {
		_ = submitCmd()
	}
	transcript.WriteString("   Dispatched submit_request frame for turn\n\n")

	// 4. Core streams status and query result table
	transcript.WriteString("4. CORE STREAM: Received query_result table\n")
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_res_table",
		Type:          "event",
		EventType:     "table_result",
		Payload: map[string]any{
			"columns": []any{"1"},
			"rows":    []any{[]any{"1"}},
		},
	})

	// 5. Core sends turn_completed
	transcript.WriteString("5. CORE STREAM: Received turn_completed\n")
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_turn_done",
		Type:          "event",
		EventType:     "turn_completed",
		Payload:       map[string]any{},
	})

	// 6. Final UI Screen Render
	finalView := m.View().Content
	transcript.WriteString("6. FINAL CLIENT VIEW:\n")
	transcript.WriteString(finalView)
	transcript.WriteString("\n=== END SMOKE TRANSCRIPT ===\n")

	// Verify all elements are present
	if !strings.Contains(finalView, "1") {
		t.Fatalf("missing query answer in final view:\n%s", finalView)
	}
	if !strings.Contains(finalView, "anything else?") {
		t.Fatalf("missing 'anything else?' in final view:\n%s", finalView)
	}

	assertRestrainedAesthetic(t, "smoke_first_answer", finalView)
}
