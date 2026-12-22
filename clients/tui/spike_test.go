package main

import (
	"io"
	"strings"
	"testing"
	"time"

	"charm.land/bubbles/v2/key"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/exp/teatest/v2"
)

type spikeModel struct {
	content string
	counter int
	done    bool
}

func (m spikeModel) Init() tea.Cmd {
	return nil
}

func (m spikeModel) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "q", "ctrl+c":
			m.done = true
			return m, tea.Quit
		case "enter":
			m.counter++
			m.content = "Submitted request"
		}
	}
	return m, nil
}

func (m spikeModel) View() tea.View {
	v := tea.NewView(lipgloss.NewStyle().Render(m.content))
	v.AltScreen = false
	return v
}

func TestSpikeModelUpdateView(t *testing.T) {
	m := spikeModel{content: "Initial prompt"}
	if m.Init() != nil {
		t.Fatal("expected nil Init cmd")
	}

	// Test keypress
	newM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if cmd != nil {
		t.Fatal("expected nil cmd from enter")
	}
	sm := newM.(spikeModel)
	if sm.counter != 1 || sm.content != "Submitted request" {
		t.Fatalf("unexpected state after enter: %+v", sm)
	}

	view := sm.View()
	if view.Content != "Submitted request" {
		t.Fatalf("unexpected view content: %q", view.Content)
	}
}

func TestSpikeUnicodeWidth(t *testing.T) {
	// Unicode width test per packet 10.2:
	// Halfwidth ASCII, fullwidth CJK, emojis, combining characters
	ascii := "unsql"
	cjk := "数据库" // 3 characters, 6 terminal cells
	mixed := "unsql (数据库)"

	if w := lipgloss.Width(ascii); w != 5 {
		t.Fatalf("ascii width = %d, want 5", w)
	}
	if w := lipgloss.Width(cjk); w != 6 {
		t.Fatalf("cjk width = %d, want 6", w)
	}
	if w := lipgloss.Width(mixed); w != 14 {
		t.Fatalf("mixed width = %d, want 14", w)
	}
}

func TestSpikeChildProcessStdioPipeEOF(t *testing.T) {
	// Test simulated line-buffered stdio reader and EOF handling
	r, w := io.Pipe()

	go func() {
		defer w.Close()
		_, _ = w.Write([]byte("{\"type\":\"hello\"}\n"))
	}()

	buf := make([]byte, 1024)
	n, err := r.Read(buf)
	if err != nil && err != io.EOF {
		t.Fatalf("unexpected read error: %v", err)
	}
	if !strings.Contains(string(buf[:n]), "hello") {
		t.Fatalf("expected hello in pipe: %s", string(buf[:n]))
	}

	// Next read should return EOF
	_, err = r.Read(buf)
	if err != io.EOF {
		t.Fatalf("expected EOF on closed pipe, got %v", err)
	}
}

func TestSpikeTeatestHarness(t *testing.T) {
	m := spikeModel{content: "UNSQL Terminal UI Spike"}
	tm := teatest.NewTestModel(t, m, teatest.WithInitialTermSize(80, 24))

	// Send enter to mutate
	tm.Send(tea.KeyPressMsg{Code: tea.KeyEnter})
	time.Sleep(50 * time.Millisecond)

	// Send quit
	tm.Send(tea.KeyPressMsg{Code: 'q', Text: "q"})

	tm.WaitFinished(t, teatest.WithFinalTimeout(time.Second*3))

	finalM := tm.FinalModel(t).(spikeModel)
	if !finalM.done {
		t.Fatal("expected done to be true")
	}
	if finalM.counter != 1 {
		t.Fatalf("expected counter 1, got %d", finalM.counter)
	}
}

func TestSpikeKeyBindingMatching(t *testing.T) {
	quitKey := key.NewBinding(
		key.WithKeys("q", "ctrl+c"),
		key.WithHelp("q", "quit"),
	)

	msgQ := tea.KeyPressMsg{Code: 'q', Text: "q"}
	if !key.Matches(msgQ, quitKey) {
		t.Fatal("expected key.Matches to return true for 'q'")
	}

	msgOther := tea.KeyPressMsg{Code: 'x', Text: "x"}
	if key.Matches(msgOther, quitKey) {
		t.Fatal("expected key.Matches to return false for 'x'")
	}
}
