package app

import (
	"fmt"
	"image/color"
	"strings"

	"charm.land/lipgloss/v2"
)

// fillSurface gives each terminal cell a background while retaining explicit
// highlights. Nested ANSI resets otherwise leave default-colored holes.
func fillSurface(content string, width int, background color.Color) string {
	canvas := lipgloss.NewCanvas(width, lipgloss.Height(content))
	canvas.Compose(lipgloss.NewLayer(content))
	for y := 0; y < canvas.Height(); y++ {
		for x := 0; x < width; x++ {
			cell := canvas.CellAt(x, y)
			if cell != nil && cell.Width > 0 && cell.Style.Bg == nil {
				cell.Style.Bg = background
			}
		}
	}
	return canvas.Render()
}

var (
	// Canvas & Surface Layers (HOMESCREEN.md §2, EXECUTION.md §2)
	BgTerminal  = lipgloss.Color("#000000")
	BgContainer = lipgloss.Color("#080D16")
	BgOverlay   = lipgloss.Color("#080D16")
	BgHighlight = lipgloss.Color("#102440")
	BgSubtle    = lipgloss.Color("#25364C")

	// Typographic Hierarchy Ramps
	FgPrimary   = lipgloss.Color("#F0F4FC")
	FgSecondary = lipgloss.Color("#A9B7CC")
	FgMuted     = lipgloss.Color("#8195AE")
	FgDark      = lipgloss.Color("#070E19")

	// Dynamic Mode Accents & Spines (▌)
	ColorPlan  = lipgloss.Color("#79AFFF")
	ColorBuild = lipgloss.Color("#9AD4F2")

	// Semantic Status Glyphs
	ColorSuccess = lipgloss.Color("#8BD0A9")
	ColorWarning = lipgloss.Color("#F2C179")
	ColorNeutral = lipgloss.Color("#A9B7CC")
	ColorDanger  = lipgloss.Color("#F4A6AD")

	// SQL Syntax Highlighting Ramp
	SqlKeyword    = lipgloss.Color("#79C0FF") // Electric Cyan (SELECT, FROM, JOIN, ON, WHERE)
	SqlIdentifier = lipgloss.Color("#F0F6FC") // Crisp Off-White (table, column names)
	SqlFunction   = lipgloss.Color("#FFA657") // Warm Amber (COUNT, SUM, AVG)
	SqlLiteral    = lipgloss.Color("#7EE787") // Mint Green ('US', 2026)
	SqlComment    = lipgloss.Color("#484F58") // Dim Slate (-- comment)

	// Core Reusable Styles
	StylePrimary       = lipgloss.NewStyle().Foreground(FgPrimary)
	StylePrimaryBold   = lipgloss.NewStyle().Foreground(FgPrimary).Bold(true)
	StyleSecondary     = lipgloss.NewStyle().Foreground(FgSecondary)
	StyleSecondaryBold = lipgloss.NewStyle().Foreground(FgSecondary).Bold(true)
	StyleMuted         = lipgloss.NewStyle().Foreground(FgMuted)
	StylePlan          = lipgloss.NewStyle().Foreground(ColorPlan).Bold(true)
	StyleBuild         = lipgloss.NewStyle().Foreground(ColorBuild).Bold(true)
	StyleSuccess       = lipgloss.NewStyle().Foreground(ColorSuccess)
	StyleSuccessBold   = lipgloss.NewStyle().Foreground(ColorSuccess).Bold(true)
	StyleWarning       = lipgloss.NewStyle().Foreground(ColorWarning)
	StyleWarningBold   = lipgloss.NewStyle().Foreground(ColorWarning).Bold(true)
	StyleDanger        = lipgloss.NewStyle().Foreground(ColorDanger)
	StyleDangerBold    = lipgloss.NewStyle().Foreground(ColorDanger).Bold(true)
	StylePeachPill     = lipgloss.NewStyle().Foreground(ColorPlan).Background(BgHighlight).Bold(true)

	// Card Surface Styles (#161616)
	StyleCardBg      = lipgloss.NewStyle().Background(BgContainer)
	StyleCardPrimary = lipgloss.NewStyle().Foreground(FgPrimary).Background(BgContainer)
	StyleCardBold    = lipgloss.NewStyle().Foreground(FgPrimary).Background(BgContainer).Bold(true)
	StyleCardMuted   = lipgloss.NewStyle().Foreground(FgMuted).Background(BgContainer)
	StyleCardWarning = lipgloss.NewStyle().Foreground(ColorWarning).Background(BgContainer)
	StyleCursorBlock = lipgloss.NewStyle().Foreground(FgDark).Background(FgPrimary).Bold(true)

	textStyle = StylePrimary
	boldStyle = StylePrimaryBold
)

// AccentColor returns the workflow mode accent color (Warm Amber for plan, Electric Blue for build).
func AccentColor(mode string) color.Color {
	if strings.EqualFold(mode, "build") {
		return ColorBuild
	}
	return ColorPlan
}

// AccentStyle returns the bold foreground style for the active workflow mode.
func AccentStyle(mode string) lipgloss.Style {
	if strings.EqualFold(mode, "build") {
		return StyleBuild
	}
	return StylePlan
}

// AccentCardStyle returns the bold foreground style on a #161616 card background.
func AccentCardStyle(mode string) lipgloss.Style {
	return lipgloss.NewStyle().
		Foreground(AccentColor(mode)).
		Background(BgContainer).
		Bold(true)
}

// FrameTopBorder renders the top window border with embedded engine status and optional right label:
// ┌─ ● PostgreSQL 16 (:5432) ───────────────────────────────────────────────────┐
func FrameTopBorder(width int, dotChar string, dotColor color.Color, engineLabel string, rightLabel string) string {
	if width < 20 {
		width = 20
	}
	styledDot := lipgloss.NewStyle().Foreground(dotColor).Render(dotChar)
	styledEngine := StylePrimaryBold.Render(engineLabel)

	leftWidth := 3 + lipgloss.Width(dotChar) + 1 + lipgloss.Width(engineLabel) + 1

	rightPart := "┐"
	rightWidth := 1
	if rightLabel != "" {
		rightPart = " " + StyleSecondary.Render(rightLabel) + " " + StyleMuted.Render("─┐")
		rightWidth = 1 + lipgloss.Width(rightLabel) + 3
	} else {
		rightPart = StyleMuted.Render("┐")
	}

	dashes := width - leftWidth - rightWidth
	if dashes < 1 {
		dashes = 1
	}

	return StyleMuted.Render("┌─ ") + styledDot + " " + styledEngine + " " +
		StyleMuted.Render(strings.Repeat("─", dashes)) + rightPart
}

// FrameBottomBorder renders the bottom window border: └────────────────────────────┘
func FrameBottomBorder(width int) string {
	if width < 4 {
		width = 4
	}
	return StyleMuted.Render("└" + strings.Repeat("─", width-2) + "┘")
}

// FrameEmptyLine renders a blank line enclosed in vertical frame borders: │                            │
func FrameEmptyLine(width int) string {
	if width < 4 {
		width = 4
	}
	return StyleMuted.Render("│") + strings.Repeat(" ", width-2) + StyleMuted.Render("│")
}

// FrameRuleLine renders an interior hairline rule enclosed in vertical frame borders.
func FrameRuleLine(width int) string {
	if width < 6 {
		width = 6
	}
	return StyleMuted.Render("│ ") + StyleMuted.Render(strings.Repeat("─", width-4)) + StyleMuted.Render(" │")
}

// FrameLine wraps a single line of content inside vertical frame borders │ ... │,
// padding with spaces to exact terminal width.
func FrameLine(width int, content string) string {
	if width < 4 {
		width = 4
	}
	innerWidth := width - 2
	contentW := lipgloss.Width(content)
	pad := innerWidth - contentW
	if pad < 0 {
		pad = 0
	}
	return StyleMuted.Render("│") + content + strings.Repeat(" ", pad) + StyleMuted.Render("│")
}

// FrameCenteredLine centers a styled string within the vertical frame borders │ ... │.
func FrameCenteredLine(width int, content string) string {
	if width < 4 {
		width = 4
	}
	innerWidth := width - 2
	contentW := lipgloss.Width(content)
	leftPad := (innerWidth - contentW) / 2
	if leftPad < 0 {
		leftPad = 0
	}
	rightPad := innerWidth - leftPad - contentW
	if rightPad < 0 {
		rightPad = 0
	}
	return StyleMuted.Render("│") + strings.Repeat(" ", leftPad) + content + strings.Repeat(" ", rightPad) + StyleMuted.Render("│")
}

// RenderInputCard renders the 3-line OpenCode-style filled dark container (#161616)
// with a mode-synchronized left vertical spine (▌), inverted block pointer (█),
// and in-card status line (Mode · Model · max).
func RenderInputCard(cardWidth int, mode, activeModel, inputValue, placeholder string, focused bool) []string {
	if cardWidth < 36 {
		cardWidth = 36
	}
	spine := AccentCardStyle(mode).Render("▌")

	// Line 1: Prompt & Inverted Block Pointer
	var line1Body string
	var line1RawWidth int
	if inputValue != "" {
		cursorGlyph := ""
		if focused {
			cursorGlyph = StyleCursorBlock.Render("█")
		}
		line1Body = StyleCardPrimary.Render(" "+inputValue) + cursorGlyph
		line1RawWidth = 1 + lipgloss.Width(inputValue)
		if focused {
			line1RawWidth += 1
		}
	} else {
		firstChar := "A"
		restPlaceholder := "sk anything or run SQL..."
		if len(placeholder) > 1 {
			firstChar = placeholder[:1]
			restPlaceholder = placeholder[1:]
		}
		if focused {
			line1Body = StyleCardBg.Render(" ") + StyleCursorBlock.Render(firstChar) + StyleCardMuted.Render(restPlaceholder)
		} else {
			line1Body = StyleCardMuted.Render(" " + placeholder)
		}
		line1RawWidth = 1 + lipgloss.Width(placeholder)
	}

	pad1 := cardWidth - 1 - line1RawWidth
	if pad1 < 0 {
		pad1 = 0
	}
	line1 := spine + line1Body + StyleCardBg.Render(strings.Repeat(" ", pad1))

	// Line 2: Clean blank vertical breathing room inside #161616 surface
	line2 := spine + StyleCardBg.Render(strings.Repeat(" ", cardWidth-1))

	// Line 3: In-Card Status Footer: Mode · Model · max
	modeLabel := "Plan"
	if strings.EqualFold(mode, "build") {
		modeLabel = "Build"
	}
	modelName := activeModel
	if modelName == "" || modelName == "(default)" {
		modelName = "Model unconfigured"
	}
	effortLabel := "max"

	statusBody := StyleCardBg.Render(" ") +
		AccentCardStyle(mode).Render(modeLabel) +
		StyleCardMuted.Render(" · ") +
		StyleCardPrimary.Render(modelName) +
		StyleCardMuted.Render(" · ") +
		StyleCardWarning.Render(effortLabel)

	statusRawWidth := 1 + lipgloss.Width(modeLabel) + 3 + lipgloss.Width(modelName) + 3 + lipgloss.Width(effortLabel)
	pad3 := cardWidth - 1 - statusRawWidth
	if pad3 < 0 {
		pad3 = 0
	}
	line3 := spine + statusBody + StyleCardBg.Render(strings.Repeat(" ", pad3))

	return []string{line1, line2, line3}
}

// RenderPromptStreamCard renders a submitted user prompt in the Workstation stream
// using the OpenCode filled container (#161616) and mode-colored left spine (▌).
func RenderPromptStreamCard(cardWidth int, mode, promptText string) string {
	if cardWidth < 20 {
		cardWidth = 20
	}
	spine := AccentCardStyle(mode).Render("▌")
	body := StyleCardBold.Render(" " + promptText)
	rawW := 1 + lipgloss.Width(promptText)
	pad := cardWidth - 1 - rawW
	if pad < 0 {
		pad = 0
	}
	return spine + body + StyleCardBg.Render(strings.Repeat(" ", pad))
}

// RenderBottomStatusBar renders the persistent bottom bar:
// │ db: ecommerce_prod │ user: unsql_admin │ access: read-only (policy)       UNSQL v0.2.0 │
func RenderBottomStatusBar(width int, dbName, userName, accessLevel string) string {
	if width < 30 {
		width = 30
	}
	if dbName == "" || dbName == "(none)" {
		dbName = "none"
	}
	if userName == "" {
		userName = "—"
	}

	leftStyled := fmt.Sprintf(" %s %s %s %s %s",
		StyleSecondary.Render("db:"),
		StylePrimary.Render(dbName),
		StyleMuted.Render("│"),
		StyleSecondary.Render("user:"),
		StyleSecondary.Render(userName),
	)
	leftRawLen := 1 + 3 + 1 + lipgloss.Width(dbName) + 3 + 5 + 1 + lipgloss.Width(userName)

	if accessLevel != "" && width >= 76 {
		leftStyled += fmt.Sprintf(" %s %s",
			StyleMuted.Render("│"),
			StyleMuted.Render(accessLevel),
		)
		leftRawLen += 3 + lipgloss.Width(accessLevel)
	}

	rightText := "UNSQL v0.2.0 "
	rightStyled := StyleMuted.Render(rightText)
	rightRawLen := len(rightText)

	innerW := width - 2
	midSpaces := innerW - leftRawLen - rightRawLen
	if midSpaces < 1 {
		midSpaces = 1
	}

	return StyleMuted.Render("│") + leftStyled + strings.Repeat(" ", midSpaces) + rightStyled + StyleMuted.Render("│")
}
