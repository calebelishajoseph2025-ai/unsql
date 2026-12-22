package app

import (
	"fmt"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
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

// Render renders the operator approval gate modal using Lip Gloss v2 square borders and semantic risk styling.
func (a *ApprovalState) Render(width int) string {
	boxWidth := width
	if boxWidth < 60 {
		boxWidth = 60
	}
	if boxWidth > 88 {
		boxWidth = 88
	}
	innerW := boxWidth - 2

	headerLeft := "┌─ [APPROVAL REQUIRED - HUMAN OPERATOR GATE] "
	headerRight := " [Esc/n] Deny ─┐"
	denyKeys := "esc/n"
	if a.RequiresTypedConfirmation {
		headerRight = " [Esc] Deny ─┐"
		denyKeys = "esc"
	}
	midFill := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
	if midFill < 1 {
		midFill = 1
	}

	var lines []string
	lines = append(lines, StyleDangerBold.Render(headerLeft)+StyleMuted.Render(strings.Repeat("─", midFill)+headerRight))

	boxLine := func(content string) string {
		cw := lipgloss.Width(content)
		pad := innerW - cw
		if pad < 0 {
			pad = 0
		}
		return StyleMuted.Render("│") + content + strings.Repeat(" ", pad) + StyleMuted.Render("│")
	}

	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine("  "+StylePrimaryBold.Render("Action:    "+a.StatementSQL)))

	riskUpper := strings.ToUpper(a.RiskClass)
	riskStyled := StyleWarningBold
	if strings.Contains(riskUpper, "DESTRUCTIVE") || strings.Contains(riskUpper, "PRIVILEGED") {
		riskStyled = StyleDangerBold
	}
	lines = append(lines, boxLine("  "+riskStyled.Render("Risk:      "+riskUpper)))
	lines = append(lines, boxLine("  "+StyleSecondary.Render("Targets:   ")+StylePrimary.Render(strings.Join(a.Targets, ", "))))

	if len(a.MaskedParameters) > 0 {
		lines = append(lines, boxLine("  "+StyleSecondary.Render("Params:    ")+StylePrimary.Render(fmt.Sprintf("%v", a.MaskedParameters))))
	}

	if a.UndoAvailable {
		lines = append(lines, boxLine("  "+StyleSecondary.Render("Undo / Rollback: ")+StyleSuccess.Render("Available (transactional rollback)")))
	} else {
		reason := a.UndoReason
		if reason == "" {
			reason = "DDL / irreversible action"
		}
		lines = append(lines, boxLine("  "+StyleSecondary.Render("Undo / Rollback: ")+StyleDanger.Render(fmt.Sprintf("UNAVAILABLE (%s)", reason))))
	}

	lines = append(lines, boxLine("  "+StyleSecondary.Render("Verify:    ")+StylePrimary.Render(a.VerificationPlan)))

	if a.RequiresTypedConfirmation {
		lines = append(lines, boxLine(""))
		lines = append(lines, boxLine("  "+StyleWarningBold.Render(fmt.Sprintf("Confirmation Token Required: %q", a.ExpectedConfirmationText))))
		lines = append(lines, boxLine("  "+StyleSecondary.Render("Type confirmation: ")+StylePrimaryBold.Render(a.TypedInput.View())))
	}

	if a.ErrorMessage != "" {
		lines = append(lines, boxLine(""))
		lines = append(lines, boxLine("  "+StyleDangerBold.Render("[!] "+a.ErrorMessage)))
	}

	lines = append(lines, boxLine(""))
	if a.Choice == "deny" {
		choiceLine := "  " + StyleSecondary.Render("Choice: ") +
			StylePeachPill.Render(" >> [ DENY ] << ") + "      " +
			StyleMuted.Render("[ Approve ]")
		lines = append(lines, boxLine(choiceLine))
	} else {
		choiceLine := "  " + StyleSecondary.Render("Choice: ") +
			StyleMuted.Render("   [ Deny ]   ") + "      " +
			StyleDangerBold.Render(">> [ APPROVE ] <<")
		lines = append(lines, boxLine(choiceLine))
	}

	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine("  "+StyleMuted.Render("(tab/left/right: toggle choice | enter: confirm | "+denyKeys+": deny)")))
	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", innerW)+"┘"))

	return strings.Join(lines, "\n")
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
		_ = sess.Send(frame)
		return nil
	}
}
