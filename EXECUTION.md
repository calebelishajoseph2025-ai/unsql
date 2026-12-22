# UNSQL TUI Execution Screen Specification (v0.2.0)

This document records the exact visual architecture, typography, color palette, component models, and interaction state transitions for the **UNSQL Execution Screen (Stage 2: Post-Query Workstation)**.

Engineered strictly for **Go**, **Bubble Tea v2 (`charm.land/bubbletea/v2`)**, and **Lip Gloss v2 (`charm.land/lipgloss/v2`)**, continuing the clean, restrained OpenCode design language established in [`HOMESCREEN.md`](file:///c:/Users/Caleb%20EJ/Documents/PROJECTS/UNSQL/HOMESCREEN.md).

---

## 1. Visual Philosophy & Core Invariants

1. **Alternate Screen Buffer (`v.AltScreen = true`)**:
   - The workstation remains inside the alternate screen buffer. Shell history is never polluted. On exit, the terminal returns cleanly to the shell.
2. **Restrained Engineering Professionalism**:
   - Zero emojis, zero neon colors, zero cartoonish UI flourishes. Visual hierarchy is achieved via typographic weight, strict horizontal alignment, and deliberate negative space.
3. **No ASCII Jail Fences (Whitespace-Aligned Data Grid)**:
   - Data columns are **never** boxed in with noisy vertical bars (`│`) or intersecting crossbars (`┼`). Columns are separated by clean, measured whitespace gaps (`3ch` padding).
   - Numeric and financial columns (`REVENUE`, `TOTAL`, `TAX`) are **strictly right-aligned** directly beneath their headers.
   - Text columns (`CUSTOMER`, `CITY`) are left-aligned.
   - Status indicators use muted single-glyph semantic indicators (`● active`, `○ completed`, `▲ pending`).
4. **OpenCode-Style Filled Left-Spine Cards**:
   - Both the user prompt in the stream and the bottom docked input use the signature filled dark container (`#161616`) with a **solid vertical spine (`▌`) on the left margin**.
   - Mode synchronization is preserved: **Warm Amber (`#F59E0B`)** for `Plan` mode, **Cornflower Blue (`#58A6FF`)** for `Build` mode.
5. **2D Windowed Grid Navigation**:
   - High-dimensional tables (e.g. 23 rows × 15 columns) are windowed along both the X and Y axes. The terminal never clips, text never wraps awkwardly, and spatial context is tracked with a quiet 2D position indicator.
6. **Dual-Focus Keyboard Engine**:
   - Seamless transition between typing follow-up prompts and navigating tabular data via `↑`, `Esc`, `j`/`k`, and `i`.

---

## 2. Color Palette & Lip Gloss Tokens

```go
var (
    // Canvas & Surface
    BgTerminal    = lipgloss.Color("#0A0C10") // Deep obsidian background
    BgContainer   = lipgloss.Color("#161616") // Filled card surface (Prompt & Input)
    BgOverlay     = lipgloss.Color("#1A1D24") // Modal inspector surface

    // Typographic Hierarchy
    FgPrimary     = lipgloss.Color("#F0F6FC") // Crisp off-white (SQL, headers, values)
    FgSecondary   = lipgloss.Color("#8B949E") // Muted steel (subtitles, column headers)
    FgMuted       = lipgloss.Color("#484F58") // Dim slate (line numbers, rules, shortcuts)

    // Mode Accents & Spines
    ColorPlan     = lipgloss.Color("#F59E0B") // Warm Amber (Safe, Read-Only Analysis)
    ColorBuild    = lipgloss.Color("#58A6FF") // Electric Cornflower Blue (Mutations & DDL)

    // Semantic Status Glyphs
    ColorSuccess  = lipgloss.Color("#3FB950") // Emerald Mint (● active, IPC ready, commits)
    ColorWarning  = lipgloss.Color("#D29922") // Warm Amber (▲ pending, max effort badge)
    ColorNeutral  = lipgloss.Color("#8B949E") // Muted Steel (○ completed, inactive)
    ColorDanger   = lipgloss.Color("#F85149") // Coral Red (destructive challenges, errors)
)
```

---

## 3. Screen Geometry & Visual Wireframe

### 3.1. Default View (23 Rows × 15 Columns · Windowed to Cols 1–6 and Rows 1–7)

```text
 ┌─ ● PostgreSQL 16 (:5432) ─────────────────────────────────────────────────────────────────┐
 │                                                                                           │
 │   ▌ Show recent orders with billing details, tax breakdown, carrier tracking, and status  │
 │                                                                                           │
 │   ▸ Thinking 1.2s · Introspected tables [orders, customers, shipments]                    │
 │                                                                                           │
 │   01  SELECT o.id, o.order_num, c.name, o.created_at, o.total, o.tax, o.discount,         │
 │   02         o.status, o.items_count, o.pay_method, o.city, o.country, s.carrier,         │
 │   03         s.tracking_no, s.fulfilled_at                                                │
 │   04  FROM orders o JOIN customers c ON o.customer_id = c.id ...                          │
 │                                                                                           │
 │                                                                                           │
 │   ID    ORDER #       CUSTOMER           CREATED AT             TOTAL  STATUS             │
 │   ───────────────────────────────────────────────────────────────────────────             │
 │   9041  ORD-2026-88   Acme Corp          2026-11-09 14:22   $4,820.00  ● active           │
 │   9042  ORD-2026-89   Globex Dynamics    2026-11-09 15:04   $1,140.50  ● active           │
 │   9043  ORD-2026-90   Initech Systems    2026-11-09 16:30     $890.00  ○ completed        │
 │   9044  ORD-2026-91   Umbrella Corp      2026-11-09 17:15  $12,450.00  ● active           │
 │   9045  ORD-2026-92   Massive Dynamic    2026-11-09 18:02   $3,200.00  ▲ pending          │
 │   9046  ORD-2026-93   Soylent Corp       2026-11-09 18:44     $450.00  ● active           │
 │   9047  ORD-2026-94   Cyberdyne Systems  2026-11-09 19:10   $8,900.00  ● active           │
 │   ───────────────────────────────────────────────────────────────────────────             │
 │   Cols 1–6 of 15 [◀/▶] · Rows 1–7 of 23 [▲/▼]               [Enter] Inspect · [x] Export  │
 │                                                                                           │
 │                                                                                           │
 │   ▌ █sk a follow-up or run SQL... "Filter only fulfilled shipments"                       │
 │   ▌                                                                                       │
 │   ▌ Plan · nvidia/nemotron-3-ultra · max                                                  │
 │                                                                                           │
 │   [Tab] Mode       [◀/▶] Cols       [▲/▼] Rows       [Enter] Inspect       [/] Commands   │
 │                                                                                           │
 │ db: ecommerce_prod │ user: unsql_admin                                       UNSQL v0.2.0 │
 └───────────────────────────────────────────────────────────────────────────────────────────┘
```

---

### 3.2. Panned Column View (User Pressed `▶` to Pan to Cols 7–12)

When the operator pans right, the table shifts columns cleanly without horizontal wrapping or border distortion:

```text
 ┌─ ● PostgreSQL 16 (:5432) ─────────────────────────────────────────────────────────────────┐
 │                                                                                           │
 │   ▌ Show recent orders with billing details, tax breakdown, carrier tracking, and status  │
 │                                                                                           │
 │   ▸ Thinking 1.2s · Introspected tables [orders, customers, shipments]                    │
 │                                                                                           │
 │   01  SELECT o.id, o.order_num, c.name, o.created_at, o.total, o.tax, o.discount ...        │
 │                                                                                           │
 │                                                                                           │
 │   ID    TAX       DISCOUNT  ITEMS  PAY METHOD    CITY           CARRIER                   │
 │   ───────────────────────────────────────────────────────────────────────────             │
 │   9041  $385.60      $0.00      4  Credit Card   New York       FedEx                     │
 │   9042   $91.24     $20.00      2  ACH Transfer  Chicago        UPS                       │
 │   9043   $71.20      $0.00      1  Net-30 Wire   Austin         DHL                       │
 │   9044  $996.00    $150.00     12  Credit Card   San Francisco  FedEx                     │
 │   9045  $256.00      $0.00      5  Credit Card   Boston         USPS                      │
 │   9046   $36.00      $0.00      1  Net-30 Wire   Seattle        UPS                       │
 │   9047  $712.00     $50.00      8  ACH Transfer  Los Angeles    DHL                       │
 │   ───────────────────────────────────────────────────────────────────────────             │
 │   Cols 7–12 of 15 [◀/▶] · Rows 1–7 of 23 [▲/▼]              [Enter] Inspect · [x] Export  │
 │                                                                                           │
 │                                                                                           │
 │   ▌ █sk a follow-up or run SQL... "Filter only fulfilled shipments"                       │
 │   ▌                                                                                       │
 │   ▌ Plan · nvidia/nemotron-3-ultra · max                                                  │
 │                                                                                           │
 │   [Tab] Mode       [◀/▶] Cols       [▲/▼] Rows       [Enter] Inspect       [/] Commands   │
 │                                                                                           │
 │ db: ecommerce_prod │ user: unsql_admin                                       UNSQL v0.2.0 │
 └───────────────────────────────────────────────────────────────────────────────────────────┘
```

---

### 3.3. Record Inspector Modal (User Pressed `Enter` on Row 9041)

Pressing `Enter` on any highlighted row summons a centered Key-Value inspector modal (`lipgloss.NewCompositor`) displaying all 15 columns formatted into logical sections:

```text
 ┌─ ● PostgreSQL 16 (:5432) ─────────────────────────────────────────────────────────────────┐
 │                                                                                           │
 │   ▌ Show recent orders with billing details, tax breakdown, carrier tracking, and status  │
 │                                                                                           │
 │   ╭─ Order Details: Row 1 of 23 ────────────────────────────── [Esc] Close · [y] Copy ─╮   │
 │   │                                                                                    │   │
 │   │   id:             9041                   carrier:          FedEx Express           │   │
 │   │   order_num:      ORD-2026-88            tracking_no:      784910284910            │   │
 │   │   customer:       Acme Corp              fulfilled_at:     2026-11-09 16:40        │   │
 │   │   created_at:     2026-11-09 14:22       status:           ● active                │   │
 │   │                                                                                    │   │
 │   │   total:          $4,820.00              city:             New York                │   │
 │   │   tax:              $385.60              country:          US                      │   │
 │   │   discount:           $0.00              pay_method:       Credit Card             │   │
 │   │   items_count:    4 items                                                          │   │
 │   │                                                                                    │   │
 │   │   [j/k] Next/Prev Row          [y] Copy JSON          [c] Copy SQL          [Esc]  │   │
 │   ╰────────────────────────────────────────────────────────────────────────────────────╯   │
 │                                                                                           │
 │   ▌ █sk a follow-up or run SQL... "Filter only fulfilled shipments"                       │
 │   ▌                                                                                       │
 │   ▌ Plan · nvidia/nemotron-3-ultra · max                                                  │
 │                                                                                           │
 │ db: ecommerce_prod │ user: unsql_admin                                       UNSQL v0.2.0 │
 └───────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Component Breakdown & Spatial Anatomy

### 4.1. Top Bar: Infrastructure Target
- **Position**: Top-left corner of the alternate buffer.
- **Content**: `● PostgreSQL 16 (:5432)`
- **Styling**: Emerald health dot `●` (`ColorSuccess`), engine name in crisp off-white (`FgPrimary`), port in muted slate (`FgMuted`).

### 4.2. User Prompt Stream Card
- **Container**: Dark surface `#161616`, left-only solid spine `▌` (`ColorPlan` or `ColorBuild`), 0-line top/bottom borders.
- **Content**: Exact prompt entered by the user.

### 4.3. Collapsible Thought Capsule
- **Default State**: Single quiet line: `▸ Thinking 1.2s · Introspected tables [orders, customers, shipments]`.
- **Expanded State (`[t]` toggle)**:
  ```text
  ▾ Thought Process (1.2s)
    • Introspected catalog: 3 tables found (public.orders, public.customers, public.shipments)
    • Resolved foreign key: orders.customer_id ➔ customers.id
    • Resolved foreign key: shipments.order_id ➔ orders.id
    • Applied multi-table projection with currency formatting and carrier resolution
  ```

### 4.4. SQL Code Canvas
- **Position**: Sits directly beneath the thought capsule with 1 blank line of breathing space.
- **Line Numbers**: Right-aligned 2-digit gutters in dim slate (`01`, `02`, `03`) with `2ch` margin.
- **Syntax Highlighting**:
  - Keywords (`SELECT`, `FROM`, `JOIN`, `ON`, `GROUP BY`, `ORDER BY`): Electric Cyan (`#79C0FF`).
  - Tables & Columns (`orders`, `customers`, `total`, `tax`): Crisp Off-White (`#F0F6FC`).
  - Functions (`SUM`, `COUNT`): Warm Amber (`#FFA657`).
  - Strings & Constants: Emerald Mint (`#7EE787`) and Peach (`#FF7B72`).

### 4.5. 2D Whitespace Data Table
- **Header Line**: Crisp uppercase names in muted steel (`FgSecondary`), separated by clean whitespace.
- **Divider Rule**: Single continuous hairline rule `─` matching the active table width.
- **Row Styling**:
  - `ID`: Left-anchored integer.
  - `CUSTOMER` / `ORDER #`: Left-aligned text.
  - `TOTAL` / `TAX` / `DISCOUNT`: **Strictly right-aligned** beneath header.
  - `STATUS`: Center-aligned semantic dot (`●`, `○`, `▲`).
- **Row Selection Cursor**: When table has focus, the active row is prepended with `▶` in mode accent color.

### 4.6. 2D Navigation Tracker
- **Format**: `Cols 1–6 of 15 [◀/▶] · Rows 1–7 of 23 [▲/▼]               [Enter] Inspect · [x] Export`
- **Behavior**: Updates in real time as the operator pans or scrolls. Zero lag, zero redrawing flutter.

### 4.7. Docked Follow-Up Input Card
- **Position**: Permanently docked at the bottom of the execution stream.
- **Container**: Exactly mirrors the Home Screen input card:
  - Left spine `▌` in mode color.
  - Inverted block pointer `█` over the active character: `█sk a follow-up or run SQL...`.
  - Inside status footer: `Plan · nvidia/nemotron-3-ultra · max`.

### 4.8. Bottom Bar: Session Identity & Version Stamp
- **Bottom-Left**: `db: ecommerce_prod │ user: unsql_admin`
- **Bottom-Right**: `UNSQL v0.2.0`

---

## 5. Interaction State Machine & 2D Keymaps

### 5.1. Focus State Transitions

```text
┌─────────────────┐       [↑] (when input empty)       ┌──────────────────┐
│                 │ ─────────────────────────────────> │                  │
│   FOCUS: INPUT  │                                    │   FOCUS: TABLE   │
│   (Typing SQL/NL)│ <───────────────────────────────── │  (Navigating 2D) │
└─────────────────┘       [Esc] or [i] or [↓ at end]   └──────────────────┘
                                                                │
                                                [Enter] on row  │  [Esc]
                                                                ▼
                                                       ┌──────────────────┐
                                                       │ FOCUS: INSPECTOR │
                                                       │  (15-Col KV Card)│
                                                       └──────────────────┘
```

### 5.2. Complete Workstation Keymap Reference

| Key Stroke | Scope | Action | Description |
| :--- | :--- | :--- | :--- |
| **`Enter`** | Input | **Submit Query** | Executes natural language prompt or direct SQL against active engine. |
| **`Tab`** | Global | **Toggle Mode** | Flips between `Plan` (Amber `#F59E0B`) and `Build` (Blue `#58A6FF`). |
| **`↑` / `k`** | Table | **Row Scroll Up** | Moves row cursor `▶` up; scrolls viewport at top boundary. |
| **`↓` / `j`** | Table | **Row Scroll Down** | Moves row cursor `▶` down; scrolls viewport at bottom boundary. |
| **`◀` / `h`** | Table | **Pan Columns Left** | Slides visible column window left by 1 column. |
| **`▶` / `l`** | Table | **Pan Columns Right**| Slides visible column window right by 1 column. |
| **`PgDn` / `Ctrl+D`** | Table | **Page Down** | Scrolls vertical window down by 7 rows. |
| **`PgUp` / `Ctrl+U`** | Table | **Page Up** | Scrolls vertical window up by 7 rows. |
| **`Home` / `End`** | Table | **Axis Boundaries** | Jumps to Row 1 / Last Row, or Col 1 / Last Col. |
| **`Enter`** | Table | **Open Inspector** | Pops open the 15-column Key-Value Record Inspector modal. |
| **`x`** | Table | **Export CSV** | Writes full 23×15 dataset to timestamped CSV file in workspace. |
| **`c`** | Canvas | **Copy SQL** | Copies the generated SQL query to the OS clipboard. |
| **`t`** | Stream | **Toggle Trace** | Expands/collapses the agentic reasoning thought capsule. |
| **`i` / `Esc`** | Table | **Focus Prompt** | Returns focus directly to the bottom input card. |
| **`[/]`** | Global | **Command Popover** | Opens the anchored slash command popover above input. |
| **`Ctrl+O`** | Global | **Switch Database** | Opens `/connect` engine selection dialog. |

---

## 6. Go & Bubble Tea v2 Architecture

```go
package app

import (
    "time"
    "charm.land/bubbles/v2/table"
    "charm.land/bubbles/v2/textarea"
    "charm.land/bubbles/v2/viewport"
    tea "charm.land/bubbletea/v2"
    "charm.land/lipgloss/v2"
)

type FocusTarget int

const (
    FocusInput FocusTarget = iota
    FocusTable
    FocusInspector
)

type ExecutionModel struct {
    // Infrastructure Anchors
    engineTarget string // "● PostgreSQL 16 (:5432)"
    dbCatalog    string // "ecommerce_prod"
    dbUser       string // "unsql_admin"
    sessionID    string // "#s_84a2"

    // Stream Viewport
    viewport     viewport.Model
    userPrompt   string
    thoughtTrace []string
    thoughtOpen  bool
    sqlCode      []string
    execLatency  time.Duration

    // 2D Windowed Grid
    allColumns   []table.Column
    allRows      []table.Row
    colOffset    int // Horizontal window start
    visibleCols  int // Number of columns visible in current terminal width
    selectedRow  int // Active row index (0..22)

    // Docked Bottom Input
    input        textarea.Model
    workflowMode WorkflowMode // ModePlan (Amber) vs ModeBuild (Blue)
    modelName    string       // "nvidia/nemotron-3-ultra"
    effortBadge  string       // "max"

    // State Machine
    focusState   FocusTarget
}

// SliceColumns computes the visible column slice based on terminal width and colOffset
func (m *ExecutionModel) SliceColumns() []table.Column {
    end := m.colOffset + m.visibleCols
    if end > len(m.allColumns) {
        end = len(m.allColumns)
    }
    return m.allColumns[m.colOffset:end]
}
```

---

## 7. Next Stage: Implementation Alignment

This specification completes the design pair:
1. **[`HOMESCREEN.md`](file:///c:/Users/Caleb%20EJ/Documents/PROJECTS/UNSQL/HOMESCREEN.md)**: The pristine, centered launchpad before any query is typed.
2. **[`EXECUTION.md`](file:///c:/Users/Caleb%20EJ/Documents/PROJECTS/UNSQL/EXECUTION.md)**: The data-first, 2D-windowed execution workstation once `Enter` is hit.

Both documents represent the complete, locked design contract for the upcoming Bubble Tea v2 TUI refactoring in `clients/tui/app/`.
