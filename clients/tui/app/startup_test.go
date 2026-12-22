package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestStartupStatusDoesNotOpenWorkspace(t *testing.T) {
	m := New(session.NewMockSession())
	m.handleCoreFrame(&protocol.CoreHelloAckFrame{
		ServerVersion: "0.2.0", SessionID: "local", ConnectionID: "primary",
		DatabaseName: "FREEPDB1", Mode: "plan", AccessLevel: "read-only (policy)",
	})
	summary := "Session established"
	m.handleCoreFrame(&protocol.StatusFrame{
		ConnectionID: "primary", DatabaseName: "FREEPDB1", Mode: "plan",
		AccessLevel: "read-only (policy)", ActiveModel: "unconfigured", StepSummary: &summary,
	})
	if m.Stage != StageHome || m.View().Content != m.RenderHomeScreen(m.Width, m.Height) {
		t.Fatalf("startup IPC status opened the execution view: %s", m.View().Content)
	}
	updated, _ := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	m = updated.(Model)
	if m.Stage != StageHome {
		t.Fatal("empty Enter opened the execution view")
	}
	m.Input.SetValue("select 1 from dual")
	updated, _ = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	m = updated.(Model)
	if m.Stage != StageWorkstation || !strings.Contains(m.View().Content, "select 1 from dual") {
		t.Fatal("a submitted query did not open the execution view")
	}
}
