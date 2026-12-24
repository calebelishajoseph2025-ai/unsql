package app

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"charm.land/bubbles/v2/textinput"
	tea "charm.land/bubbletea/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

// State represents the high-level connection and turn lifecycle state.
type State int

const (
	StateConnecting State = iota
	StateConnected
	StateInFlight
	StateAwaitingApproval
	StateDisconnected
)

// Stage represents the two-stage TUI lifecycle (HOMESCREEN.md and EXECUTION.md).
type Stage int

const (
	StageHome Stage = iota
	StageWorkstation
)

// FocusTarget determines keyboard routing (EXECUTION.md §5.1).
type FocusTarget int

const (
	FocusInput FocusTarget = iota
	FocusTable
	FocusInspector
)

// Outcome values for turns (Packet 10.10).
const (
	OutcomeSuccess   = "SUCCESS"
	OutcomePartial   = "PARTIAL"
	OutcomeFailed    = "FAILED"
	OutcomeRepairing = "REPAIRING"
	OutcomeCancelled = "CANCELLED"
	OutcomeUnknown   = "UNKNOWN"
)

// CardType classifies visual transcript cards.
type CardType int

const (
	CardEvent CardType = iota
	CardPlan
	CardTable
	CardDiff
	CardSourceDiff
	CardUserInput
	CardAIResponse
)

// Card represents a structured, optionally expandable card in the transcript.
type Card struct {
	ID           string
	Type         CardType
	Header       string
	Summary      string
	Details      string
	ResultTurnID string
	Expanded     bool
	IsClarify    bool
	Columns      []string
	Rows         [][]string
	TotalRows    int
	TableOffset  int
	Additions    []string
	Deletions    []string
}

// PlanStep represents a single step within a multi-step execution plan.
type PlanStep struct {
	Index       int    `json:"index"`
	Description string `json:"description"`
	Status      string `json:"status"` // "PENDING", "RUNNING", "DONE", "FAILED"
}

// CoreFrameMsg wraps an incoming frame from the core stdio session.
type CoreFrameMsg struct {
	Frame protocol.CoreFrame
}

// CoreDisconnectedMsg is sent when the core session closes or child process dies.
type CoreDisconnectedMsg struct {
	Err error
}

type coreSendErrorMsg struct{ err error }

func sendFrame(sess session.Session, frame protocol.ClientFrame) tea.Msg {
	if err := sess.Send(frame); err != nil {
		return coreSendErrorMsg{err: err}
	}
	return nil
}

// Model is the Bubble Tea model managing client state without blocking I/O.
type Model struct {
	Sess session.Session

	State         State
	HandshakeDone bool
	ServerVersion string
	SessionID     string
	ConnectionID  string
	DatabaseName  string
	DatabaseUser  string
	EngineName    string
	EngineVersion string
	Mode          string // Two-axis: Workflow axis ("plan" vs "build")
	AccessLevel   string // Two-axis: Safety axis ("read-only (policy)" vs "unrestricted")
	ActiveModel   string

	// Turn and in-flight tracking
	InFlightTurn          bool
	ActiveTurnID          string
	ActiveRequestID       string
	CancellationRequested bool
	CtrlCPressedOnce      bool

	// Outcomes (D-168)
	LastOutcome       string
	OutcomeMessage    string
	ExecutionMessages []string

	// Transcript and structured cards
	Cards                          []Card
	SelectedCard                   int
	ActivePlan                     []PlanStep
	PendingApproval                *ApprovalState
	ActiveModelPicker              *ModelPickerState
	ActiveProfilePicker            *ModelPickerState
	ActiveConnectionForm           *ConnectionFormState
	ActiveExportDialog             *ExportDialogState
	ActiveClarification            *ClarificationState
	PendingClarificationQuestionID string
	CommandPopoverIndex            int
	CommandPanel                   *commandPanel
	InspectorOffset                int

	// Text input component
	Input textinput.Model

	// Viewport dimensions
	Width  int
	Height int

	// Two-Stage Lifecycle & Dual-Focus Engine
	Stage           Stage
	Focus           FocusTarget
	Grid            GridModel
	ResultOffset    int
	LastPrompt      string
	LastSQL         string
	ThoughtTrace    string
	ThoughtDetails  []string
	ThoughtExpanded bool

	// Termination
	Done bool
}

// New creates an initialized Model bound to a session bridge.
func New(sess session.Session) Model {
	ti := textinput.New()
	ti.Prompt = ""
	ti.Placeholder = "Type a request or SQL…"
	styles := ti.Styles()
	styles.Focused.Placeholder = StyleMuted
	styles.Focused.Text = StylePrimary
	ti.SetStyles(styles)
	ti.Focus()
	ti.CharLimit = 16000
	ti.SetWidth(70)

	return Model{
		Sess:         sess,
		State:        StateConnecting,
		Stage:        StageHome,
		Focus:        FocusInput,
		Grid:         NewGridModel(nil, nil, "plan"),
		DatabaseName: "none",
		Mode:         "plan",
		AccessLevel:  "read-only (policy)",
		ActiveModel:  "unconfigured",
		Input:        ti,
		SelectedCard: -1,
		Width:        92,
		Height:       28,
	}
}

// Init begins the handshake command and starts listening for core frames.
func (m Model) Init() tea.Cmd {
	return tea.Batch(
		textinput.Blink,
		sendClientHelloCmd(m.Sess),
		waitForFrameCmd(m.Sess.Incoming()),
	)
}

func sendClientHelloCmd(sess session.Session) tea.Cmd {
	return func() tea.Msg {
		hello := &protocol.ClientHelloFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "hello",
			ClientName:    "unsql-tui",
			ClientVersion: "0.2.0",
		}
		return sendFrame(sess, hello)
	}
}

func sendSubmitCmd(sess session.Session, requestID string, prompt string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.SubmitRequestFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "submit_request",
			RequestID:     requestID,
			Prompt:        prompt,
		}
		return sendFrame(sess, frame)
	}
}

func sendCancelCmd(sess session.Session, requestID string) tea.Cmd {
	return func() tea.Msg {
		cancel := &protocol.CancelFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "cancel",
			RequestID:     requestID,
		}
		return sendFrame(sess, cancel)
	}
}

func sendCommandCmd(sess session.Session, commandLine string) tea.Cmd {
	return func() tea.Msg {
		cmdFrame := &protocol.CommandFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "command",
			CommandLine:   commandLine,
		}
		return sendFrame(sess, cmdFrame)
	}
}

func sendClarificationResponseCmd(sess session.Session, requestID, questionID, answer string) tea.Cmd {
	return func() tea.Msg {
		frame := &protocol.ClarificationResponseFrame{
			SchemaVersion: protocol.ProtocolVersion,
			FrameID:       generateID("frm"),
			Type:          "clarification_response",
			RequestID:     requestID,
			QuestionID:    questionID,
			Answer:        answer,
		}
		return sendFrame(sess, frame)
	}
}

func waitForFrameCmd(incoming <-chan protocol.CoreFrame) tea.Cmd {
	return func() tea.Msg {
		frame, ok := <-incoming
		if !ok {
			return CoreDisconnectedMsg{}
		}
		return CoreFrameMsg{Frame: frame}
	}
}

func generateID(prefix string) string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return fmt.Sprintf("%s_%s%d", prefix, hex.EncodeToString(b), time.Now().UnixNano()%10000)
}

// Update handles state transitions purely without performing any blocking I/O.
func (m Model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	var cmds []tea.Cmd

	switch msg := msg.(type) {
	case tea.WindowSizeMsg:
		m.Width = msg.Width
		m.Height = msg.Height
		w := msg.Width - 14
		if w < 20 {
			w = 20
		}
		m.Input.SetWidth(w)
		return m, nil

	case tea.KeyPressMsg, tea.PasteMsg:
		key := ""
		if pressed, ok := msg.(tea.KeyPressMsg); ok {
			key = pressed.String()
		}
		if m.CommandPanel != nil && m.PendingApproval == nil {
			width, height := min(m.Width-4, 104), m.Height-6
			switch key {
			case "ctrl+c":
				m.Done = true
				return m, tea.Quit
			case "esc", "q", "enter":
				m.CommandPanel = nil
			case "up":
				m.CommandPanel.scroll(width, height, -1)
			case "down":
				m.CommandPanel.scroll(width, height, 1)
			case "pgup":
				_, page := m.CommandPanel.viewport(width, height)
				m.CommandPanel.scroll(width, height, -page)
			case "pgdown":
				_, page := m.CommandPanel.viewport(width, height)
				m.CommandPanel.scroll(width, height, page)
			}
			return m, nil
		}
		// 1. Model Picker Modal
		if m.ActiveModelPicker != nil {
			if key == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			selectedModel, closed, cmd := m.ActiveModelPicker.Update(msg)
			if selectedModel != "" {
				m.ActiveModelPicker = nil
				return m, sendSwitchModelCmd(m.Sess, selectedModel)
			}
			if closed {
				m.ActiveModelPicker = nil
				return m, nil
			}
			return m, cmd
		}

		if m.ActiveProfilePicker != nil {
			if key == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			profile, closed, cmd := m.ActiveProfilePicker.Update(msg)
			if closed {
				m.ActiveProfilePicker = nil
			}
			if profile != "" {
				m.InFlightTurn = true
				return m, sendSwitchConnectionCmd(m.Sess, profile)
			}
			return m, cmd
		}

		// Legacy cores accepted the connection form by profile alias.
		if m.ActiveConnectionForm != nil {
			if key == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			cfg, closed, cmd := m.ActiveConnectionForm.Update(msg)
			if cfg != nil {
				m.ActiveConnectionForm = nil
				return m, sendSwitchConnectionCmd(m.Sess, cfg.Database)
			}
			if closed {
				m.ActiveConnectionForm = nil
				return m, nil
			}
			return m, cmd
		}

		// 3. Export Query to CSV Modal
		if m.ActiveExportDialog != nil {
			if key == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			req, closed, cmd := m.ActiveExportDialog.Update(msg)
			if req != nil {
				m.ActiveExportDialog = nil
				cmdStr := fmt.Sprintf("/export %q %s", req.Filename, req.Query)
				return m, sendCommandCmd(m.Sess, cmdStr)
			}
			if closed {
				m.ActiveExportDialog = nil
				return m, nil
			}
			return m, cmd
		}

		// 4. Clarification Modal (Packet 10.13(e),(f))
		if m.ActiveClarification != nil {
			if key == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			if len(m.ActiveClarification.Group) > 0 {
				clarification := m.ActiveClarification
				commit, cancel, cmd := clarification.updateGroup(msg)
				if cancel {
					m.ActiveClarification = nil
					return m, sendCancelCmd(m.Sess, m.requestID())
				}
				if commit {
					m.ActiveClarification = nil
					return m, func() tea.Msg {
						return sendFrame(m.Sess, &protocol.ClarificationResponseFrame{
							SchemaVersion: protocol.ProtocolVersion, FrameID: generateID("frm"),
							Type: "clarification_response", RequestID: m.requestID(),
							QuestionID: clarification.QuestionID, Answers: clarification.Answers,
						})
					}
				}
				return m, cmd
			}
			chosen, closed, cmd := m.ActiveClarification.Update(msg)
			if chosen != "" {
				questionID := m.ActiveClarification.QuestionID
				requestID := m.ActiveRequestID
				if requestID == "" {
					requestID = m.ActiveClarification.TurnID
				}
				m.Cards = append(m.Cards, Card{
					ID:      generateID("crd"),
					Type:    CardUserInput,
					Header:  "> " + chosen,
					Summary: chosen,
				})
				m.SelectedCard = len(m.Cards) - 1
				m.ActiveClarification = nil
				return m, sendClarificationResponseCmd(m.Sess, requestID, questionID, chosen)
			}
			if closed {
				m.ActiveClarification = nil
				return m, sendCancelCmd(m.Sess, m.requestID())
			}
			return m, cmd
		}

		// 5. Operator Approval Gate Modal (D-168, D-100)
		if m.State == StateAwaitingApproval && m.PendingApproval != nil {
			if key == "ctrl+c" {
				m.Done = true
				return m, tea.Quit
			}
			if m.Width < 36 || m.Height < 14 {
				if key != "esc" {
					return m, nil
				}
			}
			if m.PendingApproval.scroll(key, min(m.Width-4, 104), m.Height-2) {
				return m, nil
			}
			res, cmd := m.PendingApproval.Update(msg)
			if res != nil {
				challengeID := m.PendingApproval.ChallengeID
				turnID := m.PendingApproval.TurnID
				stmt := m.PendingApproval.StatementSQL
				approved := res.Approved
				typed := res.TypedConfirmation

				header := "[APPROVAL GRANTED]"
				summary := fmt.Sprintf("Operator approved action %s", stmt)
				if !approved {
					header = "[APPROVAL DENIED]"
					summary = fmt.Sprintf("Operator denied action %s", stmt)
				}
				m.Cards = append(m.Cards, Card{
					ID:      generateID("crd"),
					Type:    CardEvent,
					Header:  header,
					Summary: summary,
				})
				m.SelectedCard = len(m.Cards) - 1
				m.PendingApproval = nil
				m.State = StateInFlight

				reqID := m.requestID()
				if reqID == "" {
					reqID = turnID
				}

				return m, sendApprovalResponseCmd(m.Sess, reqID, challengeID, approved, typed)
			}
			return m, cmd
		}

		// 6. Focus Engine: Record Inspector Modal (EXECUTION.md §5.1)
		if !m.InFlightTurn && m.Focus != FocusInspector && m.Input.Value() == "" {
			switch key {
			case "[", "]":
				if m.browseResults(key == "[") {
					return m, nil
				}
			}
		}

		switch key {
		case "f3", "f4":
			title, content := "Generated SQL", m.findLatestSQLCode()
			if key == "f4" {
				title, content = "Request", m.findLatestUserPrompt()
			}
			if content != "" {
				m.CommandPanel = &commandPanel{command: title, output: content, ok: true}
			}
			return m, nil
		case "ctrl+y":
			if sql := m.findLatestSQLCode(); sql != "" && m.Stage == StageWorkstation {
				return m, tea.SetClipboard(sql)
			}
			return m, nil
		}

		if m.Focus == FocusInspector {
			switch key {
			case "c":
				return m, tea.SetClipboard(m.findLatestSQLCode())
			case "y":
				record, err := json.Marshal(struct {
					Columns []string `json:"columns"`
					Values  []string `json:"values"`
				}{m.Grid.Columns, m.Grid.SelectedRowData()})
				if err == nil {
					return m, tea.SetClipboard(string(record))
				}
				return m, nil
			case "esc", "q":
				m.Focus = FocusTable
				return m, nil
			case "up", "k":
				m.Grid.CursorUp()
				m.InspectorOffset = 0
				return m, nil
			case "down", "j":
				m.Grid.CursorDown()
				m.InspectorOffset = 0
				return m, nil
			case "pgup", "pgdown":
				fields := recordInspectorFields(m.Grid.Columns, m.Grid.SelectedRowData(), min(m.Width-4, 104))
				page := recordInspectorPage(fields, m.Height-2)
				last := len(fields) - page
				if key == "pgup" {
					page = -page
				}
				m.InspectorOffset = min(last, max(0, min(last, m.InspectorOffset)+page))
				return m, nil
			case "ctrl+c":
				m.Done = true
				return m, tea.Quit
			}
			return m, nil
		}

		// 7. Focus Engine: 2D Data Grid Navigation (EXECUTION.md §5.1, §5.2)
		if m.Focus == FocusTable {
			switch key {
			case "c":
				return m, tea.SetClipboard(m.findLatestSQLCode())
			case "esc", "i":
				m.Focus = FocusInput
				m.Grid.HasFocus = false
				return m, nil
			case "enter":
				if m.Grid.TotalRows() > 0 {
					m.Focus = FocusInspector
					m.InspectorOffset = 0
				}
				return m, nil
			case "up", "k":
				m.Grid.CursorUp()
				return m, nil
			case "down", "j":
				m.Grid.CursorDown()
				return m, nil
			case "left", "h":
				m.Grid.PanLeft()
				return m, nil
			case "right", "l":
				m.Grid.PanRight()
				return m, nil
			case "pgup", "pageup", "ctrl+u":
				m.Grid.PageUp()
				return m, nil
			case "pgdown", "pagedown", "ctrl+d":
				m.Grid.PageDown()
				return m, nil
			case "home":
				m.Grid.Home()
				return m, nil
			case "end":
				m.Grid.End()
				return m, nil
			case "t", "f2":
				m.ThoughtExpanded = !m.ThoughtExpanded
				return m, nil
			case "x":
				m.ActiveExportDialog = NewExportDialogState(m.getLastSelectQuery(), "export.csv")
				return m, nil
			case "tab":
				if m.Mode == "plan" {
					m.Mode = "build"
				} else {
					m.Mode = "plan"
				}
				m.Grid.WorkflowMode = m.Mode
				return m, sendCommandCmd(m.Sess, "/mode "+m.Mode)
			case "ctrl+c":
				m.Done = true
				return m, tea.Quit
			}
			return m, nil
		}

		// 8. Anchored Slash Command Popover Navigation (when input starts with "/")
		currTrimmed := strings.TrimSpace(m.Input.Value())
		if strings.HasPrefix(currTrimmed, "/") && !strings.Contains(currTrimmed, " ") {
			matched := FilterSlashCommands(currTrimmed)
			if len(matched) > 0 {
				switch key {
				case "up":
					if m.CommandPopoverIndex > 0 {
						m.CommandPopoverIndex--
					} else {
						m.CommandPopoverIndex = len(matched) - 1
					}
					return m, nil
				case "down":
					if m.CommandPopoverIndex < len(matched)-1 {
						m.CommandPopoverIndex++
					} else {
						m.CommandPopoverIndex = 0
					}
					return m, nil
				case "tab":
					if m.CommandPopoverIndex >= 0 && m.CommandPopoverIndex < len(matched) {
						m.Input.SetValue(matched[m.CommandPopoverIndex].Command + " ")
						m.Input.CursorEnd()
						return m, nil
					}
				case "esc":
					m.Input.Reset()
					return m, nil
				}
			}
		}

		switch key {
		case "ctrl+m":
			m.ActiveModelPicker = NewModelPickerState(nil)
			return m, nil

		case "ctrl+o":
			if !m.InFlightTurn {
				m.InFlightTurn = true
				return m, sendCommandCmd(m.Sess, "/connect")
			}
			return m, nil

		case "ctrl+e":
			m.ActiveExportDialog = NewExportDialogState(m.getLastSelectQuery(), "export.csv")
			return m, nil

		case "f2":
			if m.Stage == StageWorkstation {
				m.ThoughtExpanded = !m.ThoughtExpanded
				return m, nil
			}

		case "ctrl+c":
			if m.State == StateDisconnected || m.CtrlCPressedOnce {
				m.Done = true
				return m, tea.Quit
			}
			m.CtrlCPressedOnce = true
			if m.InFlightTurn {
				m.CancellationRequested = true
				m.OutcomeMessage = "[cancellation requested — press ctrl+c again to quit]"
				return m, sendCancelCmd(m.Sess, m.requestID())
			}
			m.OutcomeMessage = "[press Ctrl+C again to quit]"
			return m, nil

		case "tab":
			if m.Input.Value() == "" && !m.InFlightTurn && m.State != StateDisconnected {
				// Tab toggles workflow mode between "plan" and "build" (D-115, HOMESCREEN.md §5.1)
				if m.Mode == "plan" {
					m.Mode = "build"
				} else {
					m.Mode = "plan"
				}
				m.Grid.WorkflowMode = m.Mode
				if m.Stage == StageWorkstation || len(m.Cards) > 0 {
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardEvent,
						Header:  "[MODE TOGGLED]",
						Summary: fmt.Sprintf("Workflow mode set to %s (D-115)", m.Mode),
					})
					m.SelectedCard = len(m.Cards) - 1
				}
				return m, sendCommandCmd(m.Sess, "/mode "+m.Mode)
			}

		case "enter":
			inputVal := strings.TrimSpace(m.Input.Value())
			if inputVal != "" && !m.InFlightTurn {
				// If user typed a slash prefix and selected a command from popover without args
				if strings.HasPrefix(inputVal, "/") && !strings.Contains(inputVal, " ") {
					matched := FilterSlashCommands(inputVal)
					if !isSlashAlias(inputVal) && len(matched) > 0 && m.CommandPopoverIndex < len(matched) &&
						(m.CommandPopoverIndex > 0 || matched[0].Command != inputVal) {
						inputVal = matched[m.CommandPopoverIndex].Command
					}
				}
				cleanLower := strings.ToLower(inputVal)
				bare := strings.TrimPrefix(cleanLower, "/")
				bare = strings.TrimPrefix(bare, ".")
				if bare == "exit" || bare == "quit" {
					m.Done = true
					return m, tea.Quit
				}
				if m.State == StateDisconnected {
					return m, nil
				}
				m.CommandPopoverIndex = 0
				m.Input.Reset()

				// Local /clear resets back to StageHome Launchpad
				if bare == "clear" {
					m.resetWorkspace(m.Mode)
					return m, nil
				}

				// Packet 10.13(g): Reserved commands that never reach the model
				switch {
				case bare == "connect":
					m.InFlightTurn = true
					return m, sendCommandCmd(m.Sess, "/connect")

				case bare == "model" || bare == "models":
					m.ActiveModelPicker = NewModelPickerState(nil)
					return m, nil

				case bare == "export" || bare == "to_csv" || bare == "to-csv":
					m.ActiveExportDialog = NewExportDialogState(m.getLastSelectQuery(), "export.csv")
					return m, nil
				}

				switch {
				case strings.HasPrefix(bare, "export ") || strings.HasPrefix(bare, "to_csv ") || strings.HasPrefix(bare, "to-csv "):
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> " + inputVal,
						Summary: "export (exporting query results)",
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendCommandCmd(m.Sess, inputVal)

				case strings.HasPrefix(bare, "set apikey") || strings.HasPrefix(bare, "set api-key"):
					m.CommandPanel = &commandPanel{
						command: "Provider credentials",
						output:  "Set a provider environment variable or keyring reference locally, then use /model.",
						ok:      true,
					}
					return m, nil

				case bare == "list":
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> list",
						Summary: "list (reserved: introspecting tables)",
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendCommandCmd(m.Sess, "/tables")

				case bare == "functions":
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> functions",
						Summary: "functions (reserved: introspecting routines)",
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendCommandCmd(m.Sess, "/routines")
				}

				// If there is an active conversational clarification prompt without options (Packet 10.13(e))
				if m.PendingClarificationQuestionID != "" {
					qID := m.PendingClarificationQuestionID
					m.PendingClarificationQuestionID = ""
					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> " + inputVal,
						Summary: inputVal,
					})
					m.SelectedCard = len(m.Cards) - 1
					return m, sendClarificationResponseCmd(m.Sess, m.ActiveTurnID, qID, inputVal)
				}

				// If command starts with '/' or '.', send as CommandFrame with zero client business logic (D-128, Packet 10.11)
				if bare == "disconnect" {
					inputVal = "/disconnect"
				}
				if strings.HasPrefix(inputVal, "/") || strings.HasPrefix(inputVal, ".") {
					m.InFlightTurn = true
					m.ActiveTurnID = generateID("turn")
					m.OutcomeMessage = ""
					m.CtrlCPressedOnce = false
					m.CancellationRequested = false

					m.Cards = append(m.Cards, Card{
						ID:      generateID("crd"),
						Type:    CardUserInput,
						Header:  "> " + inputVal,
						Summary: inputVal,
					})
					m.SelectedCard = len(m.Cards) - 1

					return m, sendCommandCmd(m.Sess, inputVal)
				}

				m.Stage = StageWorkstation
				m.LastPrompt = inputVal
				m.LastSQL = ""
				m.Grid = NewGridModel(nil, nil, m.Mode)
				m.ActivePlan = nil
				m.ThoughtTrace = ""
				m.ThoughtDetails = nil
				m.ExecutionMessages = nil
				m.Focus = FocusInput
				m.InFlightTurn = true
				m.ActiveRequestID = generateID("req")
				m.ActiveTurnID = m.ActiveRequestID
				m.OutcomeMessage = ""
				m.CtrlCPressedOnce = false
				m.CancellationRequested = false

				m.Cards = append(m.Cards, Card{
					ID:      generateID("crd"),
					Type:    CardUserInput,
					Header:  "> " + inputVal,
					Summary: inputVal,
				})
				m.SelectedCard = len(m.Cards) - 1

				return m, sendSubmitCmd(m.Sess, m.ActiveRequestID, inputVal)
			}

			// If input is empty and a card is selected, toggle expansion
			if m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				m.Cards[m.SelectedCard].Expanded = !m.Cards[m.SelectedCard].Expanded
				return m, nil
			}

		case "up":
			if m.Input.Value() == "" && m.Grid.TotalRows() > 0 {
				m.Focus = FocusTable
				m.Grid.HasFocus = true
				return m, nil
			}
			if m.Input.Value() == "" && len(m.Cards) > 0 {
				if m.SelectedCard > 0 {
					m.SelectedCard--
				} else if m.SelectedCard == -1 {
					m.SelectedCard = len(m.Cards) - 1
				}
				return m, nil
			}

		case "down":
			if m.Input.Value() == "" && len(m.Cards) > 0 {
				if m.SelectedCard < len(m.Cards)-1 {
					m.SelectedCard++
				}
				return m, nil
			}

		case "pgup", "pageup", "page_up":
			if m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable && c.Expanded {
					c.TableOffset -= 10
					if c.TableOffset < 0 {
						c.TableOffset = 0
					}
					return m, nil
				}
			}

		case "pgdown", "pagedown", "page_down":
			if m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable && c.Expanded {
					maxOffset := c.TotalRows - 1
					if maxOffset < 0 {
						maxOffset = 0
					}
					c.TableOffset += 10
					if c.TableOffset > maxOffset {
						c.TableOffset = maxOffset
					}
					return m, nil
				}
			}

		case "home":
			if m.Input.Value() == "" && m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable {
					c.TableOffset = 0
					return m, nil
				}
			}

		case "end":
			if m.Input.Value() == "" && m.SelectedCard >= 0 && m.SelectedCard < len(m.Cards) {
				c := &m.Cards[m.SelectedCard]
				if c.Type == CardTable {
					offset := c.TotalRows - 10
					if offset < 0 {
						offset = 0
					}
					c.TableOffset = offset
					return m, nil
				}
			}

		case "ctrl+q":
			if !m.InFlightTurn {
				m.Done = true
				return m, tea.Quit
			}

		case "esc":
			if m.SelectedCard >= 0 {
				m.SelectedCard = -1
				return m, nil
			}
			m.CommandPopoverIndex = 0
			m.Input.Reset()
			return m, nil

		default:
			if m.CtrlCPressedOnce && !m.CancellationRequested {
				m.CtrlCPressedOnce = false
				m.OutcomeMessage = ""
			}
		}

	case CoreFrameMsg:
		if msg.Frame == nil {
			return m, waitForFrameCmd(m.Sess.Incoming())
		}
		m.handleCoreFrame(msg.Frame)
		return m, waitForFrameCmd(m.Sess.Incoming())

	case coreSendErrorMsg:
		m.disconnectCore("Could not send a request to the core.")
		return m, nil

	case CoreDisconnectedMsg:
		m.disconnectCore("Core session closed.")
		return m, nil
	}

	// Update text input component
	var inputCmd tea.Cmd
	prevInput := m.Input.Value()
	m.Input, inputCmd = m.Input.Update(msg)
	if m.Input.Value() != prevInput {
		m.CommandPopoverIndex = 0
	}
	if inputCmd != nil {
		cmds = append(cmds, inputCmd)
	}

	return m, tea.Batch(cmds...)
}

func (m *Model) disconnectCore(reason string) {
	if m.InFlightTurn || m.PendingApproval != nil {
		m.LastOutcome = OutcomeUnknown
		m.OutcomeMessage = "[UNKNOWN OUTCOME] Lost connection to the core during the turn (D-168). Use /quit to exit."
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "[UNKNOWN OUTCOME] Core connection closed during the turn",
			Summary: "The turn stopped before its final outcome was confirmed. No automatic retry will occur.",
		})
	} else if m.State != StateDisconnected {
		m.OutcomeMessage = "[DISCONNECTED] " + reason + " Use /quit to exit."
	}
	m.State = StateDisconnected
	m.Focus = FocusInput
	m.Grid.HasFocus = false
	m.InFlightTurn = false
	m.ActiveTurnID = ""
	m.ActiveRequestID = ""
	m.PendingApproval = nil
	m.ActiveClarification = nil
	m.PendingClarificationQuestionID = ""
	m.ActiveModelPicker = nil
	m.ActiveProfilePicker = nil
	m.ActiveConnectionForm = nil
	m.ActiveExportDialog = nil
	m.CommandPanel = nil
}

func (m *Model) resetWorkspace(mode string) {
	m.Stage = StageHome
	m.Focus = FocusInput
	m.Cards = nil
	m.SelectedCard = -1
	m.ResultOffset = 0
	m.InspectorOffset = 0
	m.Grid = NewGridModel(nil, nil, mode)
	m.ActivePlan = nil
	m.LastPrompt = ""
	m.LastSQL = ""
	m.OutcomeMessage = ""
	m.LastOutcome = ""
	m.ThoughtExpanded = false
	m.ThoughtTrace = ""
	m.ThoughtDetails = nil
	m.ExecutionMessages = nil
	m.CommandPanel = nil
	m.PendingClarificationQuestionID = ""
}

func (m *Model) handleCoreFrame(frame protocol.CoreFrame) {
	switch f := frame.(type) {
	case *protocol.CoreHelloAckFrame:
		m.HandshakeDone = true
		m.State = StateConnected
		m.ServerVersion = f.ServerVersion
		m.SessionID = f.SessionID
		m.ConnectionID = f.ConnectionID
		m.DatabaseName = f.DatabaseName
		m.Mode = f.Mode
		m.Grid.WorkflowMode = f.Mode
		m.AccessLevel = f.AccessLevel
		m.EngineName, m.EngineVersion, m.DatabaseUser = f.Engine, f.EngineVersion, f.DatabaseUser

	case *protocol.StatusFrame:
		if m.ConnectionID != "" &&
			(m.ConnectionID != f.ConnectionID || m.DatabaseName != f.DatabaseName) {
			m.resetWorkspace(f.Mode)
		}
		m.ConnectionID = f.ConnectionID
		m.DatabaseName = f.DatabaseName
		m.Mode = f.Mode
		m.Grid.WorkflowMode = f.Mode
		m.AccessLevel = f.AccessLevel
		m.ActiveModel = f.ActiveModel
		if f.Engine != "" || f.DatabaseName == "(none)" {
			m.EngineName, m.EngineVersion, m.DatabaseUser = f.Engine, f.EngineVersion, f.DatabaseUser
		}

		if f.ActiveTurnID != nil && *f.ActiveTurnID != "" {
			m.InFlightTurn = true
			m.ActiveTurnID = *f.ActiveTurnID
			if m.PendingApproval == nil {
				m.State = StateInFlight
			}
		} else {
			if m.InFlightTurn {
				m.InFlightTurn = false
				m.ActiveTurnID = ""
				m.CancellationRequested = false
				m.CtrlCPressedOnce = false
			}
			if m.State == StateInFlight {
				m.State = StateConnected
			}
		}

		if f.StepSummary != nil && *f.StepSummary != "" && m.Stage == StageWorkstation && m.InFlightTurn {
			summaryText := *f.StepSummary
			m.Cards = append(m.Cards, Card{
				ID:      generateID("crd"),
				Type:    CardEvent,
				Header:  "[STATUS]",
				Summary: summaryText,
			})
		}

	case *protocol.EventFrame:
		m.processEventFrame(f)

	case *protocol.ApprovalRequestFrame:
		m.State = StateAwaitingApproval
		m.Stage = StageWorkstation
		m.PendingApproval = NewApprovalState(f)
		if f.TurnID != "" {
			m.ActiveTurnID = f.TurnID
		}
		if f.StatementSQL != "" {
			m.LastSQL = f.StatementSQL
		}
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "[APPROVAL REQUIRED]",
			Summary: fmt.Sprintf("SQL: %s (risk: %s)", f.StatementSQL, f.RiskClass),
			Details: fmt.Sprintf("Targets: %v\nPlan: %s\nTyped confirmation: %v",
				f.Targets, f.VerificationPlan, f.RequiresTypedConfirmation),
		})

	case *protocol.ClarificationRequestFrame:
		m.Stage = StageWorkstation
		if len(f.Options) > 0 || f.InputType != nil || len(f.Questions) > 0 {
			m.ActiveClarification = NewClarificationState(f)
		} else {
			m.PendingClarificationQuestionID = f.QuestionID
		}
		m.Cards = append(m.Cards, Card{
			ID:        generateID("crd"),
			Type:      CardAIResponse,
			Header:    "[CLARIFY]",
			Summary:   f.QuestionText,
			IsClarify: true,
		})

	case *protocol.ErrorFrame:
		if f.Code == "busy" && m.InFlightTurn {
			m.OutcomeMessage = "[BUSY] " + f.Message
			return
		}
		m.LastOutcome = OutcomeFailed
		m.OutcomeMessage = fmt.Sprintf("[FAILED] %s", f.Message)
		m.InFlightTurn = false
		m.ActiveTurnID = ""
		m.ActiveRequestID = ""
		m.PendingApproval = nil
		if m.HandshakeDone && m.State != StateDisconnected {
			m.State = StateConnected
		}
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  fmt.Sprintf("[ERROR: %s]", f.Code),
			Summary: f.Message,
		})
	}
}

func (m *Model) processEventFrame(f *protocol.EventFrame) {
	if requestID, _ := f.Payload["request_id"].(string); requestID != "" &&
		requestID != m.ActiveRequestID {
		return
	}
	if sqlStr, ok := f.Payload["sql"].(string); ok && sqlStr != "" {
		m.LastSQL = sqlStr
	} else if stmtStr, ok := f.Payload["statement_sql"].(string); ok && stmtStr != "" {
		m.LastSQL = stmtStr
	}

	switch f.EventType {
	case "profile_result":
		success, _ := f.Payload["success"].(bool)
		summary, _ := f.Payload["summary"].(string)
		if !success {
			m.CommandPanel = &commandPanel{command: "Connection unavailable", output: summary}
		}
	case "turn_result":
		outcome, _ := f.Payload["outcome"].(string)
		summary, _ := f.Payload["summary"].(string)
		m.InFlightTurn = false
		m.ActiveTurnID = ""
		m.ActiveRequestID = ""
		m.State = StateConnected
		m.PendingApproval = nil
		m.LastOutcome = outcome
		m.OutcomeMessage = "[" + strings.ToUpper(outcome) + "] " + summary
		m.CancellationRequested = false
		m.CtrlCPressedOnce = false

	case "turn.routed", "schema.grounded", "exec.intent", "exec.outcome", "plan.generated":
		label := map[string]string{
			"turn.routed": "Request routed", "schema.grounded": "Schema grounded",
			"exec.intent": "Execution requested", "exec.outcome": "Execution returned",
			"plan.generated": "Plan generated",
		}[f.EventType]
		m.ThoughtTrace = label
		m.ThoughtDetails = append(m.ThoughtDetails, label)
		if f.EventType == "exec.outcome" {
			m.recordExecutionOutcome(f.Payload)
		}
	case "plan_generated":
		summary, _ := f.Payload["summary"].(string)
		var steps []PlanStep
		if rawSteps, ok := f.Payload["steps"].([]any); ok {
			for i, r := range rawSteps {
				desc := fmt.Sprintf("%v", r)
				steps = append(steps, PlanStep{
					Index:       i + 1,
					Description: desc,
					Status:      "PENDING",
				})
			}
		}
		m.ActivePlan = steps
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:       generateID("crd"),
			Type:     CardPlan,
			Header:   "[PLAN GENERATED]",
			Summary:  summary,
			Expanded: true,
		})

	case "step_started":
		if stepIdx, ok := f.Payload["step_index"].(float64); ok {
			idx := int(stepIdx)
			if idx > 0 && idx <= len(m.ActivePlan) {
				m.ActivePlan[idx-1].Status = "RUNNING"
			}
		}
		desc, _ := f.Payload["description"].(string)
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "-> Step Started",
			Summary: desc,
		})

	case "step_completed":
		if stepIdx, ok := f.Payload["step_index"].(float64); ok {
			idx := int(stepIdx)
			if idx > 0 && idx <= len(m.ActivePlan) {
				m.ActivePlan[idx-1].Status = "DONE"
			}
		}
		summary, _ := f.Payload["summary"].(string)
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "OK Step Completed",
			Summary: summary,
		})

	case "step_failed":
		if stepIdx, ok := f.Payload["step_index"].(float64); ok {
			idx := int(stepIdx)
			if idx > 0 && idx <= len(m.ActivePlan) {
				m.ActivePlan[idx-1].Status = "FAILED"
			}
		}
		summary, _ := f.Payload["summary"].(string)
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "FAIL Step Failed",
			Summary: summary,
		})

	case "repair_attempt", "repair_started":
		m.LastOutcome = OutcomeRepairing
		m.OutcomeMessage = "[REPAIRING] Attempting automated SQL repair..."
		summary, _ := f.Payload["summary"].(string)
		if summary == "" {
			summary = "Automated repair in progress"
		}
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  "[REPAIRING]",
			Summary: summary,
		})

	case "table_result", "query_result":
		sql, _ := f.Payload["sql"].(string)
		turnID, _ := f.Payload["turn_id"].(string)
		var cols []string
		if rawCols, ok := f.Payload["columns"].([]any); ok {
			for _, c := range rawCols {
				cols = append(cols, fmt.Sprintf("%v", c))
			}
		}
		var rows [][]string
		if rawRows, ok := f.Payload["rows"].([]any); ok {
			for _, r := range rawRows {
				if rowSlice, ok := r.([]any); ok {
					var row []string
					for _, cell := range rowSlice {
						row = append(row, displayCell(cell))
					}
					rows = append(rows, row)
				}
			}
		}
		m.Grid = NewGridModel(cols, rows, m.Mode)
		m.ResultOffset = 0
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:           generateID("crd"),
			Type:         CardTable,
			Header:       "[QUERY RESULT]",
			Summary:      fmt.Sprintf("%d rows returned", len(rows)),
			Details:      sql,
			ResultTurnID: turnID,
			Columns:      cols,
			Rows:         rows,
			TotalRows:    len(rows),
			Expanded:     true,
		})
		m.SelectedCard = len(m.Cards) - 1

	case "schema_diff", "data_diff":
		var adds, dels []string
		if rawAdds, ok := f.Payload["additions"].([]any); ok {
			for _, a := range rawAdds {
				adds = append(adds, fmt.Sprintf("%v", a))
			}
		}
		if rawDels, ok := f.Payload["deletions"].([]any); ok {
			for _, d := range rawDels {
				dels = append(dels, fmt.Sprintf("%v", d))
			}
		}
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:        generateID("crd"),
			Type:      CardDiff,
			Header:    "[DIFF]",
			Summary:   fmt.Sprintf("+%d / -%d changes", len(adds), len(dels)),
			Additions: adds,
			Deletions: dels,
			Expanded:  true,
		})

	case "source_diff":
		objectName, _ := f.Payload["object_name"].(string)
		if objectName == "" {
			objectName = "routine/view"
		}
		var adds, dels []string
		if rawAdds, ok := f.Payload["additions"].([]any); ok {
			for _, a := range rawAdds {
				adds = append(adds, fmt.Sprintf("%v", a))
			}
		}
		if rawDels, ok := f.Payload["deletions"].([]any); ok {
			for _, d := range rawDels {
				dels = append(dels, fmt.Sprintf("%v", d))
			}
		}
		m.Stage = StageWorkstation
		m.Cards = append(m.Cards, Card{
			ID:        generateID("crd"),
			Type:      CardSourceDiff,
			Header:    fmt.Sprintf("[SOURCE DIFF: %s]", objectName),
			Summary:   fmt.Sprintf("+%d / -%d lines", len(adds), len(dels)),
			Additions: adds,
			Deletions: dels,
			Expanded:  true,
		})

	case "command_result":
		cmd, _ := f.Payload["command"].(string)
		success, _ := f.Payload["success"].(bool)
		output, _ := f.Payload["output"].(string)
		if cmd == "/connect" {
			m.InFlightTurn = false
			if profiles, ok := f.Payload["profiles"].([]any); ok {
				var names []string
				for _, profile := range profiles {
					if name, ok := profile.(string); ok {
						names = append(names, name)
					}
				}
				m.ActiveProfilePicker = newPicker(names, "DATABASE CONNECTIONS", "Filter profiles…")
			} else {
				m.ActiveConnectionForm = NewConnectionFormState(m.EngineName, m.DatabaseName)
			}
			return
		}
		header := fmt.Sprintf("[OK: %s]", cmd)
		if !success {
			header = fmt.Sprintf("[FAILED: %s]", cmd)
		}
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  header,
			Summary: output,
			Details: output,
		})
		m.CommandPanel = &commandPanel{command: cmd, output: output, ok: success}
		m.InFlightTurn = false
		m.ActiveTurnID = ""
		m.ActiveRequestID = ""

	case "turn_completed", "turn.completed":
		m.InFlightTurn = false
		m.ActiveTurnID = ""
		m.State = StateConnected
		m.PendingApproval = nil
		m.Stage = StageWorkstation
		hasFailedStep := false
		for _, s := range m.ActivePlan {
			if s.Status == "FAILED" {
				hasFailedStep = true
				break
			}
		}
		if hasFailedStep {
			m.LastOutcome = OutcomePartial
			m.OutcomeMessage = "[PARTIAL] Turn completed with failures. anything else?"
		} else if m.CancellationRequested {
			m.LastOutcome = OutcomeCancelled
			m.OutcomeMessage = "[CANCELLED] Operation cancelled by operator. anything else?"
		} else {
			m.LastOutcome = OutcomeSuccess
			m.OutcomeMessage = "anything else?"
		}
		m.CancellationRequested = false
		m.CtrlCPressedOnce = false

	default:
		m.Cards = append(m.Cards, Card{
			ID:      generateID("crd"),
			Type:    CardEvent,
			Header:  fmt.Sprintf("[%s]", f.EventType),
			Summary: fmt.Sprintf("%v", f.Payload),
		})
	}
}

func (m *Model) recordExecutionOutcome(payload map[string]any) {
	if payload["status"] != "ok" {
		return
	}
	if notices, ok := payload["database_notices"].(string); ok && notices != "" {
		m.ExecutionMessages = append(m.ExecutionMessages, "DBMS_OUTPUT · "+notices)
	}
	if payload["transaction_outcome"] != "committed" {
		return
	}
	kind, _ := payload["parsed_kind"].(string)
	switch kind {
	case "insert", "update", "delete", "merge":
		count, ok := payload["rows_affected"].(json.Number)
		if !ok {
			return
		}
		rows, err := count.Int64()
		if err != nil || rows < 0 {
			return
		}
		unit := "rows"
		if rows == 1 {
			unit = "row"
		}
		m.ExecutionMessages = append(
			m.ExecutionMessages, fmt.Sprintf("%s · %d %s changed", strings.ToUpper(kind), rows, unit),
		)
	}
}

func (m Model) requestID() string {
	if m.ActiveRequestID != "" {
		return m.ActiveRequestID
	}
	if m.ActiveTurnID != "" {
		return m.ActiveTurnID
	}
	if m.PendingApproval != nil && m.PendingApproval.TurnID != "" {
		return m.PendingApproval.TurnID
	}
	return ""
}

// getLastSelectQuery scans card history backwards to find the most recent SELECT query.
func (m Model) getLastSelectQuery() string {
	if result, _, count := m.selectedResult(); result != nil && (result.Details != "" || count > 1) {
		upper := strings.ToUpper(strings.TrimSpace(result.Details))
		if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") {
			return result.Details
		}
		return ""
	}
	if m.LastSQL != "" {
		upper := strings.ToUpper(strings.TrimSpace(m.LastSQL))
		if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") {
			return m.LastSQL
		}
	}
	for i := len(m.Cards) - 1; i >= 0; i-- {
		card := m.Cards[i]
		if card.Type == CardUserInput {
			txt := strings.TrimSpace(card.Header)
			txt = strings.TrimPrefix(txt, "> ")
			upper := strings.ToUpper(txt)
			if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") {
				return txt
			}
		}
		if card.Type == CardTable && card.Details != "" {
			upper := strings.ToUpper(card.Details)
			if strings.HasPrefix(upper, "SELECT") || strings.HasPrefix(upper, "WITH") {
				return card.Details
			}
		}
	}
	return ""
}
