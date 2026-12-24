package app

import (
	"errors"
	"strings"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/x/exp/teatest/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestHandshakeAndSessionLifecycle(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)

	// teatest driver
	tm := teatest.NewTestModel(t, m, teatest.WithInitialTermSize(80, 24))

	// Allow Init() command to run
	time.Sleep(50 * time.Millisecond)

	// Verify client sent hello frame
	sent := mockSess.SentFrames()
	if len(sent) == 0 {
		t.Fatal("expected client hello to be sent upon Init()")
	}
	if sent[0].GetType() != "hello" {
		t.Fatalf("expected hello frame, got %s", sent[0].GetType())
	}

	// Emit CoreHelloAckFrame and StatusFrame from core
	ack := &protocol.CoreHelloAckFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_01HZX000000000000000000001",
		Type:          "hello_ack",
		ServerVersion: "0.1.0",
		SessionID:     "ses_01HZX000000000000000000001",
		ConnectionID:  "con_01HZX000000000000000000001",
		DatabaseName:  "unsql_test.db",
		Mode:          "plan",
		AccessLevel:   "read_only",
	}
	status := &protocol.StatusFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_01HZX000000000000000000002",
		Type:          "status",
		Mode:          "plan",
		AccessLevel:   "read_only",
		ConnectionID:  "con_01HZX000000000000000000001",
		DatabaseName:  "unsql_test.db",
		ActiveModel:   "nvidia/nemotron-3-ultra-550b-a55b",
	}

	mockSess.EmitCoreFrame(ack)
	mockSess.EmitCoreFrame(status)
	time.Sleep(50 * time.Millisecond)

	// Send Ctrl+Q to quit cleanly
	tm.Send(tea.KeyPressMsg{Code: 'q', Mod: tea.ModCtrl})
	tm.WaitFinished(t, teatest.WithFinalTimeout(time.Second*3))

	finalM := tm.FinalModel(t).(Model)
	if !finalM.HandshakeDone {
		t.Fatal("expected handshake to be completed")
	}
	if finalM.DatabaseName != "unsql_test.db" {
		t.Fatalf("expected db unsql_test.db, got %s", finalM.DatabaseName)
	}
	if finalM.ActiveModel != "nvidia/nemotron-3-ultra-550b-a55b" {
		t.Fatalf("expected model nvidia/nemotron-3-ultra-550b-a55b, got %s", finalM.ActiveModel)
	}
	if !finalM.Done {
		t.Fatal("expected model to be marked done after Ctrl+Q")
	}
}

func TestCoreDeathDuringInFlightProducesUnknownOutcome(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_01HZX000000000000000000001"
	m.DatabaseName = "ecommerce.db"

	// Simulate core child process crash / EOF
	updatedM, cmd := m.Update(CoreDisconnectedMsg{Err: errors.New("broken pipe")})
	if cmd != nil {
		t.Fatal("expected nil cmd from disconnect")
	}

	model := updatedM.(Model)
	if model.State != StateDisconnected {
		t.Fatalf("expected state Disconnected, got %v", model.State)
	}

	// CRITICAL INVARIANT (D-168): Core death during mutation/query is an unknown outcome.
	// Never report success or retry automatically.
	if model.LastOutcome != OutcomeUnknown {
		t.Fatalf("expected LastOutcome to be %s, got %s", OutcomeUnknown, model.LastOutcome)
	}
	if !strings.Contains(model.OutcomeMessage, "[UNKNOWN OUTCOME]") {
		t.Fatalf("expected OutcomeMessage to contain [UNKNOWN OUTCOME], got %q", model.OutcomeMessage)
	}
	if !strings.Contains(model.OutcomeMessage, "D-168") {
		t.Fatalf("expected OutcomeMessage to reference D-168, got %q", model.OutcomeMessage)
	}

	// Verify view rendering contains the unknown outcome warning
	viewText := model.View().Content
	if !strings.Contains(viewText, "[UNKNOWN OUTCOME]") {
		t.Fatalf("rendered view missing unknown outcome alert: %s", viewText)
	}
	if strings.Contains(viewText, "SUCCESS") {
		t.Fatalf("rendered view falsely reported success: %s", viewText)
	}
}

func TestCtrlCCancellationAndQuit(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateInFlight
	m.InFlightTurn = true
	m.ActiveTurnID = "turn_01HZX000000000000000000002"

	// First Ctrl+C: requests cancellation, stays responsive
	updatedM, cmd := m.Update(tea.KeyPressMsg{Code: 'c', Mod: tea.ModCtrl})
	if cmd == nil {
		t.Fatal("expected cancel command to be returned on first Ctrl+C")
	}

	model := updatedM.(Model)
	if !model.CancellationRequested {
		t.Fatal("expected CancellationRequested to be true")
	}
	if !model.CtrlCPressedOnce {
		t.Fatal("expected CtrlCPressedOnce to be true")
	}
	if model.Done {
		t.Fatal("expected client NOT to quit on first Ctrl+C during in-flight turn")
	}

	// Execute command to verify cancel frame dispatched
	_ = cmd()
	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	if sent[0].GetType() != "cancel" {
		t.Fatalf("expected cancel frame, got %s", sent[0].GetType())
	}
	cancelFrame := sent[0].(*protocol.CancelFrame)
	if cancelFrame.RequestID != "turn_01HZX000000000000000000002" {
		t.Fatalf("expected cancel requestID turn_01HZX000000000000000000002, got %s", cancelFrame.RequestID)
	}

	// Second Ctrl+C: quits program
	updatedM2, cmd2 := model.Update(tea.KeyPressMsg{Code: 'c', Mod: tea.ModCtrl})
	model2 := updatedM2.(Model)
	if !model2.Done {
		t.Fatal("expected client to be marked Done on second Ctrl+C")
	}
	if cmd2 == nil {
		t.Fatal("expected tea.Quit command on second Ctrl+C")
	}
}

func TestGoldenFramesRestrainedAesthetic(t *testing.T) {
	mockSess := session.NewMockSession()

	// 1. Startup / Connecting frame
	m1 := New(mockSess)
	v1 := m1.View().Content
	if !strings.Contains(v1, "Connecting to core UI server...") {
		t.Fatalf("frame 1 missing connecting banner: %s", v1)
	}
	assertRestrainedAesthetic(t, "connecting", v1)

	// 2. Ready / Connected frame
	m2 := New(mockSess)
	m2.State = StateConnected
	m2.DatabaseName = "app.db"
	m2.ActiveModel = "stepfun-ai/step-5-preview"
	v2 := m2.View().Content
	if !strings.Contains(v2, "Session ready.") {
		t.Fatalf("frame 2 missing session ready: %s", v2)
	}
	assertRestrainedAesthetic(t, "ready", v2)

	// 3. In-flight running turn frame
	m3 := New(mockSess)
	m3.Stage = StageWorkstation
	m3.State = StateInFlight
	m3.InFlightTurn = true
	m3.ActiveTurnID = "turn_01HZX000000000000000000003"
	m3.DatabaseName = "analytics.duckdb"
	v3 := m3.View().Content
	if !strings.Contains(v3, "[STATUS: RUNNING turn turn_01HZX000000000000000000003]") {
		t.Fatalf("frame 3 missing running status: %s", v3)
	}
	assertRestrainedAesthetic(t, "in_flight", v3)

	// 4. Unknown outcome crash frame
	m4 := New(mockSess)
	m4.State = StateDisconnected
	m4.LastOutcome = OutcomeUnknown
	m4.OutcomeMessage = "[UNKNOWN OUTCOME] Core process terminated during execution. No retry attempted (D-168)."
	v4 := m4.View().Content
	if !strings.Contains(v4, "[UNKNOWN OUTCOME]") {
		t.Fatalf("frame 4 missing unknown outcome alert: %s", v4)
	}
	assertRestrainedAesthetic(t, "unknown_outcome", v4)
}

func assertRestrainedAesthetic(t *testing.T, frameName string, content string) {
	t.Helper()
	// Disallow emoji
	emojis := []string{"🚀", "✨", "🤖", "🔥", "⚠️", "❌", "✅", "🎉", "💡"}
	for _, em := range emojis {
		if strings.Contains(content, em) {
			t.Fatalf("frame %s violated aesthetic constraint: contains emoji %s", frameName, em)
		}
	}
	// Disallow cartoon bubbles
	if strings.Contains(content, "╭") || strings.Contains(content, "╰") {
		t.Fatalf("frame %s violated aesthetic constraint: contains rounded cartoon bubble corners", frameName)
	}
}
