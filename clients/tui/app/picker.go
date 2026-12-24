package app

import (
	"errors"
	"fmt"
	"strings"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/charmbracelet/x/ansi"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// DefaultRankedModels matches the verified free Tier 1 and backup picks
// from docs/evidence/model-matrix/preflight-2026-11-06.md (D-166, D-167).
var DefaultRankedModels = []string{
	"nvidia/nemotron-3-ultra-550b-a55b",
	"stepfun-ai/step-5-preview",
	"poolside/laguna-xs-2.1",
	"nvidia/nemotron-3.5-lightning-30b-a3b",
	"dots-studio/dots-3-note-preview:free",
	"recursive/flint-v1.0:free",
	"cohere/north-mini-code:free",
	"nvidia/nemotron-3.5-bolt-e4b",
}

// ModelPickerState manages the searchable, fixed-height scrollable model picker (Packet 10.13(d)).
type ModelPickerState struct {
	AllModels       []string
	FilterInput     textinput.Model
	FilteredIndices []int
	SelectedIndex   int
	ScrollOffset    int
	VisibleRows     int // Must be 7 rows per Packet 10.13(d)
	Title           string
}

// NewModelPickerState creates an initialized model picker.
func NewModelPickerState(models []string) *ModelPickerState {
	if len(models) == 0 {
		models = DefaultRankedModels
	}

	return newPicker(models, "MODEL SELECTOR", "Type to search models…")
}

func newPicker(items []string, title, placeholder string) *ModelPickerState {
	ti := textinput.New()
	ti.Prompt = ""
	ti.Placeholder = placeholder
	ti.CharLimit = 50
	ti.SetWidth(30)
	ti.Focus()

	indices := make([]int, len(items))
	for i := range items {
		indices[i] = i
	}

	return &ModelPickerState{
		AllModels:       items,
		FilterInput:     ti,
		FilteredIndices: indices,
		SelectedIndex:   0,
		ScrollOffset:    0,
		VisibleRows:     7, // Exactly 7 rows per Packet 10.13(d)
		Title:           title,
	}
}

// Update handles navigation and typing in the model picker.
func (p *ModelPickerState) Update(msg tea.Msg) (selectedModel string, closed bool, cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "esc":
			return "", true, nil

		case "enter":
			if len(p.FilteredIndices) > 0 && p.SelectedIndex >= 0 && p.SelectedIndex < len(p.FilteredIndices) {
				idx := p.FilteredIndices[p.SelectedIndex]
				return p.AllModels[idx], true, nil
			}
			return "", true, nil

		case "up":
			if p.SelectedIndex > 0 {
				p.SelectedIndex--
				if p.SelectedIndex < p.ScrollOffset {
					p.ScrollOffset = p.SelectedIndex
				}
			}
			return "", false, nil

		case "down":
			if p.SelectedIndex < len(p.FilteredIndices)-1 {
				p.SelectedIndex++
				if p.SelectedIndex >= p.ScrollOffset+p.VisibleRows {
					p.ScrollOffset = p.SelectedIndex - p.VisibleRows + 1
				}
			}
			return "", false, nil
		}
	}

	var tiCmd tea.Cmd
	prevVal := p.FilterInput.Value()
	p.FilterInput, tiCmd = p.FilterInput.Update(msg)

	if p.FilterInput.Value() != prevVal {
		p.refilter()
	}

	return "", false, tiCmd
}

func (p *ModelPickerState) refilter() {
	query := strings.ToLower(strings.TrimSpace(p.FilterInput.Value()))
	var matching []int
	for i, m := range p.AllModels {
		if query == "" || strings.Contains(strings.ToLower(m), query) {
			matching = append(matching, i)
		}
	}
	p.FilteredIndices = matching
	p.SelectedIndex = 0
	p.ScrollOffset = 0
}

// Render formats the fixed-height scrollable model picker modal (Packet 10.13(d)).
func (p *ModelPickerState) Render(width int) string {
	return p.render(width, p.VisibleRows+6)
}

func (p *ModelPickerState) render(width, height int) string {
	boxWidth := max(12, min(84, width))
	innerW := boxWidth - 2
	visible := max(1, min(p.VisibleRows, height-6))
	offset := max(p.ScrollOffset, p.SelectedIndex-visible+1)
	offset = min(offset, max(0, len(p.FilteredIndices)-visible))

	headerRight := " ─┐"
	headerLeft := "┌─ " + ansi.Truncate(p.Title, boxWidth-7, "…") + " "
	midFill := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)

	boxLine := func(content string) string {
		content = ansi.Truncate(content, innerW, "…")
		cw := lipgloss.Width(content)
		pad := innerW - cw
		if pad < 0 {
			pad = 0
		}
		return StyleMuted.Render("│") + content + strings.Repeat(" ", pad) + StyleMuted.Render("│")
	}

	var lines []string
	input := p.FilterInput
	input.SetWidth(max(1, innerW-10))
	lines = append(lines, StylePrimaryBold.Render(headerLeft)+StyleMuted.Render(strings.Repeat("─", midFill)+headerRight))
	lines = append(lines, boxLine("  "+StyleSecondary.Render("Filter: ")+StylePrimary.Render(input.View())))
	lines = append(lines, StyleMuted.Render("├"+strings.Repeat("─", innerW)+"┤"))

	totalFiltered := len(p.FilteredIndices)
	if totalFiltered == 0 {
		emptyText := "(no models matching filter)"
		if p.Title == "DATABASE CONNECTIONS" {
			emptyText = "No matching profiles. Configure UNSQL_CONNECTION_PROFILES locally."
		}
		lines = append(lines, boxLine("  "+StyleMuted.Render(emptyText)))
		for i := 1; i < visible; i++ {
			lines = append(lines, boxLine(""))
		}
	} else {
		for r := 0; r < visible; r++ {
			itemIdx := offset + r
			if itemIdx < totalFiltered {
				actualIdx := p.FilteredIndices[itemIdx]
				modelName := displayCell(p.AllModels[actualIdx])

				if itemIdx == p.SelectedIndex {
					rowText := fmt.Sprintf(" > [%d/%d] %s", itemIdx+1, totalFiltered, modelName)
					lines = append(lines, boxLine(" "+StylePeachPill.Width(innerW-1).Render(ansi.Truncate(rowText, innerW-1, "…"))))
				} else {
					rowText := fmt.Sprintf("   [%d/%d] %s", itemIdx+1, totalFiltered, modelName)
					lines = append(lines, boxLine(StylePrimary.Render(rowText)))
				}
			} else {
				lines = append(lines, boxLine(""))
			}
		}
	}

	lines = append(lines, StyleMuted.Render("├"+strings.Repeat("─", innerW)+"┤"))
	posMsg := fmt.Sprintf("Scroll: [%d-%d of %d]",
		offset+1, min(offset+visible, totalFiltered), totalFiltered)
	if totalFiltered == 0 {
		posMsg = "Scroll: [0 of 0]"
	}
	footerLine := "Esc  Cancel"
	if innerW >= 34 {
		footerLine = posMsg + "  ·  Esc  Cancel"
	}
	lines = append(lines, boxLine(StyleMuted.Render(footerLine)))
	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", innerW)+"┘"))

	return strings.Join(lines, "\n")
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func sendSwitchModelCmd(sess session.Session, modelID string) tea.Cmd {
	provider := "nvidia"
	if strings.Contains(modelID, ":free") || strings.Contains(modelID, "dots") || strings.Contains(modelID, "recursive") || strings.Contains(modelID, "cohere") {
		provider = "openrouter"
	}

	return func() tea.Msg {
		frame := &protocol.SwitchModelFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "switch_model",
			Provider:      provider,
			Model:         modelID,
		}
		return sendFrame(sess, frame)
	}
}

// ConnectionConfig holds connection parameters with strict secret reference enforcement (D-33).
type ConnectionConfig struct {
	Engine       string
	Database     string
	SecretRef    *string
	ConnectionID string
}

// ConnectionFormState manages declarative connection configuration with strict secret reference enforcement (D-33).
type ConnectionFormState struct {
	EngineInput    textinput.Model
	DatabaseInput  textinput.Model
	SecretRefInput textinput.Model
	ActiveField    int // 0: Engine, 1: Database, 2: SecretRef
	ErrorMessage   string
}

// NewConnectionFormState creates an initialized connection form.
func NewConnectionFormState(currentEngine, currentDB string) *ConnectionFormState {
	eInput := textinput.New()
	eInput.Prompt = ""
	eInput.Placeholder = "sqlite, postgres, duckdb, oracle, mysql..."
	eInput.SetValue(currentEngine)
	eInput.Focus()

	dInput := textinput.New()
	dInput.Prompt = ""
	dInput.Placeholder = "database name or path..."
	dInput.SetValue(currentDB)

	sInput := textinput.New()
	sInput.Prompt = ""
	sInput.Placeholder = "env:NAME or keyring:NAME (no plaintext secrets, D-33)"
	sInput.SetWidth(45)

	return &ConnectionFormState{
		EngineInput:    eInput,
		DatabaseInput:  dInput,
		SecretRefInput: sInput,
		ActiveField:    0,
	}
}

// Update handles navigation and text entry across connection fields.
func (c *ConnectionFormState) Update(msg tea.Msg) (cfg *ConnectionConfig, closed bool, cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "esc":
			return nil, true, nil

		case "tab", "down":
			c.ActiveField = (c.ActiveField + 1) % 3
			c.focusActive()
			return nil, false, nil

		case "shift+tab", "up":
			c.ActiveField = (c.ActiveField + 2) % 3
			c.focusActive()
			return nil, false, nil

		case "enter":
			engine := strings.TrimSpace(c.EngineInput.Value())
			if engine == "" {
				engine = "sqlite"
			}
			database := strings.TrimSpace(c.DatabaseInput.Value())
			if database == "" {
				c.ErrorMessage = "Database name or path is required"
				return nil, false, nil
			}

			secretRefText := strings.TrimSpace(c.SecretRefInput.Value())
			var secretRef *string
			if secretRefText != "" {
				if !strings.HasPrefix(secretRefText, "env:") && !strings.HasPrefix(secretRefText, "keyring:") {
					c.ErrorMessage = "Secret must be a reference starting with 'env:' or 'keyring:' (D-33). Raw secrets are forbidden."
					return nil, false, nil
				}
				secretRef = &secretRefText
			}

			cfg := &ConnectionConfig{
				Engine:       engine,
				Database:     database,
				SecretRef:    secretRef,
				ConnectionID: generateID("con"),
			}
			return cfg, true, nil
		}
	}

	var tiCmd tea.Cmd
	switch c.ActiveField {
	case 0:
		c.EngineInput, tiCmd = c.EngineInput.Update(msg)
	case 1:
		c.DatabaseInput, tiCmd = c.DatabaseInput.Update(msg)
	case 2:
		c.SecretRefInput, tiCmd = c.SecretRefInput.Update(msg)
	}

	return nil, false, tiCmd
}

func (c *ConnectionFormState) focusActive() {
	c.EngineInput.Blur()
	c.DatabaseInput.Blur()
	c.SecretRefInput.Blur()
	switch c.ActiveField {
	case 0:
		c.EngineInput.Focus()
	case 1:
		c.DatabaseInput.Focus()
	case 2:
		c.SecretRefInput.Focus()
	}
}

// Render formats the connection form dialog with Lip Gloss v2 square modal borders.
func (c *ConnectionFormState) Render(width int) string {
	boxWidth := width
	if boxWidth < 58 {
		boxWidth = 58
	}
	if boxWidth > 86 {
		boxWidth = 86
	}
	innerW := boxWidth - 2

	headerLeft := "┌─ DATABASE CONNECTION SETUP (D-33, D-168) "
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

	cursorE, cursorD, cursorS := "   ", "   ", "   "
	switch c.ActiveField {
	case 0:
		cursorE = StylePlan.Render(" > ")
	case 1:
		cursorD = StylePlan.Render(" > ")
	case 2:
		cursorS = StylePlan.Render(" > ")
	}

	var lines []string
	lines = append(lines, StylePrimaryBold.Render(headerLeft)+StyleMuted.Render(strings.Repeat("─", midFill)+headerRight))
	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine(cursorE+StyleSecondary.Render("Engine:    ")+StylePrimary.Render(c.EngineInput.View())))
	lines = append(lines, boxLine(cursorD+StyleSecondary.Render("Database:  ")+StylePrimary.Render(c.DatabaseInput.View())))
	lines = append(lines, boxLine(cursorS+StyleSecondary.Render("Secret:    ")+StylePrimary.Render(c.SecretRefInput.View())))

	if c.ErrorMessage != "" {
		lines = append(lines, boxLine(""))
		lines = append(lines, boxLine("  "+StyleDangerBold.Render("[!] "+c.ErrorMessage)))
	}

	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine("  "+StyleSecondary.Render("Note: Client stores zero credentials. Secret values must be env:VAR or keyring:NAME.")))
	lines = append(lines, StyleMuted.Render("├"+strings.Repeat("─", innerW)+"┤"))
	lines = append(lines, boxLine("  "+StyleMuted.Render("(tab/up/down: switch field | enter: connect | esc: cancel)")))
	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", innerW)+"┘"))

	return strings.Join(lines, "\n")
}

func sendSwitchConnectionCmd(sess session.Session, connectionID string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.SwitchConnectionFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "switch_connection",
			ConnectionID:  connectionID,
		}
		return sendFrame(sess, frame)
	}
}

// ValidateZeroSecretFields verifies that no plaintext secret is present in connection config or frames (D-33).
func ValidateZeroSecretFields(cfg *ConnectionConfig) error {
	if cfg.SecretRef != nil {
		val := *cfg.SecretRef
		if !strings.HasPrefix(val, "env:") && !strings.HasPrefix(val, "keyring:") {
			return errors.New("forbidden plaintext secret detected: SecretRef must use env: or keyring:")
		}
	}
	return nil
}

// ExportRequest holds the query and output filename confirmed in the export dialog.
type ExportRequest struct {
	Query    string
	Filename string
}

// ExportDialogState manages the interactive pop-up dialog asking which query to export to CSV (Packet 9.7, D-99).
type ExportDialogState struct {
	QueryInput   textinput.Model
	FileInput    textinput.Model
	ActiveField  int // 0: Query, 1: Filename
	ErrorMessage string
}

// NewExportDialogState creates an initialized export query dialog.
func NewExportDialogState(defaultQuery, defaultFilename string) *ExportDialogState {
	if defaultFilename == "" {
		defaultFilename = "export.csv"
	}

	qInput := textinput.New()
	qInput.Prompt = ""
	qInput.Placeholder = "SELECT query to export (e.g. SELECT * FROM users)..."
	qInput.CharLimit = 1000
	qInput.SetWidth(54)
	if defaultQuery != "" {
		qInput.SetValue(defaultQuery)
	}
	qInput.Focus()

	fInput := textinput.New()
	fInput.Prompt = ""
	fInput.Placeholder = "export.csv (relative filename inside exports/)"
	fInput.CharLimit = 100
	fInput.SetWidth(30)
	fInput.SetValue(defaultFilename)

	return &ExportDialogState{
		QueryInput:  qInput,
		FileInput:   fInput,
		ActiveField: 0,
	}
}

// Update handles navigation and text entry across export dialog fields.
func (e *ExportDialogState) Update(msg tea.Msg) (req *ExportRequest, closed bool, cmd tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		switch msg.String() {
		case "esc":
			return nil, true, nil

		case "tab", "down":
			e.ActiveField = (e.ActiveField + 1) % 2
			e.focusActive()
			return nil, false, nil

		case "shift+tab", "up":
			e.ActiveField = (e.ActiveField + 1) % 2
			e.focusActive()
			return nil, false, nil

		case "enter":
			query := strings.TrimSpace(e.QueryInput.Value())
			if query == "" {
				e.ErrorMessage = "Query is required to export (must be a SELECT statement)"
				return nil, false, nil
			}

			filename := strings.TrimSpace(e.FileInput.Value())
			if filename == "" {
				filename = "export.csv"
			}
			if !strings.HasSuffix(strings.ToLower(filename), ".csv") && !strings.HasSuffix(strings.ToLower(filename), ".json") {
				filename += ".csv"
			}

			return &ExportRequest{
				Query:    query,
				Filename: filename,
			}, true, nil
		}
	}

	var tiCmd tea.Cmd
	switch e.ActiveField {
	case 0:
		e.QueryInput, tiCmd = e.QueryInput.Update(msg)
	case 1:
		e.FileInput, tiCmd = e.FileInput.Update(msg)
	}

	return nil, false, tiCmd
}

func (e *ExportDialogState) focusActive() {
	e.QueryInput.Blur()
	e.FileInput.Blur()
	switch e.ActiveField {
	case 0:
		e.QueryInput.Focus()
	case 1:
		e.FileInput.Focus()
	}
}

// Render formats the export query popup dialog with Lip Gloss v2 square modal borders.
func (e *ExportDialogState) Render(width int) string {
	boxWidth := width
	if boxWidth < 58 {
		boxWidth = 58
	}
	if boxWidth > 86 {
		boxWidth = 86
	}
	innerW := boxWidth - 2

	headerLeft := "┌─ EXPORT QUERY TO CSV (Packet 9.7, D-99) "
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

	cursorQ, cursorF := "   ", "   "
	switch e.ActiveField {
	case 0:
		cursorQ = StylePlan.Render(" > ")
	case 1:
		cursorF = StylePlan.Render(" > ")
	}

	var lines []string
	lines = append(lines, StylePrimaryBold.Render(headerLeft)+StyleMuted.Render(strings.Repeat("─", midFill)+headerRight))
	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine(cursorQ+StyleSecondary.Render("Query:    ")+StylePrimary.Render(e.QueryInput.View())))
	lines = append(lines, boxLine(cursorF+StyleSecondary.Render("Filename: ")+StylePrimary.Render(e.FileInput.View())))

	if e.ErrorMessage != "" {
		lines = append(lines, boxLine(""))
		lines = append(lines, boxLine("  "+StyleDangerBold.Render("[!] "+e.ErrorMessage)))
	}

	lines = append(lines, boxLine(""))
	lines = append(lines, boxLine("  "+StyleSecondary.Render("Note: Safe export neutralizes formula cells, redacts sensitive columns,")))
	lines = append(lines, boxLine("  "+StyleSecondary.Render("and saves exclusively under user exports directory.")))
	lines = append(lines, StyleMuted.Render("├"+strings.Repeat("─", innerW)+"┤"))
	lines = append(lines, boxLine("  "+StyleMuted.Render("(tab/up/down: switch field | enter: export | esc: cancel)")))
	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", innerW)+"┘"))

	return strings.Join(lines, "\n")
}
