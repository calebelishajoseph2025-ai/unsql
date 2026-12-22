// Package protocol defines the newline-delimited JSON frame contracts and serialization
// between the Go terminal client and Python core UI server (Phase 10, Packet 10.3-10.5, D-168).
package protocol

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"unicode/utf8"
)

// ProtocolVersion is the pinned protocol schema version.
const ProtocolVersion = "1.0"

// MaxFrameSize is the maximum allowed frame length in bytes (1 MiB).
const MaxFrameSize = 1048576

// Common sentinel errors for fail-closed decoding.
var (
	ErrFrameTooLarge      = errors.New("frame exceeds maximum allowed size (1 MiB)")
	ErrInvalidUTF8        = errors.New("frame is not valid UTF-8")
	ErrEmptyFrame         = errors.New("frame is empty")
	ErrUnsupportedVersion = errors.New("unsupported protocol schema_version")
	ErrUnknownType        = errors.New("unknown frame type")
	ErrMissingType        = errors.New("missing type field in frame")
)

// Frame is the common interface implemented by all frames.
type Frame interface {
	GetSchemaVersion() string
	GetFrameID() string
	GetType() string
}

// CoreFrame represents any frame sent from the Python core to the Go client.
type CoreFrame interface {
	Frame
	isCoreFrame()
}

// ClientFrame represents any frame sent from the Go client to the Python core.
type ClientFrame interface {
	Frame
	isClientFrame()
}

// =============================================================================
// Core-to-Client Frames
// =============================================================================

// CoreHelloAckFrame is sent by the core in response to ClientHelloFrame.
type CoreHelloAckFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	ServerVersion string `json:"server_version"`
	SessionID     string `json:"session_id"`
	ConnectionID  string `json:"connection_id"`
	DatabaseName  string `json:"database_name"`
	Engine        string `json:"engine,omitempty"`
	EngineVersion string `json:"engine_version,omitempty"`
	DatabaseUser  string `json:"database_user,omitempty"`
	Mode          string `json:"mode"`
	AccessLevel   string `json:"access_level"`
}

func (f *CoreHelloAckFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *CoreHelloAckFrame) GetFrameID() string       { return f.FrameID }
func (f *CoreHelloAckFrame) GetType() string          { return f.Type }
func (f *CoreHelloAckFrame) isCoreFrame()             {}
func (f *CoreHelloAckFrame) Validate() error {
	if f.FrameID == "" || f.ServerVersion == "" || f.SessionID == "" || f.ConnectionID == "" || f.DatabaseName == "" || f.Mode == "" || f.AccessLevel == "" {
		return errors.New("missing required fields in hello_ack")
	}
	return nil
}

// EventFrame carries a redacted runtime domain event.
type EventFrame struct {
	SchemaVersion string         `json:"schema_version"`
	FrameID       string         `json:"frame_id"`
	Type          string         `json:"type"`
	EventType     string         `json:"event_type"`
	Payload       map[string]any `json:"payload"`
}

func (f *EventFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *EventFrame) GetFrameID() string       { return f.FrameID }
func (f *EventFrame) GetType() string          { return f.Type }
func (f *EventFrame) isCoreFrame()             {}
func (f *EventFrame) Validate() error {
	if f.FrameID == "" || f.EventType == "" || f.Payload == nil {
		return errors.New("missing required fields in event")
	}
	return nil
}

// ApprovalRequestFrame is sent by the core when an action requires user approval.
type ApprovalRequestFrame struct {
	SchemaVersion             string         `json:"schema_version"`
	FrameID                   string         `json:"frame_id"`
	Type                      string         `json:"type"`
	ChallengeID               string         `json:"challenge_id"`
	TurnID                    string         `json:"turn_id"`
	StepID                    string         `json:"step_id"`
	StatementFingerprint      string         `json:"statement_fingerprint"`
	StatementSQL              string         `json:"statement_sql"`
	RiskClass                 string         `json:"risk_class"`
	Targets                   []string       `json:"targets"`
	MaskedParameters          map[string]any `json:"masked_parameters"`
	UndoAvailable             bool           `json:"undo_available"`
	UndoReason                *string        `json:"undo_reason"`
	VerificationPlan          string         `json:"verification_plan"`
	RequiresTypedConfirmation bool           `json:"requires_typed_confirmation"`
	ExpectedConfirmationText  *string        `json:"expected_confirmation_text"`
}

func (f *ApprovalRequestFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *ApprovalRequestFrame) GetFrameID() string       { return f.FrameID }
func (f *ApprovalRequestFrame) GetType() string          { return f.Type }
func (f *ApprovalRequestFrame) isCoreFrame()             {}
func (f *ApprovalRequestFrame) Validate() error {
	if f.FrameID == "" || f.ChallengeID == "" || f.TurnID == "" || f.StepID == "" || f.StatementFingerprint == "" || f.StatementSQL == "" || f.RiskClass == "" || f.Targets == nil || f.VerificationPlan == "" {
		return errors.New("missing required fields in approval_request")
	}
	return nil
}

// ClarificationRequestFrame is sent by the core when conversational clarification is needed.
type ClarificationRequestFrame struct {
	SchemaVersion string                  `json:"schema_version"`
	FrameID       string                  `json:"frame_id"`
	Type          string                  `json:"type"`
	QuestionID    string                  `json:"question_id"`
	TurnID        string                  `json:"turn_id"`
	QuestionText  string                  `json:"question_text"`
	Options       []string                `json:"options"`
	InputType     *string                 `json:"input_type,omitempty"`
	Questions     []ClarificationQuestion `json:"questions,omitempty"`
}

type ClarificationQuestion struct {
	QuestionID    string            `json:"question_id"`
	Title         string            `json:"title"`
	Options       map[string]string `json:"options"`
	CustomAllowed bool              `json:"custom_allowed"`
}

func (f *ClarificationRequestFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *ClarificationRequestFrame) GetFrameID() string       { return f.FrameID }
func (f *ClarificationRequestFrame) GetType() string          { return f.Type }
func (f *ClarificationRequestFrame) isCoreFrame()             {}
func (f *ClarificationRequestFrame) Validate() error {
	if f.FrameID == "" || f.QuestionID == "" || f.TurnID == "" || f.QuestionText == "" {
		return errors.New("missing required fields in clarification_request")
	}
	return nil
}

// StatusFrame notifies the client of state changes, turn progress, or mode changes.
type StatusFrame struct {
	SchemaVersion string  `json:"schema_version"`
	FrameID       string  `json:"frame_id"`
	Type          string  `json:"type"`
	Mode          string  `json:"mode"`
	AccessLevel   string  `json:"access_level"`
	ConnectionID  string  `json:"connection_id"`
	DatabaseName  string  `json:"database_name"`
	Engine        string  `json:"engine,omitempty"`
	EngineVersion string  `json:"engine_version,omitempty"`
	DatabaseUser  string  `json:"database_user,omitempty"`
	ActiveModel   string  `json:"active_model"`
	ActiveTurnID  *string `json:"active_turn_id"`
	StepSummary   *string `json:"step_summary"`
}

func (f *StatusFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *StatusFrame) GetFrameID() string       { return f.FrameID }
func (f *StatusFrame) GetType() string          { return f.Type }
func (f *StatusFrame) isCoreFrame()             {}
func (f *StatusFrame) Validate() error {
	if f.FrameID == "" || f.Mode == "" || f.AccessLevel == "" || f.DatabaseName == "" || f.ActiveModel == "" ||
		(f.ConnectionID == "" && f.DatabaseName != "(none)") {
		return errors.New("missing required fields in status")
	}
	return nil
}

// ErrorFrame communicates errors from the core.
type ErrorFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	Code          string `json:"code"`
	Message       string `json:"message"`
	Recoverable   bool   `json:"recoverable"`
}

func (f *ErrorFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *ErrorFrame) GetFrameID() string       { return f.FrameID }
func (f *ErrorFrame) GetType() string          { return f.Type }
func (f *ErrorFrame) isCoreFrame()             {}
func (f *ErrorFrame) Validate() error {
	if f.FrameID == "" || f.Code == "" || f.Message == "" {
		return errors.New("missing required fields in error")
	}
	return nil
}

// =============================================================================
// Client-to-Core Frames
// =============================================================================

// ClientHelloFrame is sent upon initial connection.
type ClientHelloFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	ClientName    string `json:"client_name"`
	ClientVersion string `json:"client_version"`
}

func (f *ClientHelloFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *ClientHelloFrame) GetFrameID() string       { return f.FrameID }
func (f *ClientHelloFrame) GetType() string          { return f.Type }
func (f *ClientHelloFrame) isClientFrame()           {}
func (f *ClientHelloFrame) Validate() error {
	if f.FrameID == "" || f.ClientName == "" || f.ClientVersion == "" {
		return errors.New("missing required fields in hello")
	}
	return nil
}

// SubmitRequestFrame submits a query or natural language prompt.
type SubmitRequestFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	RequestID     string `json:"request_id"`
	Prompt        string `json:"prompt"`
}

func (f *SubmitRequestFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *SubmitRequestFrame) GetFrameID() string       { return f.FrameID }
func (f *SubmitRequestFrame) GetType() string          { return f.Type }
func (f *SubmitRequestFrame) isClientFrame()           {}
func (f *SubmitRequestFrame) Validate() error {
	if f.FrameID == "" || f.RequestID == "" || f.Prompt == "" {
		return errors.New("missing required fields in submit_request")
	}
	return nil
}

// ApprovalResponseFrame responds to an ApprovalRequestFrame with single-use challenge_id.
type ApprovalResponseFrame struct {
	SchemaVersion     string  `json:"schema_version"`
	FrameID           string  `json:"frame_id"`
	Type              string  `json:"type"`
	RequestID         string  `json:"request_id"`
	ChallengeID       string  `json:"challenge_id"`
	Approved          bool    `json:"approved"`
	TypedConfirmation *string `json:"typed_confirmation"`
}

func (f *ApprovalResponseFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *ApprovalResponseFrame) GetFrameID() string       { return f.FrameID }
func (f *ApprovalResponseFrame) GetType() string          { return f.Type }
func (f *ApprovalResponseFrame) isClientFrame()           {}
func (f *ApprovalResponseFrame) Validate() error {
	if f.FrameID == "" || f.RequestID == "" || f.ChallengeID == "" {
		return errors.New("missing required fields in approval_response")
	}
	return nil
}

// ClarificationResponseFrame responds to a ClarificationRequestFrame.
type ClarificationResponseFrame struct {
	SchemaVersion string            `json:"schema_version"`
	FrameID       string            `json:"frame_id"`
	Type          string            `json:"type"`
	RequestID     string            `json:"request_id"`
	QuestionID    string            `json:"question_id"`
	Answer        string            `json:"answer"`
	Answers       map[string]string `json:"answers,omitempty"`
}

func (f *ClarificationResponseFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *ClarificationResponseFrame) GetFrameID() string       { return f.FrameID }
func (f *ClarificationResponseFrame) GetType() string          { return f.Type }
func (f *ClarificationResponseFrame) isClientFrame()           {}
func (f *ClarificationResponseFrame) Validate() error {
	if f.FrameID == "" || f.RequestID == "" || f.QuestionID == "" || f.Answer == "" && len(f.Answers) == 0 {
		return errors.New("missing required fields in clarification_response")
	}
	return nil
}

// CancelFrame requests cancellation of in-flight work.
type CancelFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	RequestID     string `json:"request_id"`
}

func (f *CancelFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *CancelFrame) GetFrameID() string       { return f.FrameID }
func (f *CancelFrame) GetType() string          { return f.Type }
func (f *CancelFrame) isClientFrame()           {}
func (f *CancelFrame) Validate() error {
	if f.FrameID == "" || f.RequestID == "" {
		return errors.New("missing required fields in cancel")
	}
	return nil
}

// CommandFrame executes a slash or dot command.
type CommandFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	CommandLine   string `json:"command_line"`
}

func (f *CommandFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *CommandFrame) GetFrameID() string       { return f.FrameID }
func (f *CommandFrame) GetType() string          { return f.Type }
func (f *CommandFrame) isClientFrame()           {}
func (f *CommandFrame) Validate() error {
	if f.FrameID == "" || f.CommandLine == "" {
		return errors.New("missing required fields in command")
	}
	return nil
}

// SwitchModelFrame requests switching the active AI model.
type SwitchModelFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	Provider      string `json:"provider"`
	Model         string `json:"model"`
}

func (f *SwitchModelFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *SwitchModelFrame) GetFrameID() string       { return f.FrameID }
func (f *SwitchModelFrame) GetType() string          { return f.Type }
func (f *SwitchModelFrame) isClientFrame()           {}
func (f *SwitchModelFrame) Validate() error {
	if f.FrameID == "" || f.Provider == "" || f.Model == "" {
		return errors.New("missing required fields in switch_model")
	}
	return nil
}

// SwitchConnectionFrame requests switching the active database connection.
type SwitchConnectionFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameID       string `json:"frame_id"`
	Type          string `json:"type"`
	ConnectionID  string `json:"connection_id"`
}

func (f *SwitchConnectionFrame) GetSchemaVersion() string { return f.SchemaVersion }
func (f *SwitchConnectionFrame) GetFrameID() string       { return f.FrameID }
func (f *SwitchConnectionFrame) GetType() string          { return f.Type }
func (f *SwitchConnectionFrame) isClientFrame()           {}
func (f *SwitchConnectionFrame) Validate() error {
	if f.FrameID == "" || f.ConnectionID == "" {
		return errors.New("missing required fields in switch_connection")
	}
	return nil
}

// =============================================================================
// Parser & Serializer Functions
// =============================================================================

type rawDiscriminant struct {
	SchemaVersion string `json:"schema_version"`
	Type          string `json:"type"`
}

// ParseCoreFrame parses and strictly validates a single core-to-client JSON frame.
// It fails closed on:
// - Size exceeding MaxFrameSize (1 MiB)
// - Invalid UTF-8 bytes
// - Invalid JSON syntax or unexpected extra fields (DisallowUnknownFields)
// - SchemaVersion != "1.0"
// - Unknown discriminant type
func ParseCoreFrame(data []byte) (CoreFrame, error) {
	if len(data) > MaxFrameSize {
		return nil, ErrFrameTooLarge
	}
	trimmed := bytes.TrimSpace(data)
	if len(trimmed) == 0 {
		return nil, ErrEmptyFrame
	}
	if !utf8.Valid(trimmed) {
		return nil, ErrInvalidUTF8
	}

	var d rawDiscriminant
	if err := json.Unmarshal(trimmed, &d); err != nil {
		return nil, fmt.Errorf("malformed json: %w", err)
	}

	if d.SchemaVersion != ProtocolVersion {
		return nil, fmt.Errorf("%w: got %q, expected %q", ErrUnsupportedVersion, d.SchemaVersion, ProtocolVersion)
	}

	var target CoreFrame
	switch d.Type {
	case "hello_ack":
		target = &CoreHelloAckFrame{}
	case "event":
		target = &EventFrame{}
	case "approval_request":
		target = &ApprovalRequestFrame{}
	case "clarification_request":
		target = &ClarificationRequestFrame{}
	case "status":
		target = &StatusFrame{}
	case "error":
		target = &ErrorFrame{}
	case "":
		return nil, ErrMissingType
	default:
		return nil, fmt.Errorf("%w: %q", ErrUnknownType, d.Type)
	}

	type validator interface {
		Validate() error
	}

	dec := json.NewDecoder(bytes.NewReader(trimmed))
	dec.DisallowUnknownFields()
	dec.UseNumber()
	if err := dec.Decode(target); err != nil {
		return nil, fmt.Errorf("frame validation failure: %w", err)
	}
	if v, ok := target.(validator); ok {
		if err := v.Validate(); err != nil {
			return nil, fmt.Errorf("field validation failure: %w", err)
		}
	}
	return target, nil
}

// ParseClientFrame parses and strictly validates a single client-to-core JSON frame.
// Used in tests, bridges, and cross-language contract verification.
func ParseClientFrame(data []byte) (ClientFrame, error) {
	if len(data) > MaxFrameSize {
		return nil, ErrFrameTooLarge
	}
	trimmed := bytes.TrimSpace(data)
	if len(trimmed) == 0 {
		return nil, ErrEmptyFrame
	}
	if !utf8.Valid(trimmed) {
		return nil, ErrInvalidUTF8
	}

	var d rawDiscriminant
	if err := json.Unmarshal(trimmed, &d); err != nil {
		return nil, fmt.Errorf("malformed json: %w", err)
	}

	if d.SchemaVersion != ProtocolVersion {
		return nil, fmt.Errorf("%w: got %q, expected %q", ErrUnsupportedVersion, d.SchemaVersion, ProtocolVersion)
	}

	var target ClientFrame
	switch d.Type {
	case "hello":
		target = &ClientHelloFrame{}
	case "submit_request":
		target = &SubmitRequestFrame{}
	case "approval_response":
		target = &ApprovalResponseFrame{}
	case "clarification_response":
		target = &ClarificationResponseFrame{}
	case "cancel":
		target = &CancelFrame{}
	case "command":
		target = &CommandFrame{}
	case "switch_model":
		target = &SwitchModelFrame{}
	case "switch_connection":
		target = &SwitchConnectionFrame{}
	case "":
		return nil, ErrMissingType
	default:
		return nil, fmt.Errorf("%w: %q", ErrUnknownType, d.Type)
	}

	type validator interface {
		Validate() error
	}

	dec := json.NewDecoder(bytes.NewReader(trimmed))
	dec.DisallowUnknownFields()
	if err := dec.Decode(target); err != nil {
		return nil, fmt.Errorf("frame validation failure: %w", err)
	}
	if v, ok := target.(validator); ok {
		if err := v.Validate(); err != nil {
			return nil, fmt.Errorf("field validation failure: %w", err)
		}
	}
	return target, nil
}

// SerializeFrame serializes any ClientFrame or CoreFrame to a single newline-delimited JSON line.
func SerializeFrame(f Frame) ([]byte, error) {
	b, err := json.Marshal(f)
	if err != nil {
		return nil, fmt.Errorf("serialization error: %w", err)
	}
	return append(b, '\n'), nil
}
