package app

import (
	"fmt"
	"image/color"
	"strings"

	"charm.land/lipgloss/v2"
)

// SlashCommandItem defines an entry in the anchored "/" command autocomplete popover.
type SlashCommandItem struct {
	Command     string
	Description string
}

// DefaultSlashCommands lists the primary UNSQL slash commands for the anchored popover (HOMESCREEN.md §5.2).
var DefaultSlashCommands = []SlashCommandItem{
	{Command: "/connect", Description: "Switch database engine or connection target"},
	{Command: "/model", Description: "Select reasoning model and view probe latency rankings"},
	{Command: "/schema", Description: "Introspect tables, foreign keys, and relationships"},
	{Command: "/tables", Description: "List all tables, views, and row counts in active schema"},
	{Command: "/describe", Description: "Inspect column types, nullable flags, and primary keys"},
	{Command: "/undo", Description: "Rollback previous transactional mutation"},
	{Command: "/explain", Description: "Inspect query cost tree without mutating"},
	{Command: "/export", Description: "Export SELECT query results safely to CSV"},
	{Command: "/mode", Description: "Toggle workflow mode between Plan and Build"},
	{Command: "/help", Description: "Display inline keyboard shortcuts and command reference"},
	{Command: "/exit", Description: "Close session and restore terminal screen"},
	{Command: "/connections", Description: "List configured profiles"},
	{Command: "/use", Description: "Activate a configured profile by name"},
	{Command: "/disconnect", Description: "Close the active database connection"},
	{Command: "/triggers", Description: "Show trigger metadata"},
	{Command: "/routines", Description: "Show routine metadata"},
	{Command: "/sequences", Description: "Show sequence metadata"},
	{Command: "/source", Description: "Inspect an object definition"},
	{Command: "/errors", Description: "Show the last execution error"},
	{Command: "/audit", Description: "Inspect this session's audit events"},
	{Command: "/plan", Description: "Review a saved or proposed plan"},
	{Command: "/report", Description: "Read a saved turn report"},
	{Command: "/init", Description: "Set up project guidance"},
	{Command: "/trust-function", Description: "Review native function use"},
	{Command: "/more", Description: "Show the next result page"},
	{Command: "/prev", Description: "Show the previous result page"},
	{Command: "/clear", Description: "Clear the displayed workspace"},
}

func isSlashAlias(input string) bool {
	switch strings.ToLower(input) {
	case "/conn", "/connection", "/session", "/models", "/to-csv", "/to_csv", "/quit", "/list", "/functions":
		return true
	}
	return false
}

// FilterSlashCommands returns the subset of slash commands matching the current "/" input prefix.
func FilterSlashCommands(inputVal string) []SlashCommandItem {
	q := strings.ToLower(strings.TrimSpace(inputVal))
	if !strings.HasPrefix(q, "/") {
		return nil
	}
	parts := strings.Fields(q)
	prefix := q
	if len(parts) > 0 {
		prefix = parts[0]
	}
	var matched []SlashCommandItem
	for _, item := range DefaultSlashCommands {
		if prefix == "/" || strings.HasPrefix(strings.ToLower(item.Command), prefix) {
			if item.Command == prefix {
				matched = append([]SlashCommandItem{item}, matched...)
			} else {
				matched = append(matched, item)
			}
		}
	}
	return matched
}

func formatEngineTarget(m Model) (string, color.Color, string) {
	if m.State == StateConnecting {
		return "○", FgMuted, "Connecting to core UI server..."
	}
	if m.State == StateDisconnected {
		return "○", ColorDanger, "Core disconnected"
	}
	if m.HandshakeDone && m.DatabaseName == "(none)" {
		return "○", ColorWarning, "Database disconnected · /connect to attach"
	}

	name := map[string]string{
		"oracle": "Oracle", "sqlite": "SQLite", "postgres": "PostgreSQL",
		"mysql": "MySQL", "mariadb": "MariaDB", "duckdb": "DuckDB",
		"mssql": "SQL Server", "db2": "IBM Db2", "clickhouse": "ClickHouse",
		"snowflake": "Snowflake", "access": "Microsoft Access",
	}[strings.ToLower(m.EngineName)]
	if name == "" {
		name = strings.TrimSpace(m.EngineName)
	}
	if name == "" {
		name = "Connected"
	}
	if m.EngineVersion != "" {
		name += " " + m.EngineVersion
	}
	return "●", ColorSuccess, name + "  /  " + m.DatabaseName
}

// renderCommandPopover renders the OpenCode-style anchored command autocomplete popover
// with warm peach/salmon (#FFB088) selection highlight (HOMESCREEN.md §5.2).
func renderCommandPopover(boxWidth, rows int, inputVal string, selectedIdx int) []string {
	if boxWidth < 48 {
		boxWidth = 48
	}
	matched := FilterSlashCommands(inputVal)
	if len(matched) == 0 {
		return nil
	}
	if selectedIdx < 0 {
		selectedIdx = 0
	}
	if selectedIdx >= len(matched) {
		selectedIdx = len(matched) - 1
	}

	headerLeft := "┌─ Commands "
	headerRight := " [↑/↓] Navigate · [Tab] Complete ─┐"
	midDashes := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
	if midDashes < 1 {
		headerRight = " ─┐"
		midDashes = boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
		if midDashes < 1 {
			midDashes = 1
		}
	}

	var lines []string
	lines = append(lines, StyleMuted.Render(headerLeft+strings.Repeat("─", midDashes)+headerRight))

	innerW := boxWidth - 2
	count := min(len(matched), max(1, rows-3))
	start := min(max(0, selectedIdx-count+1), len(matched)-count)
	for i := start; i < start+count; i++ {
		item := matched[i]
		cmdCol := fmt.Sprintf("  %-11s ", item.Command)
		descText := item.Description
		maxDesc := innerW - len(cmdCol) - 1
		if maxDesc > 0 && len(descText) > maxDesc {
			descText = descText[:maxDesc]
		}
		rowRawLen := len(cmdCol) + lipgloss.Width(descText)
		pad := innerW - rowRawLen
		if pad < 0 {
			pad = 0
		}

		if i == selectedIdx {
			// OpenCode signature solid warm peach highlight bar (#FFB088) with dark text
			fullRow := cmdCol + descText + strings.Repeat(" ", pad)
			styledRow := StylePeachPill.Render(fullRow)
			lines = append(lines, StyleMuted.Render("│")+styledRow+StyleMuted.Render("│"))
		} else {
			overlayCmd := lipgloss.NewStyle().Foreground(FgPrimary).Background(BgOverlay).Bold(true).Render(cmdCol)
			overlayDesc := lipgloss.NewStyle().Foreground(FgSecondary).Background(BgOverlay).Render(descText + strings.Repeat(" ", pad))
			lines = append(lines, StyleMuted.Render("│")+overlayCmd+overlayDesc+StyleMuted.Render("│"))
		}
	}

	lines = append(lines, StyleMuted.Render("└"+strings.Repeat("─", boxWidth-2)+"┘"))
	return lines
}
