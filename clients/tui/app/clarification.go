package app

import (
	"fmt"
	"sort"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"unsql/tui/protocol"
)

// ClarificationState manages interactive clarifying questions and arrow-key option selections (Packet 10.13(e),(f)).
type ClarificationState struct {
	QuestionID   string
	TurnID       string
	QuestionText string
	Options      []string
	Selected     int
	Input        *textinput.Model
	Group        []protocol.ClarificationQuestion
	Answers      map[string]string
	Page         int
	CustomInput  *textinput.Model
	Message      string
}

// NewClarificationState initializes a clarification prompt from a core request frame.
func NewClarificationState(f *protocol.ClarificationRequestFrame) *ClarificationState {
	state := &ClarificationState{
		QuestionID:   f.QuestionID,
		TurnID:       f.TurnID,
		QuestionText: f.QuestionText,
		Options:      f.Options,
		Selected:     0,
		Group:        f.Questions,
		Answers:      make(map[string]string),
	}
	if f.InputType != nil {
		input := textinput.New()
		input.Prompt = ""
		input.Placeholder = "Type your answer"
		input.CharLimit = 2000
		input.Focus()
		state.Input = &input
	}
	return state
}

func groupOptions(question protocol.ClarificationQuestion) []string {
	options := make([]string, 0, len(question.Options)+1)
	for option := range question.Options {
		options = append(options, option)
	}
	sort.Strings(options)
	if question.CustomAllowed {
		options = append(options, "Custom fields")
	}
	return options
}

func (c *ClarificationState) updateGroup(msg tea.Msg) (submit, cancel bool, cmd tea.Cmd) {
	key := ""
	if pressed, ok := msg.(tea.KeyPressMsg); ok {
		key = pressed.String()
	}
	if key == "esc" {
		if c.CustomInput != nil {
			c.CustomInput = nil
			return false, false, nil
		}
		return false, true, nil
	}
	if c.CustomInput != nil {
		if key == "enter" && strings.TrimSpace(c.CustomInput.Value()) != "" {
			c.Answers[c.Group[c.Page].QuestionID] = strings.TrimSpace(c.CustomInput.Value())
			c.CustomInput = nil
			c.Page++
			c.Selected = 0
			return false, false, nil
		}
		input, command := c.CustomInput.Update(msg)
		c.CustomInput = &input
		return false, false, command
	}
	switch key {
	case "tab":
		c.Page = (c.Page + 1) % (len(c.Group) + 1)
		c.Selected = 0
	case "shift+tab":
		c.Page = (c.Page + len(c.Group)) % (len(c.Group) + 1)
		c.Selected = 0
	case "enter":
		if c.Page == len(c.Group) {
			if len(c.Answers) != len(c.Group) {
				c.Message = "Answer every question before submitting."
				return false, false, nil
			}
			return true, false, nil
		}
		question := c.Group[c.Page]
		options := groupOptions(question)
		if c.Selected >= len(options) {
			return false, false, nil
		}
		choice := options[c.Selected]
		if choice == "Custom fields" {
			input := textinput.New()
			input.Prompt = ""
			input.Placeholder = "Enter column names and constraints…"
			input.CharLimit = 2000
			c.CustomInput = &input
			return false, false, c.CustomInput.Focus()
		}
		c.Answers[question.QuestionID] = choice
		c.Page++
		c.Selected = 0
		c.Message = ""
	case "up", "down":
		if c.Page < len(c.Group) {
			if key == "up" {
				c.Selected = max(0, c.Selected-1)
			} else {
				c.Selected = min(len(groupOptions(c.Group[c.Page]))-1, c.Selected+1)
			}
		}
	}
	return false, false, nil
}

// Update handles arrow-key navigation through options and Enter confirmation.
func (c *ClarificationState) Update(msg tea.Msg) (string, bool, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "up", "k":
			if len(c.Options) > 0 && c.Selected > 0 {
				c.Selected--
			}
			return "", false, nil
		case "down", "j":
			if len(c.Options) > 0 && c.Selected < len(c.Options)-1 {
				c.Selected++
			}
			return "", false, nil
		case "enter":
			if c.Input != nil {
				answer := strings.TrimSpace(c.Input.Value())
				return answer, answer != "", nil
			}
			if len(c.Options) > 0 && c.Selected >= 0 && c.Selected < len(c.Options) {
				return c.Options[c.Selected], true, nil
			}
		case "esc":
			return "", true, nil
		}
	}
	if c.Input != nil {
		input, cmd := c.Input.Update(msg)
		c.Input = &input
		return "", false, cmd
	}
	return "", false, nil
}

// Render renders the clarification prompt and arrow-key selection list using Lip Gloss v2 square modal framing.
func (c *ClarificationState) Render(width int) string {
	if len(c.Group) > 0 {
		return c.renderGroup(width)
	}
	boxWidth := width
	if boxWidth < 56 {
		boxWidth = 56
	}
	if boxWidth > 86 {
		boxWidth = 86
	}
	innerW := boxWidth - 2

	headerLeft := "┌─ [CLARIFICATION REQUIRED] "
	headerRight := " [Esc] Cancel ─┐"
	midFill := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
	if midFill < 1 {
		midFill = 1
	}

	boxLine := func(content string) string {
		cw := lipgloss.Width(content)
		pad := innerW - cw
		if pad < 0 {
			pad = 0
		}
		return StyleMuted.Render("│") + content + strings.Repeat(" ", pad) + StyleMuted.Render("│")
	}

	var lines []string
	lines = append(lines, StyleWarningBold.Render(headerLeft)+StyleMuted.Render(strings.Repeat("─", midFill)+headerRight))
	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine("  "+StylePrimaryBold.Render(c.QuestionText)))
	lines = append(lines, boxLine(""))
	if c.Input != nil {
		input := *c.Input
		input.SetWidth(innerW - 6)
		lines = append(lines, boxLine("  "+input.View()), boxLine("  Enter  Submit answer"))
	}

	if len(c.Options) > 0 {
		lines = append(lines, boxLine("  "+StyleSecondary.Render("Select resolution using Up/Down arrows and Enter:")))
		for i, opt := range c.Options {
			if i == c.Selected {
				optStr := fmt.Sprintf(" >> [%d] %-42s ", i+1, opt)
				lines = append(lines, boxLine(" "+StylePeachPill.Render(optStr)))
			} else {
				optStr := fmt.Sprintf("    [%d] %s", i+1, opt)
				lines = append(lines, boxLine(StylePrimary.Render(optStr)))
			}
		}
	}

	lines = append(lines, boxLine(""))
	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", innerW)+"┘"))
	return strings.Join(lines, "\n")
}

func (c *ClarificationState) renderGroup(width int) string {
	width = max(20, min(84, width-4))
	lines := []string{centerLine(StylePlan.Render("Choose table fields"), width), ""}
	var steps []string
	for i, question := range c.Group {
		label := question.QuestionID
		if i == c.Page {
			label = AccentStyle("plan").Render("[" + label + "]")
		}
		steps = append(steps, label)
	}
	steps = append(steps, "Review")
	lines = append(lines, centerLine(strings.Join(steps, "  /  "), width), "")
	if c.Page == len(c.Group) {
		lines = append(lines, StylePrimaryBold.Render("Review your table choices"), "")
		for _, question := range c.Group {
			value := c.Answers[question.QuestionID]
			if value == "" {
				value = "Waiting"
			} else if fields, ok := question.Options[value]; ok {
				value = fields
			}
			lines = append(lines, question.QuestionID+"  /  "+value)
		}
		lines = append(lines, "", StylePlan.Render("Enter  Submit choices"))
	} else {
		question := c.Group[c.Page]
		lines = append(lines, StylePrimaryBold.Render(question.Title), "")
		if c.CustomInput != nil {
			input := *c.CustomInput
			input.SetWidth(width - 3)
			lines = append(lines, input.View(), "Enter  Save fields")
		} else {
			for i, option := range groupOptions(question) {
				label := "  " + option
				if c.Selected == i {
					label = lipgloss.NewStyle().Foreground(ColorPlan).Background(BgHighlight).
						Width(width).Render("  " + option)
				}
				description := question.Options[option]
				if description == "" {
					description = "Type your own fields and constraints"
				}
				lines = append(lines, label, "    "+description)
			}
		}
	}
	if c.Message != "" {
		lines = append(lines, StyleWarning.Render(c.Message))
	}
	lines = append(lines, "", StyleMuted.Render("Tab / Shift+Tab  Sections     Esc  Cancel"))
	return lipgloss.NewStyle().Width(width).Border(lipgloss.NormalBorder()).
		BorderForeground(ColorPlan).Background(BgOverlay).Padding(1, 1).
		Render(strings.Join(lines, "\n"))
}
