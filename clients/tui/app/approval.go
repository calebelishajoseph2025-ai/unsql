package app

import (
	"fmt"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// ApprovalState tracks an in-flight operator approval challenge (D-168, D-100).
type ApprovalState struct {
	ChallengeID               string
	TurnID                    string
	StepID                    string
	StatementSQL              string
	RiskClass                 string
	Targets                   []string
	MaskedParameters          map[string]any
	UndoAvailable             bool
	UndoReason                string
	VerificationPlan          string
	RequiresTypedConfirmation bool
	ExpectedConfirmationText  string

	// UI interaction state
	Choice       string // "deny" (default!) or "approve"
	TypedInput   textinput.Model
	ErrorMessage string
	ScrollOffset int
}

// NewApprovalState initializes an approval challenge adhering strictly to non-coercive defaults.
func NewApprovalState(f *protocol.ApprovalRequestFrame) *ApprovalState {
	ti := textinput.New()
	ti.Prompt = ""
	ti.Placeholder = "Type confirmation token to unlock approval..."
	ti.CharLimit = 100
	ti.SetWidth(44)

	expected := ""
	if f.ExpectedConfirmationText != nil {
		expected = *f.ExpectedConfirmationText
	}
	undoReason := ""
	if f.UndoReason != nil {
		undoReason = *f.UndoReason
	}

	if f.RequiresTypedConfirmation {
		ti.Focus()
	}

	return &ApprovalState{
		ChallengeID:               f.ChallengeID,
		TurnID:                    f.TurnID,
		StepID:                    f.StepID,
		StatementSQL:              f.StatementSQL,
		RiskClass:                 f.RiskClass,
		Targets:                   f.Targets,
		MaskedParameters:          f.MaskedParameters,
		UndoAvailable:             f.UndoAvailable,
		UndoReason:                undoReason,
		VerificationPlan:          f.VerificationPlan,
		RequiresTypedConfirmation: f.RequiresTypedConfirmation,
		ExpectedConfirmationText:  expected,
		Choice:                    "deny", // ALWAYS DEFAULT TO DENY (NON-COERCIVE, D-168)
		TypedInput:                ti,
	}
}

// Update handles keyboard navigation and confirmation entry in the approval dialog.
func (a *ApprovalState) Update(msg tea.Msg) (*ApprovalResult, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		key := msg.String()
		if key == "esc" || (!a.RequiresTypedConfirmation && (key == "n" || key == "N")) {
			return &ApprovalResult{
				Approved: false,
			}, nil
		}

		if !a.RequiresTypedConfirmation && (key == "y" || key == "Y" || key == "a" || key == "A") {
			return &ApprovalResult{
				Approved: true,
			}, nil
		}

		switch key {
		case "tab", "left", "right":
			if a.Choice == "deny" {
				a.Choice = "approve"
			} else {
				a.Choice = "deny"
			}
			return nil, nil

		case "enter":
			if a.Choice == "deny" {
				return &ApprovalResult{
					Approved: false,
				}, nil
			}

			if a.RequiresTypedConfirmation {
				typed := strings.TrimSpace(a.TypedInput.Value())
				if typed == "" {
					a.ErrorMessage = fmt.Sprintf("Typed confirmation required. Expected: %q", a.ExpectedConfirmationText)
					return nil, nil
				}
				if a.ExpectedConfirmationText != "" && typed != a.ExpectedConfirmationText {
					a.ErrorMessage = fmt.Sprintf("Confirmation text mismatch. Expected: %q", a.ExpectedConfirmationText)
					return nil, nil
				}
				return &ApprovalResult{
					Approved:          true,
					TypedConfirmation: &typed,
				}, nil
			}

			return &ApprovalResult{
				Approved: true,
			}, nil
		}
	}

	if a.RequiresTypedConfirmation {
		var cmd tea.Cmd
		a.TypedInput, cmd = a.TypedInput.Update(msg)
		return nil, cmd
	}

	return nil, nil
}

// ApprovalResult represents the user's decision to be dispatched to core.
type ApprovalResult struct {
	Approved          bool
	TypedConfirmation *string
}

// Render renders the complete approval dialog without a height limit.
func (a *ApprovalState) Render(width int) string {
	return a.render(width, 0)
}

func (a *ApprovalState) details(width int) []string {
	var lines []string
	add := func(label, value string, style lipgloss.Style) {
		value = strings.ReplaceAll(value, "\r\n", "\n")
		plain := label + value
		for _, line := range strings.Split(plain, "\n") {
			for _, wrapped := range strings.Split(ansi.Wrap(displayCell(line), width, ""), "\n") {
				lines = append(lines, style.Render(wrapped))
			}
		}
	}
	add("Action:    ", a.StatementSQL, StylePrimaryBold)
	riskStyle := StyleWarningBold
	risk := strings.ToUpper(a.RiskClass)
	if strings.Contains(risk, "DESTRUCTIVE") || strings.Contains(risk, "PRIVILEGED") {
		riskStyle = StyleDangerBold
	}
	add("Risk:      ", risk, riskStyle)
	add("Targets:   ", strings.Join(a.Targets, ", "), StyleSecondary)
	if len(a.MaskedParameters) > 0 {
		add("Params:    ", fmt.Sprint(a.MaskedParameters), StyleSecondary)
	}
	if a.UndoAvailable {
		add("Undo / Rollback: ", "Available (transactional rollback)", StyleSuccess)
	} else {
		reason := a.UndoReason
		if reason == "" {
			reason = "No undo available"
		}
		add("Undo / Rollback:", "", StyleWarning)
		add("", "UNAVAILABLE ("+reason+")", StyleWarning)
	}
	add("Verify:    ", a.VerificationPlan, StyleSecondary)
	if a.RequiresTypedConfirmation {
		add("Confirmation Token Required: ", fmt.Sprintf("%q", a.ExpectedConfirmationText), StyleWarningBold)
	}
	return lines
}

func (a *ApprovalState) viewport(width, height int) ([]string, int) {
	lines := a.details(max(1, width-4))
	if height <= 0 {
		return lines, len(lines)
	}
	reserved := 8
	if a.RequiresTypedConfirmation {
		reserved++
	}
	if a.ErrorMessage != "" {
		reserved++
	}
	return lines, min(len(lines), max(1, height-reserved))
}

func (a *ApprovalState) scroll(key string, width, height int) bool {
	lines, page := a.viewport(width, height)
	delta := 1
	switch key {
	case "up":
		delta = -1
	case "down":
	case "pgup":
		delta = -page
	case "pgdown":
		delta = page
	default:
		return false
	}
	a.ScrollOffset = min(max(0, a.ScrollOffset+delta), max(0, len(lines)-page))
	return true
}

func (a *ApprovalState) render(width, height int) string {
	width = max(4, min(104, width))
	inner := width - 4
	title := "[APPROVAL REQUIRED - HUMAN OPERATOR GATE]"
	if lipgloss.Width(title) > inner {
		title = "APPROVAL REQUIRED"
	}
	details, page := a.viewport(width, height)
	start := min(a.ScrollOffset, len(details)-page)
	end := start + page
	lines := []string{StyleDangerBold.Render(title), ""}
	lines = append(lines, details[start:end]...)
	if len(details) > page {
		lines = append(lines, StyleMuted.Render(fmt.Sprintf("↑/↓  Scroll details  %d–%d/%d", start+1, end, len(details))))
	}
	if a.RequiresTypedConfirmation {
		input := a.TypedInput
		input.SetWidth(max(1, inner-9))
		lines = append(lines, StyleSecondary.Render("Token: ")+input.View())
	}
	if a.ErrorMessage != "" {
		lines = append(lines, StyleDangerBold.Render(displayCell(a.ErrorMessage)))
	}
	choices := StylePeachPill.Render(">> [ DENY ] <<") + "    " + StyleMuted.Render("[ Approve ]")
	if a.Choice == "approve" {
		choices = StyleMuted.Render("[ Deny ]") + "    " + StyleDangerBold.Render(">> [ APPROVE ] <<")
	}
	lines = append(lines, "", choices, StyleMuted.Render("Tab  Choose   Enter  Confirm   Esc  Deny"))
	for i, line := range lines {
		lines[i] = ansi.Truncate(line, inner, "…")
	}
	return lipgloss.NewStyle().Width(width).Padding(0, 1).Border(lipgloss.NormalBorder()).
		BorderForeground(ColorDanger).Render(strings.Join(lines, "\n"))
}

func sendApprovalResponseCmd(sess session.Session, requestID, challengeID string, approved bool, typed *string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.ApprovalResponseFrame{
			SchemaVersion:     protocol.ProtocolVersion,
			FrameID:           generateID("frm"),
			Type:              "approval_response",
			RequestID:         requestID,
			ChallengeID:       challengeID,
			Approved:          approved,
			TypedConfirmation: typed,
		}
		return sendFrame(sess, frame)
	}
}
