package app

import (
	tea "charm.land/bubbletea/v2"
)

// View renders the complete terminal UI screen for the Bubble Tea v2 runtime.
// Adheres strictly to HOMESCREEN.md (Stage 1) and EXECUTION.md (Stage 2).
func (m Model) View() tea.View {
	width := m.Width
	if width <= 0 {
		width = 80
	}
	height := m.Height
	if height <= 0 {
		height = 24
	}

	var content string
	if m.Stage == StageHome {
		content = m.RenderHomeScreen(width, height)
	} else {
		// Stage 2: Post-Query Workstation Screen
		content = m.RenderWorkstation(width, height)
	}

	v := tea.NewView(overlayOn(content, m.overlay(width, height), width, height))
	v.AltScreen = true // Alternate screen buffer invariant (D-168, HOMESCREEN.md §1.1, EXECUTION.md §1.1)
	v.BackgroundColor = BgTerminal
	v.WindowTitle = "UNSQL"
	return v
}
