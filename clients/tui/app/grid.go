package app

import (
	"fmt"
	"strconv"
	"strings"
	"unicode"

	"charm.land/lipgloss/v2"
)

func displayCell(cell any) string {
	if cell == nil {
		return "NULL"
	}
	var text strings.Builder
	for _, r := range fmt.Sprint(cell) {
		if unicode.IsControl(r) {
			escaped := strconv.QuoteRuneToASCII(r)
			text.WriteString(escaped[1 : len(escaped)-1])
		} else {
			text.WriteRune(r)
		}
	}
	return text.String()
}

// GridModel manages the 2D windowed tabular result view (Packet 10.10, EXECUTION.md).
type GridModel struct {
	Columns      []string
	Rows         [][]string
	ColOffset    int // Horizontal column window start (0-based)
	RowOffset    int // Vertical row window start (0-based)
	SelectedRow  int // Currently highlighted row cursor index (0-based)
	VisibleRows  int // Number of rows to show per page (default 7 per EXECUTION.md)
	VisibleCols  int // Number of columns visible in current viewport
	HasFocus     bool
	WorkflowMode string // "plan" vs "build"
}

// NewGridModel creates an initialized GridModel.
func NewGridModel(columns []string, rows [][]string, mode string) GridModel {
	if mode == "" {
		mode = "plan"
	}
	return GridModel{
		Columns:      columns,
		Rows:         rows,
		ColOffset:    0,
		RowOffset:    0,
		SelectedRow:  0,
		VisibleRows:  7, // Standard 7 visible rows per EXECUTION.md §3.1
		VisibleCols:  6,
		HasFocus:     false,
		WorkflowMode: mode,
	}
}

// TotalRows returns total number of data rows.
func (g GridModel) TotalRows() int {
	return len(g.Rows)
}

// TotalCols returns total number of columns.
func (g GridModel) TotalCols() int {
	return len(g.Columns)
}

// PanLeft shifts visible column window left by 1.
func (g *GridModel) PanLeft() {
	if g.ColOffset > 0 {
		g.ColOffset--
	}
}

// PanRight shifts visible column window right by 1.
func (g *GridModel) PanRight() {
	if g.ColOffset+1 < len(g.Columns) {
		g.ColOffset++
	}
}

// CursorUp moves the row selection cursor up by 1.
func (g *GridModel) CursorUp() {
	if g.SelectedRow > 0 {
		g.SelectedRow--
		if g.SelectedRow < g.RowOffset {
			g.RowOffset = g.SelectedRow
		}
	}
}

// CursorDown moves the row selection cursor down by 1.
func (g *GridModel) CursorDown() {
	if g.SelectedRow+1 < len(g.Rows) {
		g.SelectedRow++
		if g.SelectedRow >= g.RowOffset+g.VisibleRows {
			g.RowOffset = g.SelectedRow - g.VisibleRows + 1
		}
	}
}

// PageUp scrolls up by a full page.
func (g *GridModel) PageUp() {
	g.RowOffset -= g.VisibleRows
	if g.RowOffset < 0 {
		g.RowOffset = 0
	}
	g.SelectedRow = g.RowOffset
}

// PageDown scrolls down by a full page.
func (g *GridModel) PageDown() {
	maxOffset := len(g.Rows) - g.VisibleRows
	if maxOffset < 0 {
		maxOffset = 0
	}
	g.RowOffset += g.VisibleRows
	if g.RowOffset > maxOffset {
		g.RowOffset = maxOffset
	}
	g.SelectedRow = g.RowOffset
}

// Home jumps to Row 0, Col 0.
func (g *GridModel) Home() {
	g.ColOffset = 0
	g.RowOffset = 0
	g.SelectedRow = 0
}

// End jumps to bottom row.
func (g *GridModel) End() {
	maxOffset := len(g.Rows) - g.VisibleRows
	if maxOffset < 0 {
		maxOffset = 0
	}
	g.RowOffset = maxOffset
	if len(g.Rows) > 0 {
		g.SelectedRow = len(g.Rows) - 1
	}
}

// SelectedRowData returns the values of the currently selected row, or nil.
func (g GridModel) SelectedRowData() []string {
	if g.SelectedRow >= 0 && g.SelectedRow < len(g.Rows) {
		return g.Rows[g.SelectedRow]
	}
	return nil
}

// Render returns the 2D windowed tabular view using 3ch whitespace column separation,
// strictly right-aligned numeric/currency columns, semantic status glyphs, and zero vertical fences.
// Performs O(visible_rows * visible_cols) work so 100,000+ row sets render instantaneously.
func (g *GridModel) Render(availWidth int) string {
	if len(g.Columns) == 0 {
		return "  " + StyleMuted.Render("(empty result set)") + "\n"
	}

	totalCols := len(g.Columns)
	totalRows := len(g.Rows)

	if g.ColOffset < 0 {
		g.ColOffset = 0
	}
	if g.ColOffset >= totalCols && totalCols > 0 {
		g.ColOffset = totalCols - 1
	}

	if g.RowOffset < 0 {
		g.RowOffset = 0
	}
	if g.RowOffset >= totalRows && totalRows > 0 {
		g.RowOffset = totalRows - 1
	}

	visRowsLimit := g.VisibleRows
	if visRowsLimit <= 0 {
		visRowsLimit = 7
	}

	endRow := totalRows
	if g.RowOffset+visRowsLimit < endRow {
		endRow = g.RowOffset + visRowsLimit
	}
	windowRows := g.Rows[g.RowOffset:endRow]

	// Determine which columns fit in availWidth starting at ColOffset
	var fittedCols []int
	currentW := 0
	cursorPrefixLen := 2 // "  " or "▶ "

	for c := g.ColOffset; c < totalCols; c++ {
		colName := g.Columns[c]
		colW := lipgloss.Width(colName)

		for _, row := range windowRows {
			if c < len(row) {
				cw := lipgloss.Width(row[c])
				if cw > colW {
					colW = cw
				}
			}
		}
		if colW < 1 {
			colW = 1
		}

		addedW := colW
		if len(fittedCols) > 0 {
			addedW += 3 // 3ch whitespace gap between columns (EXECUTION.md §1.3)
		}

		if len(fittedCols) > 0 && availWidth > 40 && currentW+cursorPrefixLen+addedW > availWidth {
			break
		}

		fittedCols = append(fittedCols, c)
		currentW += addedW
	}

	if len(fittedCols) == 0 && totalCols > 0 {
		fittedCols = append(fittedCols, g.ColOffset)
	}
	g.VisibleCols = len(fittedCols)

	visColWidths := make([]int, len(fittedCols))
	visIsNumeric := make([]bool, len(fittedCols))
	visIsLeftAnchoredID := make([]bool, len(fittedCols))

	for i, c := range fittedCols {
		colW := lipgloss.Width(g.Columns[c])
		for _, row := range windowRows {
			if c < len(row) {
				cw := lipgloss.Width(row[c])
				if cw > colW {
					colW = cw
				}
			}
		}
		if colW < 1 {
			colW = 1
		}
		visColWidths[i] = colW
		upperCol := strings.ToUpper(strings.TrimSpace(g.Columns[c]))
		if upperCol == "ID" && i == 0 {
			// Primary ID column is left-anchored per EXECUTION.md §4.5
			visIsLeftAnchoredID[i] = true
			visIsNumeric[i] = false
		} else {
			visIsNumeric[i] = isNumericColumn(g.Columns[c], windowRows, c)
		}
	}

	var b strings.Builder

	// 1. Header Row (Muted Steel FgSecondary, 3ch whitespace gaps)
	b.WriteString("  ")
	for i, c := range fittedCols {
		if i > 0 {
			b.WriteString("   ")
		}
		colName := g.Columns[c]
		w := visColWidths[i]
		pad := w - lipgloss.Width(colName)
		if pad < 0 {
			pad = 0
		}

		var formattedHeader string
		if visIsNumeric[i] && !visIsLeftAnchoredID[i] {
			formattedHeader = strings.Repeat(" ", pad) + colName
		} else {
			formattedHeader = colName + strings.Repeat(" ", pad)
		}
		b.WriteString(StyleSecondaryBold.Render(formattedHeader))
	}
	b.WriteString("\n")

	// 2. Top Hairline Divider Rule (─)
	tableContentWidth := 0
	for i, w := range visColWidths {
		if i > 0 {
			tableContentWidth += 3
		}
		tableContentWidth += w
	}
	if tableContentWidth < 24 {
		tableContentWidth = 24
	}
	b.WriteString("  ")
	b.WriteString(StyleMuted.Render(strings.Repeat("─", tableContentWidth)))
	b.WriteString("\n")

	// 3. Windowed Data Rows
	cursorStyle := AccentStyle(g.WorkflowMode)

	for rIdx, row := range windowRows {
		actualRowIdx := g.RowOffset + rIdx
		isSelected := g.HasFocus && (actualRowIdx == g.SelectedRow)

		if isSelected {
			b.WriteString(cursorStyle.Render("▶ "))
		} else {
			b.WriteString("  ")
		}

		for i, c := range fittedCols {
			if i > 0 {
				b.WriteString("   ")
			}
			val := ""
			if c < len(row) {
				val = row[c]
			}
			w := visColWidths[i]
			pad := w - lipgloss.Width(val)
			if pad < 0 {
				pad = 0
			}

			var cellText string
			if visIsNumeric[i] && !visIsLeftAnchoredID[i] {
				cellText = strings.Repeat(" ", pad) + val
			} else {
				cellText = val + strings.Repeat(" ", pad)
			}

			b.WriteString(formatStatusCell(cellText, isSelected, g.WorkflowMode))
		}
		b.WriteString("\n")
	}

	// 4. Bottom Hairline Divider Rule (─)
	b.WriteString("  ")
	b.WriteString(StyleMuted.Render(strings.Repeat("─", tableContentWidth)))
	b.WriteString("\n")

	// 5. 2D Navigation Tracker (EXECUTION.md §4.6)
	colStart := g.ColOffset + 1
	colEnd := g.ColOffset + len(fittedCols)
	rowStart := g.RowOffset + 1
	rowEnd := endRow
	if totalRows == 0 {
		rowStart = 0
		rowEnd = 0
	}

	navTracker := fmt.Sprintf("Cols %d–%d of %d [◀/▶] · Rows %d–%d of %d [▲/▼]",
		colStart, colEnd, totalCols, rowStart, rowEnd, totalRows)
	if totalRows > len(windowRows) {
		navTracker += fmt.Sprintf(" (showing rows %d-%d of %d; PgUp/PgDn to page)", rowStart, rowEnd, totalRows)
	}

	actionsHint := "[Enter] Inspect · [x] Export"
	spacePad := tableContentWidth - lipgloss.Width(navTracker) - lipgloss.Width(actionsHint)
	if spacePad < 2 {
		spacePad = 2
	}

	b.WriteString("  ")
	b.WriteString(StyleMuted.Render(navTracker))
	b.WriteString(strings.Repeat(" ", spacePad))
	b.WriteString(StyleMuted.Render(actionsHint))
	b.WriteString("\n")

	return b.String()
}

// formatStatusCell highlights semantic status indicators (● active, ○ completed, ▲ pending).
func formatStatusCell(text string, isSelected bool, mode string) string {
	trimmed := strings.ToLower(strings.TrimSpace(text))
	switch {
	case strings.Contains(text, "●"):
		return strings.Replace(text, "●", StyleSuccess.Render("●"), 1)
	case strings.Contains(text, "▲"):
		return strings.Replace(text, "▲", StyleWarning.Render("▲"), 1)
	case strings.Contains(text, "○"):
		return strings.Replace(text, "○", StyleSecondary.Render("○"), 1)
	case trimmed == "active":
		return strings.Replace(text, "active", StyleSuccess.Render("●")+" "+StylePrimary.Render("active"), 1)
	case trimmed == "pending":
		return strings.Replace(text, "pending", StyleWarning.Render("▲")+" "+StylePrimary.Render("pending"), 1)
	case trimmed == "completed":
		return strings.Replace(text, "completed", StyleSecondary.Render("○")+" "+StyleSecondary.Render("completed"), 1)
	}
	if isSelected {
		return StylePrimaryBold.Render(text)
	}
	return StylePrimary.Render(text)
}

// isNumericColumn detects whether a column contains numeric, integer, or financial values.
func isNumericColumn(colName string, sampleRows [][]string, colIdx int) bool {
	upper := strings.ToUpper(strings.TrimSpace(colName))
	switch upper {
	case "TOTAL", "TAX", "DISCOUNT", "REVENUE", "PRICE", "AMOUNT",
		"ITEMS", "ITEMS_COUNT", "COUNT", "QTY", "QUANTITY", "SALARY",
		"COST", "BALANCE", "SUM", "AVG", "MIN", "MAX":
		return true
	case "ORDER #", "ORDER_NUM", "CREATED AT", "CREATED_AT", "FULFILLED_AT",
		"STATUS", "CUSTOMER", "NAME", "EMAIL", "CITY", "COUNTRY", "CARRIER", "TRACKING_NO", "PAY_METHOD":
		return false
	}

	numericHits := 0
	checked := 0
	for i := 0; i < len(sampleRows) && i < 15; i++ {
		if colIdx < len(sampleRows[i]) {
			val := strings.TrimSpace(sampleRows[i][colIdx])
			if val != "" {
				checked++
				if isNumericValue(val) {
					numericHits++
				}
			}
		}
	}
	return checked > 0 && (float64(numericHits)/float64(checked) >= 0.8)
}

// isNumericValue tests if a string value represents a pure number or currency amount.
func isNumericValue(val string) bool {
	s := strings.TrimSpace(val)
	if s == "" {
		return false
	}
	s = strings.TrimPrefix(s, "$")
	s = strings.TrimPrefix(s, "€")
	s = strings.TrimPrefix(s, "£")
	s = strings.TrimPrefix(s, "+")
	s = strings.TrimPrefix(s, "-")
	s = strings.TrimSpace(s)
	s = strings.ReplaceAll(s, ",", "")
	s = strings.TrimSuffix(s, "%")
	if s == "" {
		return false
	}
	for _, r := range s {
		if (r < '0' || r > '9') && r != '.' {
			return false
		}
	}
	return true
}

// RenderRecordInspector renders the centered 2-column Key-Value Record Inspector modal
// on elevated surface #1A1D24 (EXECUTION.md §3.3).
func RenderRecordInspector(columns []string, row []string, rowIndex, totalRows, width int) string {
	boxWidth := width - 6
	if boxWidth < 56 {
		boxWidth = 56
	}
	if boxWidth > 88 {
		boxWidth = 88
	}
	innerW := boxWidth - 2

	headerLeft := fmt.Sprintf("┌─ Order Details: Row %d of %d ", rowIndex+1, totalRows)
	headerRight := " [Esc] Close · [y] Copy ─┐"
	midFill := boxWidth - lipgloss.Width(headerLeft) - lipgloss.Width(headerRight)
	if midFill < 1 {
		midFill = 1
	}

	overlayBg := lipgloss.NewStyle().Background(BgOverlay)
	overlayKey := lipgloss.NewStyle().Foreground(FgSecondary).Background(BgOverlay)
	overlayVal := lipgloss.NewStyle().Foreground(FgPrimary).Background(BgOverlay).Bold(true)
	overlayHint := lipgloss.NewStyle().Foreground(FgMuted).Background(BgOverlay)

	var b strings.Builder
	b.WriteString(StyleMuted.Render(headerLeft + strings.Repeat("─", midFill) + headerRight))
	b.WriteString("\n")

	blankOverlayRow := StyleMuted.Render("│") + overlayBg.Render(strings.Repeat(" ", innerW)) + StyleMuted.Render("│\n")
	b.WriteString(blankOverlayRow)

	half := (len(columns) + 1) / 2
	leftCols := columns[:half]
	rightCols := columns[half:]
	colHalfW := (innerW - 4) / 2

	for i := 0; i < half; i++ {
		leftKey := leftCols[i] + ":"
		leftVal := ""
		if i < len(row) {
			leftVal = row[i]
		}
		if len(leftVal) > colHalfW-16 && colHalfW > 18 {
			leftVal = leftVal[:colHalfW-16]
		}
		leftKeyFormatted := fmt.Sprintf("%-15s ", leftKey)
		leftPad := colHalfW - len(leftKeyFormatted) - lipgloss.Width(leftVal)
		if leftPad < 1 {
			leftPad = 1
		}
		leftCell := overlayBg.Render("  ") +
			overlayKey.Render(leftKeyFormatted) +
			overlayVal.Render(leftVal) +
			overlayBg.Render(strings.Repeat(" ", leftPad))

		rightCell := ""
		rightRawW := 0
		if i < len(rightCols) {
			rightKey := rightCols[i] + ":"
			rightVal := ""
			if half+i < len(row) {
				rightVal = row[half+i]
			}
			if len(rightVal) > colHalfW-16 && colHalfW > 18 {
				rightVal = rightVal[:colHalfW-16]
			}
			rightKeyFormatted := fmt.Sprintf("%-15s ", rightKey)
			rightCell = overlayKey.Render(rightKeyFormatted) + overlayVal.Render(rightVal)
			rightRawW = len(rightKeyFormatted) + lipgloss.Width(rightVal)
		}

		totalRowW := 2 + colHalfW + rightRawW
		remPad := innerW - totalRowW
		if remPad < 0 {
			remPad = 0
		}

		b.WriteString(StyleMuted.Render("│"))
		b.WriteString(leftCell)
		b.WriteString(rightCell)
		b.WriteString(overlayBg.Render(strings.Repeat(" ", remPad)))
		b.WriteString(StyleMuted.Render("│\n"))
	}

	b.WriteString(blankOverlayRow)

	hints := "  [j/k] Next/Prev Row          [y] Copy JSON          [c] Copy SQL          [Esc]"
	if len(hints) > innerW {
		hints = "  [j/k] Row   [y] Copy JSON   [c] Copy SQL   [Esc] Close"
	}
	padHints := innerW - lipgloss.Width(hints)
	if padHints < 0 {
		padHints = 0
	}
	b.WriteString(StyleMuted.Render("│"))
	b.WriteString(overlayHint.Render(hints + strings.Repeat(" ", padHints)))
	b.WriteString(StyleMuted.Render("│\n"))

	b.WriteString(StyleMuted.Render("└" + strings.Repeat("─", innerW) + "┘\n"))
	return b.String()
}

// RenderTable renders tabular SQL results as a whitespace-aligned table.
func RenderTable(columns []string, rows [][]string, maxRows int) string {
	return RenderTableWindow(columns, rows, 0, maxRows)
}

// RenderTableWindow renders a windowed slice of tabular results.
func RenderTableWindow(columns []string, rows [][]string, offset, limit int) string {
	g := NewGridModel(columns, rows, "plan")
	g.RowOffset = offset
	if limit > 0 {
		g.VisibleRows = limit
	}
	return g.Render(100)
}

// RenderDiff formats schema, data, and source diffs in styled unified diff format.
func RenderDiff(oldLabel, newLabel string, additions, deletions []string) string {
	var b strings.Builder
	b.WriteString(StyleSecondary.Render(fmt.Sprintf("--- %s", oldLabel)) + "\n")
	b.WriteString(StyleSecondary.Render(fmt.Sprintf("+++ %s", newLabel)) + "\n")
	for _, del := range deletions {
		line := del
		if !strings.HasPrefix(strings.TrimSpace(line), "-") {
			line = "- " + line
		} else if !strings.HasPrefix(line, "- ") && strings.HasPrefix(line, "-") {
			line = "- " + strings.TrimPrefix(line, "-")
		}
		b.WriteString(StyleDanger.Render(line) + "\n")
	}
	for _, add := range additions {
		line := add
		if !strings.HasPrefix(strings.TrimSpace(line), "+") {
			line = "+ " + line
		} else if !strings.HasPrefix(line, "+ ") && strings.HasPrefix(line, "+") {
			line = "+ " + strings.TrimPrefix(line, "+")
		}
		b.WriteString(StyleSuccess.Render(line) + "\n")
	}
	return b.String()
}
