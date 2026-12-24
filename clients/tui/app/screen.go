package app

import (
	"fmt"
	"strings"

	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"
)

func centerLine(s string, width int) string {
	return lipgloss.NewStyle().Width(width).Align(lipgloss.Center).
		Render(ansi.Truncate(s, width, "…"))
}

func screenRule(width int) string {
	return lipgloss.NewStyle().Foreground(BgSubtle).Render(strings.Repeat("─", max(0, width)))
}

func displayText(value string) string {
	lines := strings.Split(strings.ReplaceAll(value, "\r\n", "\n"), "\n")
	for i, line := range lines {
		lines[i] = displayCell(line)
	}
	return strings.Join(lines, "\n")
}

func ends(left, right string, width int) string {
	right = ansi.Truncate(right, width/2, "…")
	left = ansi.Truncate(left, max(1, width-lipgloss.Width(right)-2), "…")
	return left + strings.Repeat(" ", max(1, width-lipgloss.Width(left)-lipgloss.Width(right))) + right
}

func (m Model) workspaceFrame(width, height int, title string, body, dock []string) string {
	width = max(1, width)
	height = max(1, height)
	margin := workspaceMargin(width)
	inner := width - 2*margin
	dot, statusColor, target := formatEngineTarget(m)
	header := ends(StylePlan.Render("UNSQL")+"  /  "+StylePrimaryBold.Render(title),
		lipgloss.NewStyle().Foreground(statusColor).Render(dot)+" "+StyleSecondary.Render(displayCell(target)), inner)
	rule := screenRule(inner)
	identity := "db: " + m.DatabaseName
	if m.DatabaseUser != "" {
		identity += "  /  role: " + m.DatabaseUser
	}
	if m.AccessLevel != "" {
		identity += "  /  " + m.AccessLevel
	}
	footer := ends(StyleMuted.Render(displayCell(identity)), StyleMuted.Render("UNSQL v"+displayCell(m.ServerVersion)), inner)
	available := max(0, height-4-len(dock))
	if len(body) > available {
		body = body[:available]
	}
	lines := append([]string{header, rule}, body...)
	for len(lines) < height-2-len(dock) {
		lines = append(lines, "")
	}
	lines = append(lines, dock...)
	lines = append(lines, rule, footer)
	if len(lines) > height {
		lines = lines[:height]
	}
	for i, line := range lines {
		lines[i] = strings.Repeat(" ", margin) + ansi.Truncate(line, inner, "…")
	}
	return strings.Join(lines, "\n")
}

func workspaceMargin(width int) int {
	if width < 60 {
		return (width - 1) / 24
	}
	return min(5, width/20)
}

func (m Model) composer(width int, hint string, compact bool) []string {
	width = max(1, width)
	model := m.ActiveModel
	if model == "" || model == "unconfigured" {
		model = "Model unconfigured"
	}
	mode := "Plan"
	if m.Mode == "build" {
		mode = "Build"
	}
	model = displayCell(model)
	status := AccentStyle(m.Mode).Render(mode) + StyleMuted.Render("  /  ") + StyleSecondary.Render(model)
	inner := max(1, width-4)
	input := m.Input
	input.Placeholder = hint
	inputWidth := inner
	if compact && width >= 65 {
		inputWidth -= min(inner/2, lipgloss.Width(status)) + 2
	}
	input.SetWidth(max(1, inputWidth-3))
	content := AccentStyle(m.Mode).Render("▌ ") + ansi.Truncate(input.View(), max(1, inputWidth-2), "…")
	if m.Focus != FocusInput && m.Input.Value() == "" {
		content = ansi.Truncate(StyleMuted.Render(hint), inputWidth, "…")
	}
	if width < 18 {
		return []string{content}
	}
	lines := []string{content, screenRule(inner), ansi.Truncate(status, inner, "…")}
	if lipgloss.Width(status) > inner {
		lines = []string{content, screenRule(inner), AccentStyle(m.Mode).Render(mode),
			ansi.Truncate(StyleSecondary.Render(model), inner, "…")}
	}
	if compact {
		lines = []string{content}
		if width >= 65 {
			lines[0] = ends(content, status, inner)
		}
	}
	border := BgSubtle
	if m.Focus == FocusInput {
		border = ColorPlan
	}
	box := lipgloss.NewStyle().Width(width).Padding(0, 1).Border(lipgloss.NormalBorder()).
		BorderForeground(border).Render(strings.Join(lines, "\n"))
	box = fillSurface(box, width, BgContainer)
	return strings.Split(box, "\n")
}

// RenderHomeScreen remains the active view until the operator submits a query.
func (m Model) RenderHomeScreen(width, height int) string {
	inner := max(1, width-2*workspaceMargin(width))
	card := min(106, inner)
	indent := strings.Repeat(" ", (inner-card)/2)
	_, _, target := formatEngineTarget(m)
	if m.DatabaseName == "" && m.State == StateConnected {
		target = "Session ready."
	}
	var home []string
	if height >= 24 && card >= 38 {
		for _, line := range []string{
			"█  █  █▄ █  █▀▀▀  █▀▀█  █   ",
			"█  █  █ ▀█  ▀▀▀█  █ ██  █   ",
			"▀▀▀▀  ▀  ▀  ▀▀▀▀  ▀▀▀▀▄ ▀▀▀▀",
		} {
			home = append(home, centerLine(StylePlan.Render(line), card))
		}
		home = append(home, "")
	}
	home = append(home, centerLine(StylePlan.Render(displayCell(target)), card),
		centerLine(StylePrimaryBold.Render("New query"), card),
		centerLine(StyleSecondary.Render("Ask in plain language or enter SQL."), card), "")
	home = append(home, m.composer(card, "Describe what you want to do…", false)...)
	keys := "Enter  Submit    Tab  Mode    /  Commands    Ctrl+O  Connections"
	for _, line := range strings.Split(ansi.Wrap(keys, card, ""), "\n") {
		home = append(home, centerLine(StyleMuted.Render(line), card))
	}
	if height >= 24 && card >= 48 && m.ConnectionID != "" {
		policy := m.AccessLevel
		if policy == "" {
			policy = "Waiting for session policy"
		}
		facts := fmt.Sprintf("%-*s", card/2, "Active target") + "Write policy"
		value := ansi.Truncate(displayCell(m.DatabaseName), card/2-1, "…")
		value += strings.Repeat(" ", card/2-lipgloss.Width(value)) + displayCell(policy)
		home = append(home, "", screenRule(card), StyleMuted.Render(facts), StylePrimaryBold.Render(value))
	}
	if m.OutcomeMessage != "" {
		home = append(home, "", StyleWarning.Render(displayCell(m.OutcomeMessage)))
	} else if m.State == StateConnected {
		home = append(home, "", StyleSecondary.Render("Session ready."))
	}
	body := make([]string, max(0, (height-4-len(home))/2))
	for _, line := range home {
		body = append(body, indent+ansi.Truncate(line, card, "…"))
	}
	return m.workspaceFrame(width, height, "Workspace", body, nil)
}

// RenderWorkstation lays out the current request, SQL and current result set above the dock.
func (m Model) RenderWorkstation(width, height int) string {
	inner := max(1, width-2*workspaceMargin(width))
	var body []string
	if prompt := m.findLatestUserPrompt(); prompt != "" {
		body = append(body, "", StylePlan.Render("Request"))
		requestLines := strings.Split(ansi.Wrap(displayText(prompt), inner, ""), "\n")
		for _, line := range requestLines[:min(len(requestLines), 3)] {
			body = append(body, StylePrimaryBold.Render(line))
		}
		if len(requestLines) > 3 {
			body = append(body, StyleMuted.Render("F4  View full request"))
		}
		body = append(body, screenRule(inner))
	}
	if m.InFlightTurn && m.ActiveTurnID != "" {
		body = append(body, StylePlan.Render("[STATUS: RUNNING turn "+m.ActiveTurnID+"]"))
	}
	if m.OutcomeMessage != "" {
		for _, line := range strings.Split(ansi.Wrap(displayText(m.OutcomeMessage), inner, ""), "\n") {
			body = append(body, StyleSecondary.Render(line))
		}
	}
	for _, message := range m.ExecutionMessages {
		for _, line := range strings.Split(ansi.Wrap(displayText(message), inner, ""), "\n") {
			body = append(body, StyleSuccess.Render(line))
		}
	}
	if m.ThoughtTrace != "" {
		body = append(body, ends(StyleMuted.Render(displayCell(m.ThoughtTrace)), StyleMuted.Render("[F2] Steps"), inner))
	}
	if m.ThoughtExpanded {
		for _, step := range m.ThoughtDetails {
			body = append(body, StyleSecondary.Render("  "+displayCell(step)))
		}
	}
	if len(m.ActivePlan) > 1 {
		body = append(body, "", centerLine(StylePlan.Render("PLAN PROGRESS:"), inner))
		for _, step := range m.ActivePlan {
			code := map[string]string{"DONE": "DONE", "RUNNING": "RUN ", "FAILED": "FAIL"}[step.Status]
			if code == "" {
				code = "PEND"
			}
			body = append(body, fmt.Sprintf("  [%d/%d] [%s] %s", step.Index, len(m.ActivePlan), code, displayCell(step.Description)))
		}
	}
	if sql := m.findLatestSQLCode(); sql != "" {
		body = append(body, "", ends(StylePlan.Render("SQL"), StyleMuted.Render("F3  View SQL   Ctrl+Y  Copy"), inner))
		var lines []string
		for _, line := range highlightSQL(displayText(sql)) {
			lines = append(lines, strings.Split(ansi.Wrap(line, max(1, inner-2), ""), "\n")...)
		}
		limit := min(len(lines), max(1, height/6))
		for _, line := range lines[:limit] {
			body = append(body, fillSurface(ansi.Truncate("  "+line, inner, "…"), inner, BgContainer))
		}
		if len(lines) > limit {
			body = append(body, StyleMuted.Render(fmt.Sprintf("  %d additional lines", len(lines)-limit)))
		}
	}
	dock := m.composer(inner, "Ask a follow-up or enter SQL…", true)
	grid := m.Grid
	resultCard, position, count := m.selectedResult()
	if grid.TotalCols() > 0 || resultCard != nil {
		if !m.ThoughtExpanded {
			body = body[:min(len(body), max(0, height-4-len(dock)-8))]
		}
		label := "Results"
		if resultCard != nil {
			if !resultCard.Expanded {
				label = "[+] " + resultCard.Header
			} else if grid.TotalCols() == 0 {
				label = "[-] " + resultCard.Header
				grid = NewGridModel(resultCard.Columns, resultCard.Rows, m.Mode)
			}
		}
		if count > 1 {
			label = fmt.Sprintf("%s %d/%d  ·  [ and ] switch", label, position, count)
		}
		counts := fmt.Sprintf("%d rows  /  %d columns", grid.TotalRows(), grid.TotalCols())
		body = append(body, "", ends(StylePlan.Render(displayCell(label)), StyleMuted.Render(counts), inner))
		grid.VisibleRows = min(grid.VisibleRows, max(1, height-9-len(body)-len(dock)))
		if grid.HasFocus {
			grid.RowOffset = max(grid.RowOffset, grid.SelectedRow-grid.VisibleRows+1)
		}
		if resultCard == nil || resultCard.Expanded {
			body = append(body, strings.Split(grid.Render(inner), "\n")...)
			if grid.TotalRows() == 0 {
				body = append(body, StyleSecondary.Render("  No rows matched this query. 0 rows returned."))
			}
		}
	}
	rule := lipgloss.NewStyle().Foreground(BgSubtle).Render(strings.Repeat("─", inner))
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			break
		}
		if card.Type == CardAIResponse {
			body = append(body, rule)
			lines := strings.Split(ansi.Wrap(displayText(card.Header+" "+card.Summary), inner, ""), "\n")
			body = append(body, lines...)
			if !card.IsClarify {
				body = append(body, rule)
			}
			break
		}
	}
	for _, card := range m.Cards {
		label := "schema"
		if card.Type == CardSourceDiff {
			label = card.Header
		}
		if card.Type == CardSourceDiff || card.Type == CardDiff {
			body = append(body, strings.Split(RenderDiff(label+".old", label+".new", card.Additions, card.Deletions), "\n")...)
		}
	}
	return m.workspaceFrame(width, height, "Query workspace", body, dock)
}

func (m Model) overlay(width, height int) string {
	available := min(width-4, 104)
	if available < 12 || height < 5 {
		return ""
	}
	if m.State == StateAwaitingApproval && m.PendingApproval != nil {
		if width < 36 || height < 14 {
			return "Resize to review\nEsc  Deny"
		}
		return m.PendingApproval.render(available, height-2)
	}
	if m.CommandPanel != nil {
		return m.CommandPanel.render(available, height-6)
	}
	if modal := m.renderActiveModalBlock(available, height-2); len(modal) > 0 {
		return strings.Join(modal, "\n")
	}
	if m.Focus == FocusInspector && m.Grid.TotalRows() > 0 {
		return renderRecordInspector(m.Grid.Columns, m.Grid.SelectedRowData(),
			m.Grid.SelectedRow, m.Grid.TotalRows(), available, height-2, m.InspectorOffset)
	}
	if strings.HasPrefix(m.Input.Value(), "/") {
		return strings.Join(renderCommandPopover(available, height-4, m.Input.Value(), m.CommandPopoverIndex), "\n")
	}
	return ""
}

func overlayOn(base, overlay string, width, height int) string {
	if overlay == "" {
		return base
	}
	lines := strings.Split(strings.TrimRight(overlay, "\n"), "\n")
	lines = lines[:min(max(1, height-2), len(lines))]
	for i, line := range lines {
		lines[i] = ansi.Truncate(line, max(1, width-2), "…")
	}
	overlay = strings.Join(lines, "\n")
	backdrop := lipgloss.NewStyle().Foreground(lipgloss.Color("#405067")).Render(ansi.Strip(base))
	focus := fillSurface(overlay, lipgloss.Width(overlay), BgOverlay)
	return lipgloss.NewCompositor(
		lipgloss.NewLayer(backdrop),
		lipgloss.NewLayer(focus).X(max(0, (width-lipgloss.Width(focus))/2)).Y(max(0, (height-len(lines))/2)).Z(1),
	).Render()
}

type commandPanel struct {
	command string
	output  string
	ok      bool
	offset  int
}

func (p *commandPanel) render(width, height int) string {
	inner := max(1, width-4)
	lines, n := p.viewport(width, height)
	start := min(p.offset, max(0, len(lines)-n))
	end := min(len(lines), start+n)
	head := centerLine(StylePlan.Render(displayCell(p.command)), inner)
	status := StyleSuccess.Render("Complete")
	if !p.ok {
		status = StyleWarning.Render("Action unavailable")
	}
	content := []string{head, centerLine(status, inner), ""}
	content = append(content, lines[start:end]...)
	content = append(content, "", centerLine(StyleMuted.Render("↑/↓  Scroll     Esc  Close"), inner))
	return lipgloss.NewStyle().Border(lipgloss.NormalBorder()).
		BorderForeground(ColorPlan).Padding(0, 1).Width(width).Render(strings.Join(content, "\n"))
}

func (p *commandPanel) viewport(width, height int) ([]string, int) {
	lines := strings.Split(ansi.Hardwrap(displayText(p.output), max(1, width-4), false), "\n")
	return lines, max(1, height-7)
}

func (p *commandPanel) scroll(width, height, delta int) {
	lines, page := p.viewport(width, height)
	last := max(0, len(lines)-page)
	p.offset = min(last, max(0, min(last, p.offset)+delta))
}
