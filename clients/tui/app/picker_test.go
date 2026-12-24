package app

import (
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestCompactPickerKeepsSelectionAndExitVisible(t *testing.T) {
	picker := NewModelPickerState([]string{"first", "second", "third", strings.Repeat("名", 30)})
	for i := 0; i < 3; i++ {
		_, _, _ = picker.Update(tea.KeyPressMsg{Code: tea.KeyDown})
	}
	view := picker.render(30, 8)
	if lipgloss.Width(view) != 30 || lipgloss.Height(view) != 8 {
		t.Fatalf("picker overflowed its bounds: %q", view)
	}
	if !strings.Contains(view, "> [4/4]") || !strings.Contains(view, "Esc  Cancel") {
		t.Fatalf("selection or escape hint is hidden: %q", view)
	}
}

func TestPasteRoutesToFocusedModal(t *testing.T) {
	m := New(session.NewMockSession())
	m.Input.SetValue("unfinished query")
	m.ActiveModelPicker = NewModelPickerState([]string{"first", "second"})
	updated, _ := m.Update(tea.PasteMsg{Content: "second"})
	m = updated.(Model)
	if m.Input.Value() != "unfinished query" || m.ActiveModelPicker.FilterInput.Value() != "second" {
		t.Fatal("paste was not scoped to the active picker")
	}
	m.ActiveModelPicker = nil
	m.PendingApproval = NewApprovalState(&protocol.ApprovalRequestFrame{RequiresTypedConfirmation: true})
	m.State = StateAwaitingApproval
	updated, _ = m.Update(tea.PasteMsg{Content: "confirm_sample"})
	m = updated.(Model)
	if m.PendingApproval.TypedInput.Value() != "confirm_sample" || m.PendingApproval.Choice != "deny" {
		t.Fatal("pasting a confirmation did not preserve the selected decision")
	}
}

func TestModelPickerFixed7RowsAndScrollPosition(t *testing.T) {
	// 8 models available
	models := []string{
		"model_1", "model_2", "model_3", "model_4",
		"model_5", "model_6", "model_7", "model_8",
	}

	picker := NewModelPickerState(models)
	if picker.VisibleRows != 7 {
		t.Fatalf("expected 7 visible rows per Packet 10.13(d), got %d", picker.VisibleRows)
	}

	// Initial render
	rendered1 := picker.Render(80)
	if !strings.Contains(rendered1, "Scroll: [1-7 of 8]") {
		t.Fatalf("expected scroll position [1-7 of 8], got:\n%s", rendered1)
	}
	if !strings.Contains(rendered1, "> [1/8] model_1") {
		t.Fatalf("expected model_1 selected:\n%s", rendered1)
	}
	if strings.Contains(rendered1, "model_8") {
		t.Fatalf("model_8 should not be visible in first 7 rows:\n%s", rendered1)
	}

	// Scroll down 7 times to reach row 8
	for i := 0; i < 7; i++ {
		_, _, _ = picker.Update(tea.KeyPressMsg{Code: tea.KeyDown})
	}

	rendered2 := picker.Render(80)
	if !strings.Contains(rendered2, "Scroll: [2-8 of 8]") {
		t.Fatalf("expected scroll position [2-8 of 8], got:\n%s", rendered2)
	}
	if !strings.Contains(rendered2, "> [8/8] model_8") {
		t.Fatalf("expected model_8 selected after scrolling down:\n%s", rendered2)
	}
}

func TestModelPickerSearchFiltering(t *testing.T) {
	models := []string{
		"nvidia/nemotron-3-ultra-550b-a55b",
		"stepfun-ai/step-5-preview",
		"poolside/laguna-xs-2.1",
		"dots-studio/dots-3-note-preview:free",
	}

	picker := NewModelPickerState(models)

	// Filter for "free"
	picker.FilterInput.SetValue("free")
	picker.refilter()

	if len(picker.FilteredIndices) != 1 {
		t.Fatalf("expected 1 filtered model for 'free', got %d", len(picker.FilteredIndices))
	}

	rendered := picker.Render(80)
	if !strings.Contains(rendered, "dots-studio/dots-3-note-preview:free") {
		t.Fatalf("expected dots-studio model to be visible:\n%s", rendered)
	}
	if strings.Contains(rendered, "nvidia/nemotron") {
		t.Fatalf("nvidia model should be filtered out:\n%s", rendered)
	}

	// Hit enter to select filtered model
	selected, closed, _ := picker.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if !closed {
		t.Fatal("expected picker to close after enter")
	}
	if selected != "dots-studio/dots-3-note-preview:free" {
		t.Fatalf("expected selected model dots-studio, got %s", selected)
	}
}

func TestStatePreservingModelSwitch(t *testing.T) {
	mockSess := session.NewMockSession()
	m := New(mockSess)
	m.State = StateConnected
	m.DatabaseName = "production_analytics.db"
	m.EngineName = "sqlite"
	m.Mode = "build"
	m.AccessLevel = "unrestricted (operator)"
	m.ActiveModel = "nvidia/nemotron-3-ultra-550b-a55b"
	m.ActivePlan = []PlanStep{
		{Index: 1, Description: "Existing plan step", Status: "DONE"},
	}
	m.Cards = append(m.Cards, Card{
		ID:      "card_hist",
		Type:    CardEvent,
		Header:  "[HISTORY]",
		Summary: "Existing history item",
	})

	// Open model picker
	m.ActiveModelPicker = NewModelPickerState(nil)

	// Select model #2 ("stepfun-ai/step-5-preview")
	m.ActiveModelPicker.SelectedIndex = 1

	// Send enter to model
	updatedM, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if cmd == nil {
		t.Fatal("expected cmd on model selection")
	}

	_ = cmd()
	sent := mockSess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	switchFrame := sent[0].(*protocol.SwitchModelFrame)
	if switchFrame.Model != "stepfun-ai/step-5-preview" {
		t.Fatalf("expected switched model stepfun-ai/step-5-preview, got %s", switchFrame.Model)
	}

	model := updatedM.(Model)
	if model.ActiveModelPicker != nil {
		t.Fatal("expected model picker to close after selection")
	}

	if model.ActiveModel != "nvidia/nemotron-3-ultra-550b-a55b" {
		t.Fatalf("unacknowledged model change appeared active: %s", model.ActiveModel)
	}
	model.handleCoreFrame(&protocol.StatusFrame{
		DatabaseName: model.DatabaseName, ConnectionID: model.ConnectionID,
		Mode: model.Mode, AccessLevel: model.AccessLevel, ActiveModel: switchFrame.Model,
	})
	// The acknowledged model changes while database and workspace state persist.
	if model.ActiveModel != "stepfun-ai/step-5-preview" {
		t.Fatalf("expected ActiveModel stepfun-ai/step-5-preview, got %s", model.ActiveModel)
	}
	// Connection, Database, Engine, Mode, AccessLevel, Plan, Cards MUST be preserved:
	if model.DatabaseName != "production_analytics.db" {
		t.Fatalf("database state corrupted: %s", model.DatabaseName)
	}
	if model.EngineName != "sqlite" {
		t.Fatalf("engine state corrupted: %s", model.EngineName)
	}
	if model.Mode != "build" {
		t.Fatalf("mode state corrupted: %s", model.Mode)
	}
	if len(model.ActivePlan) != 1 || model.ActivePlan[0].Description != "Existing plan step" {
		t.Fatalf("plan state corrupted: %+v", model.ActivePlan)
	}
	if len(model.Cards) != 1 || model.Cards[0].Summary != "Existing history item" {
		t.Fatalf("history cards corrupted: %+v", model.Cards)
	}
}

func TestConnectionFormSecretRefEnforcement(t *testing.T) {
	form := NewConnectionFormState("postgres", "customer_data")

	// 1. User enters raw plaintext password
	form.SecretRefInput.SetValue("my_secret_password_123")
	_, closed, _ := form.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if closed {
		t.Fatal("form must NOT submit when raw password is entered (D-33)")
	}
	if form.ErrorMessage == "" || !strings.Contains(form.ErrorMessage, "D-33") {
		t.Fatalf("expected error message citing D-33, got: %s", form.ErrorMessage)
	}

	// 2. User enters valid env reference
	form.SecretRefInput.SetValue("env:UNSQL_PG_PASSWORD")
	cfg, closed2, _ := form.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if !closed2 {
		t.Fatal("form should submit when valid env reference is entered")
	}
	if cfg == nil {
		t.Fatal("expected non-nil ConnectionConfig")
	}
	if cfg.SecretRef == nil || *cfg.SecretRef != "env:UNSQL_PG_PASSWORD" {
		t.Fatalf("expected SecretRef env:UNSQL_PG_PASSWORD, got %v", cfg.SecretRef)
	}

	// 3. Verify zero plaintext secret fields invariant
	if err := ValidateZeroSecretFields(cfg); err != nil {
		t.Fatalf("zero secret check failed: %v", err)
	}
}

func TestExportDialogNavigationAndSubmission(t *testing.T) {
	// 1. Initial creation with default values
	dialog := NewExportDialogState("SELECT * FROM payees WHERE balance > 0", "payees.csv")
	if dialog.ActiveField != 0 {
		t.Fatalf("expected ActiveField=0 (Query), got %d", dialog.ActiveField)
	}
	rendered := dialog.Render(80)
	if !strings.Contains(rendered, "EXPORT QUERY TO CSV") {
		t.Fatalf("rendered output missing title header:\n%s", rendered)
	}
	if !strings.Contains(rendered, "payees.csv") {
		t.Fatalf("rendered output missing default filename:\n%s", rendered)
	}

	// 2. Navigation between Query and Filename fields
	_, _, _ = dialog.Update(tea.KeyPressMsg{Code: tea.KeyTab})
	if dialog.ActiveField != 1 {
		t.Fatalf("expected ActiveField=1 after Tab, got %d", dialog.ActiveField)
	}
	_, _, _ = dialog.Update(tea.KeyPressMsg{Code: tea.KeyTab})
	if dialog.ActiveField != 0 {
		t.Fatalf("expected ActiveField=0 after second Tab, got %d", dialog.ActiveField)
	}

	// 3. Empty query validation error
	dialog.QueryInput.SetValue("")
	req, closed, _ := dialog.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if closed || req != nil {
		t.Fatal("dialog should not submit with empty query")
	}
	if dialog.ErrorMessage == "" || !strings.Contains(dialog.ErrorMessage, "Query is required") {
		t.Fatalf("expected validation error for empty query, got: %s", dialog.ErrorMessage)
	}

	// 4. Successful submission
	dialog.QueryInput.SetValue("SELECT id, name FROM users;")
	dialog.FileInput.SetValue("users_export")
	req, closed, _ = dialog.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if !closed || req == nil {
		t.Fatal("expected dialog to close and return valid ExportRequest on Enter")
	}
	if req.Query != "SELECT id, name FROM users;" {
		t.Fatalf("unexpected query: %s", req.Query)
	}
	// Verify automatic .csv extension appending
	if req.Filename != "users_export.csv" {
		t.Fatalf("expected automatic .csv extension, got: %s", req.Filename)
	}

	// 5. Esc closes without submission
	dialog2 := NewExportDialogState("", "")
	req2, closed2, _ := dialog2.Update(tea.KeyPressMsg{Code: tea.KeyEsc})
	if !closed2 || req2 != nil {
		t.Fatal("expected dialog to close without request on Esc")
	}
}
