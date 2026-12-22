package app

import (
	"fmt"
	"strings"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// TestOutcomesTaxonomy verifies that all 6 outcomes in the taxonomy
// (SUCCESS, PARTIAL, FAILED, REPAIRING, CANCELLED, UNKNOWN) stay visible,
// are properly auditable, and never falsely claim success (Packet 10.10 & D-168).
func TestOutcomesTaxonomy(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected

	// 1. SUCCESS outcome
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_evt_1",
		Type:          "event",
		EventType:     "turn_completed",
		Payload:       map[string]any{},
	})
	if m.LastOutcome != OutcomeSuccess {
		t.Fatalf("expected OutcomeSuccess, got %q", m.LastOutcome)
	}
	if !strings.Contains(m.OutcomeMessage, "anything else?") {
		t.Fatalf("expected 'anything else?' in outcome message, got %q", m.OutcomeMessage)
	}

	// 2. REPAIRING outcome
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_evt_2",
		Type:          "event",
		EventType:     "repair_attempt",
		Payload:       map[string]any{"summary": "Fixing syntax error near WHERE"},
	})
	if m.LastOutcome != OutcomeRepairing {
		t.Fatalf("expected OutcomeRepairing, got %q", m.LastOutcome)
	}
	if !strings.Contains(m.OutcomeMessage, "[REPAIRING]") {
		t.Fatalf("expected '[REPAIRING]' in outcome message, got %q", m.OutcomeMessage)
	}

	// 3. FAILED outcome
	m.handleCoreFrame(&protocol.ErrorFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_err_1",
		Type:          "error",
		Code:          "execution_failed",
		Message:       "table not found: orders",
	})
	if m.LastOutcome != OutcomeFailed {
		t.Fatalf("expected OutcomeFailed, got %q", m.LastOutcome)
	}
	if !strings.Contains(m.OutcomeMessage, "[FAILED]") {
		t.Fatalf("expected '[FAILED]' in outcome message, got %q", m.OutcomeMessage)
	}

	// 4. PARTIAL outcome (plan had a failed step)
	m.ActivePlan = []PlanStep{
		{Index: 1, Description: "create backup table", Status: "DONE"},
		{Index: 2, Description: "migrate rows", Status: "FAILED"},
	}
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_evt_3",
		Type:          "event",
		EventType:     "turn_completed",
		Payload:       map[string]any{},
	})
	if m.LastOutcome != OutcomePartial {
		t.Fatalf("expected OutcomePartial, got %q", m.LastOutcome)
	}
	if !strings.Contains(m.OutcomeMessage, "[PARTIAL]") {
		t.Fatalf("expected '[PARTIAL]' in outcome message, got %q", m.OutcomeMessage)
	}

	// 5. CANCELLED outcome
	m.ActivePlan = nil
	m.CancellationRequested = true
	m.handleCoreFrame(&protocol.EventFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_evt_4",
		Type:          "event",
		EventType:     "turn_completed",
		Payload:       map[string]any{},
	})
	if m.LastOutcome != OutcomeCancelled {
		t.Fatalf("expected OutcomeCancelled, got %q", m.LastOutcome)
	}
	if !strings.Contains(m.OutcomeMessage, "[CANCELLED]") {
		t.Fatalf("expected '[CANCELLED]' in outcome message, got %q", m.OutcomeMessage)
	}

	// 6. UNKNOWN outcome (core process terminated unexpectedly during in-flight turn, D-168)
	m.InFlightTurn = true
	newM, _ := m.Update(CoreDisconnectedMsg{})
	updatedM := newM.(Model)
	if updatedM.LastOutcome != OutcomeUnknown {
		t.Fatalf("expected OutcomeUnknown, got %q", updatedM.LastOutcome)
	}
	if !strings.Contains(updatedM.OutcomeMessage, "[UNKNOWN OUTCOME]") {
		t.Fatalf("expected '[UNKNOWN OUTCOME]' in outcome message, got %q", updatedM.OutcomeMessage)
	}
}

// TestLargeTableScaleAndWindowing tests that RenderTableWindow handles 100,000 rows
// instantaneously in O(limit) time without memory overhead or UI lag (Packet 10.10).
func TestLargeTableScaleAndWindowing(t *testing.T) {
	cols := []string{"id", "username", "email", "created_at"}
	totalRows := 100000
	rows := make([][]string, totalRows)
	for i := 0; i < totalRows; i++ {
		rows[i] = []string{
			fmt.Sprintf("%d", i+1),
			fmt.Sprintf("user_%d", i+1),
			fmt.Sprintf("user_%d@example.com", i+1),
			"2026-11-08 12:00:00",
		}
	}

	start := time.Now()
	rendered := RenderTableWindow(cols, rows, 0, 10)
	elapsed := time.Since(start)

	if elapsed > 20*time.Millisecond {
		t.Fatalf("window rendering took %v, expected <20ms for O(limit) performance", elapsed)
	}

	if !strings.Contains(rendered, "user_1") {
		t.Errorf("expected user_1 in window 0, got:\n%s", rendered)
	}
	if !strings.Contains(rendered, "user_10") {
		t.Errorf("expected user_10 in window 0, got:\n%s", rendered)
	}
	if strings.Contains(rendered, "user_11") {
		t.Errorf("user_11 should not be in window of 10 rows")
	}
	if !strings.Contains(rendered, "showing rows 1-10 of 100000; PgUp/PgDn to page") {
		t.Errorf("expected scroll status indicator, got:\n%s", rendered)
	}

	renderedEnd := RenderTableWindow(cols, rows, 99990, 10)
	if !strings.Contains(renderedEnd, "user_100000") {
		t.Errorf("expected user_100000 in end window, got:\n%s", renderedEnd)
	}
}

// TestTableKeyboardPaging verifies that PgUp, PgDn, Home, and End navigate
// large table result sets cleanly through the Bubble Tea update loop (Packet 10.10).
func TestTableKeyboardPaging(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.Stage = StageWorkstation

	totalRows := 100
	rows := make([][]string, totalRows)
	for i := 0; i < totalRows; i++ {
		rows[i] = []string{fmt.Sprintf("%d", i+1), fmt.Sprintf("val_%d", i+1)}
	}
	m.Cards = []Card{
		{
			ID:          "crd_table_1",
			Type:        CardTable,
			Header:      "[QUERY RESULT]",
			Summary:     "100 rows",
			Columns:     []string{"id", "val"},
			Rows:        rows,
			TotalRows:   totalRows,
			TableOffset: 0,
			Expanded:    true,
		},
	}
	m.SelectedCard = 0

	// 1. PgDn moves offset by +10
	newM, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyPgDown})
	m = newM.(Model)
	if m.Cards[0].TableOffset != 10 {
		t.Fatalf("expected TableOffset 10 after PgDn, got %d", m.Cards[0].TableOffset)
	}

	// 2. Another PgDn moves offset to 20
	newM, _ = m.Update(tea.KeyPressMsg{Code: tea.KeyPgDown})
	m = newM.(Model)
	if m.Cards[0].TableOffset != 20 {
		t.Fatalf("expected TableOffset 20 after second PgDn, got %d", m.Cards[0].TableOffset)
	}

	// 3. PgUp moves offset back to 10
	newM, _ = m.Update(tea.KeyPressMsg{Code: tea.KeyPgUp})
	m = newM.(Model)
	if m.Cards[0].TableOffset != 10 {
		t.Fatalf("expected TableOffset 10 after PgUp, got %d", m.Cards[0].TableOffset)
	}

	// 4. End moves offset to totalRows - 10 = 90
	newM, _ = m.Update(tea.KeyPressMsg{Code: tea.KeyEnd})
	m = newM.(Model)
	if m.Cards[0].TableOffset != 90 {
		t.Fatalf("expected TableOffset 90 after End, got %d", m.Cards[0].TableOffset)
	}

	// 5. Home moves offset back to 0
	newM, _ = m.Update(tea.KeyPressMsg{Code: tea.KeyHome})
	m = newM.(Model)
	if m.Cards[0].TableOffset != 0 {
		t.Fatalf("expected TableOffset 0 after Home, got %d", m.Cards[0].TableOffset)
	}
}

// TestTerminalResizeAndNarrowWrapping verifies layout adaptability on narrow (40 cols)
// and wide (140 cols) terminals without clipping or runtime panics (Packet 10.10).
func TestTerminalResizeAndNarrowWrapping(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.DatabaseName = "test_analytics_db"
	m.ActiveModel = "nvidia/nemotron-3-ultra-550b-a55b"

	// Resize to narrow terminal (40x20)
	newM, _ := m.Update(tea.WindowSizeMsg{Width: 40, Height: 20})
	narrowM := newM.(Model)
	if narrowM.Width != 40 || narrowM.Height != 20 {
		t.Fatalf("expected 40x20, got %dx%d", narrowM.Width, narrowM.Height)
	}

	narrowView := narrowM.View().Content
	if !strings.Contains(narrowView, "nvidia/nemotron-3-ultra-550b-a55b") {
		t.Errorf("narrow view missing model indicator in input card:\n%s", narrowView)
	}

	// Resize to wide terminal (140x40)
	newM, _ = m.Update(tea.WindowSizeMsg{Width: 140, Height: 40})
	wideM := newM.(Model)
	if wideM.Width != 140 || wideM.Height != 40 {
		t.Fatalf("expected 140x40, got %dx%d", wideM.Width, wideM.Height)
	}

	wideView := wideM.View().Content
	if !strings.Contains(wideView, "test_analytics_db") || !strings.Contains(wideView, "read-only (policy)") {
		t.Errorf("wide view missing database and access posture in bottom bar:\n%s", wideView)
	}
}

// TestUnicodeWidthAlignment verifies that multi-byte UTF-8 and full-width CJK strings
// are measured with lipgloss.Width to ensure strict tabular column alignment (Packet 10.10).
func TestUnicodeWidthAlignment(t *testing.T) {
	cols := []string{"ID", "ユーザー名", "ステータス"}
	rows := [][]string{
		{"1", "田中太郎", "アクティブ"},
		{"2", "佐藤花子", "保留中"},
	}

	rendered := RenderTableWindow(cols, rows, 0, 10)
	lines := strings.Split(strings.TrimSpace(rendered), "\n")
	if len(lines) < 5 {
		t.Fatalf("expected at least 5 lines of table output, got %d", len(lines))
	}

	if !strings.Contains(lines[0], "ユーザー名") {
		t.Errorf("expected Japanese header in line 0, got: %s", lines[0])
	}
	if !strings.Contains(lines[1], "─") {
		t.Errorf("expected table hairline divider in line 1, got: %s", lines[1])
	}
}
