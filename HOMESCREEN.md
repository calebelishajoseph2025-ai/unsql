# UNSQL TUI Home Screen Specification (v0.2.0)

This document records the exact visual architecture, typography, color palette, component models, and interaction state transitions for the **UNSQL Home Screen (Launchpad)**. 

Engineered strictly for **Go**, **Bubble Tea v2 (`charm.land/bubbletea/v2`)**, and **Lip Gloss v2 (`charm.land/lipgloss/v2`)**, directly implementing the clean, restrained OpenCode design language.

---

## 1. Visual Philosophy & Core Invariants

1. **Alternate Screen Buffer (`v.AltScreen = true`)**:
   - The Home Screen launches cleanly in the terminal's alternate buffer. Shell history is never polluted. On exit, the terminal state is restored without leaving a single trailing line.
2. **Restrained Engineering Professionalism**:
   - Zero emojis, zero cartoonish icons, zero neon borders. Visual hierarchy is established via typographic contrast, deliberate whitespace, and single-glyph semantic indicators.
3. **OpenCode-Style Filled Left-Spine Input**:
   - The central input card is **not** an enclosed 4-sided box. It is a filled dark container with **no top, right, or bottom borders** and a **full-height solid vertical spine (`▌`) on the left**.
4. **Dynamic Synchronized Mode Palette**:
   - The active workflow mode (`Plan` vs `Build`) controls both the label color **and the left spine bar (`▌`) color**. Toggling modes provides immediate peripheral feedback.

---

## 2. Color Palette & Lip Gloss Tokens

```go
var (
    // Backgrounds & Surface
    BgTerminal  = lipgloss.Color("#0A0C10") // Deep obsidian / dark canvas
    BgContainer = lipgloss.Color("#161616") // Subtle dark card surface

    // Typographic Ramps
    FgPrimary   = lipgloss.Color("#F0F6FC") // Crisp off-white (headings, query text)
    FgSecondary = lipgloss.Color("#8B949E") // Muted steel (subtitles, secondary metrics)
    FgMuted     = lipgloss.Color("#484F58") // Dim slate (shortcuts, hints, placeholders)

    // Mode-Specific Accents
    ColorPlan   = lipgloss.Color("#F59E0B") // Warm Amber / Gold (Safe, Read-Only Analysis)
    ColorBuild  = lipgloss.Color("#58A6FF") // Electric Cornflower Blue (Mutations & DDL)

    // Semantic Status Indicators
    ColorSuccess = lipgloss.Color("#3FB950") // Emerald Mint (Active connection, IPC ready)
    ColorWarning = lipgloss.Color("#D29922") // Warm Amber (max effort badge, latency warnings)
    ColorDanger  = lipgloss.Color("#F85149") // Coral Red (destructive challenge gates)
)
```

---

## 3. Screen Geometry & Visual Wireframe

```text
 ┌─ ● PostgreSQL 16 (:5432) ─────────────────────────────────────────────────────────────────┐
 │                                                                                           │
 │                                                                                           │
 │                                                                                           │
 │                                           UNSQL                                           │
 │                       Autonomous Database Intelligence & SQL Canvas                       │
 │                                                                                           │
 │                                                                                           │
 │                                                                                           │
 │        ▌ █sk anything or run SQL... "Show top customers"                                  │
 │        ▌                                                                                  │
 │        ▌ Plan · nvidia/nemotron-3-ultra · max                                             │
 │                                                                                           │
 │        [Tab] Toggle Mode        [/] Commands        [Ctrl+O] Connect DB        [?] Help   │
 │                                                                                           │
 │                                                                                           │
 │                                                                                           │
 │                                                                                           │
 │                                                                                           │
 │ db: ecommerce_prod │ user: unsql_admin                                       UNSQL v0.2.0 │
 └───────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Component Breakdown & Spatial Layout

### 4.1. Top Bar: Infrastructure Target
- **Position**: Top-left corner of the window frame (`strings.Builder`).
- **Content**: Engine type, version, and active host port:
  - PostgreSQL: `● PostgreSQL 16 (:5432)`
  - DuckDB: `● DuckDB (embedded:local)`
  - SQLite: `● SQLite3 (:memory)` or `● SQLite3 (app.db)`
  - Oracle: `● Oracle 23c (:1521)`
- **Behavior**: The green indicator dot `●` (`ColorSuccess`) confirms the local IPC socket/service is active. If disconnected or unconfigured, it transitions to `○ Disconnected · /connect to attach`.

### 4.2. Center Stage: Brand Wordmark & Subtitle
- **Position**: Vertically centered in the top half of the terminal with generous negative space.
- **Title**: `UNSQL` in bold, letterspaced off-white (`FgPrimary`).
- **Subtitle**: `Autonomous Database Intelligence & SQL Canvas` in muted steel (`FgSecondary`).
- **No Clutter**: No mode pills, no version tags, no driver dumps crowding this space.

### 4.3. Central Input Hub (OpenCode Left-Spine Card)
- **Container Style**:
  ```go
  inputBoxStyle := lipgloss.NewStyle().
      Background(BgContainer).
      Border(lipgloss.Border{Left: "▌"}, false, false, false, true).
      BorderForeground(accentColor).
      Padding(1, 2).
      Width(cardWidth)
  ```
- **Line 1 (Prompt & Inverted Block Pointer)**:
  - Left indicator: `▌` in active accent color (`ColorPlan` or `ColorBuild`).
  - Cursor: An inverted block cursor `█` over the active character (`[A]sk anything or run SQL...`).
  - Placeholder: `"Show top customers"`, `"Find unpaid invoices"`, `"Explain execution plan"`.
- **Line 2**: Clean blank vertical breathing room.
- **Line 3 (Status Line)**:
  - Format: `[Mode] · [Model] · [Effort]`
  - Example: `Plan · nvidia/nemotron-3-ultra · max`
  - In `Plan` mode: `Plan` is rendered in **Amber** (`#F59E0B`).
  - In `Build` mode: `Build` is rendered in **Blue** (`#58A6FF`).
  - Model name: Crisp off-white (`FgPrimary`).
  - Tier badge: `max` in warm amber (`ColorWarning`).

### 4.4. Keymap Footer (Directly Beneath Input)
- **Position**: Centered directly under the input container.
- **Shortcuts**:
  - `[Tab] Toggle Mode`
  - `[/] Commands`
  - `[Ctrl+O] Connect DB`
  - `[?] Help`

### 4.5. Bottom Bar: Session Identity & Version Stamp
- **Bottom-Left**:
  - `db: ecommerce_prod │ user: unsql_admin`
  - Maintains persistent visibility over active catalog and privilege level.
- **Bottom-Right**:
  - `UNSQL v0.2.0` in muted slate.

---

## 5. Interaction State Transitions

### 5.1. Tab Keystroke (Mode Toggle)
Pressing `Tab` while the input is idle flips between `Plan` and `Build` without moving or redrawing other elements:

| State | Left Spine Bar (`▌`) Color | In-Card Mode Tag | Semantic Meaning |
| :--- | :--- | :--- | :--- |
| **`Plan`** | **Warm Amber (`#F59E0B`)** | `Plan` in Amber | Safe analysis, schema read, zero mutation risk. |
| **`Build`** | **Cornflower Blue (`#58A6FF`)** | `Build` in Blue | Mutations permitted; DDL/DML unlocked under operator approval. |

### 5.2. Typing `/` (Anchored Command Popover)
Typing `/` opens an anchored popover box directly above the input line:

```text
        ╭─ Commands ──────────────────────────────────────────────────────────────────────╮
        │  /connect    Switch database engine or connection target                        │
        │  /model      Select reasoning model and view probe latency rankings             │
        │  /schema     Introspect tables, foreign keys, and relationships                 │
        │  /undo       Rollback previous transactional mutation                           │
        │  /explain    Inspect query cost tree without mutating                           │
        ╰─────────────────────────────────────────────────────────────────────────────────╯
        ▌ /█
        ▌
        ▌ Plan · nvidia/nemotron-3-ultra · max
```
- Navigation via `↑` / `↓` arrows.
- Selected item highlighted with solid peach/salmon bar (`#FFB088`) with dark text.
- `Enter` confirms command; `Esc` dismisses popover.

---

## 6. Next Stage: Transition to the Execution Workstation

When the operator types a query or natural language prompt and presses `Enter`:
1. The Home Screen smoothly unmounts.
2. The terminal transitions instantly into the **Data-First Workstation Screen**:
   - **Left Stage (72% width)**: Opens the **SQL Code Canvas** with syntax coloring and line numbers, followed by the **Dynamic Responsive 2D Data Table** (`SELECT`) or **Mutation Receipt Diff Table** (`UPDATE`/`DELETE`).
   - **Right Sidebar (28% width)**: Displays the quiet context panel (`Session`, `Database`, `Active Table`, `Token Context`, and `Model Latency`).
