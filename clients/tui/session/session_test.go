package session

import (
	"context"
	"errors"
	"os"
	"testing"

	"unsql/tui/protocol"
)

func TestFindCoreCommandEnvOverride(t *testing.T) {
	t.Setenv("UNSQL_CORE", "my-custom-unsql --foo bar")
	exe, args, err := FindCoreCommand()
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if exe != "my-custom-unsql" {
		t.Fatalf("expected exe my-custom-unsql, got %q", exe)
	}
	if len(args) != 2 || args[0] != "--foo" || args[1] != "bar" {
		t.Fatalf("expected args [--foo bar], got %v", args)
	}
}

func TestMockSessionLifecycle(t *testing.T) {
	sess := NewMockSession()
	if err := sess.Start(context.Background()); err != nil {
		t.Fatalf("mock start error: %v", err)
	}

	// Send a client frame
	hello := &protocol.ClientHelloFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_01HZX000000000000000000001",
		Type:          "hello",
		ClientName:    "unsql-tui",
		ClientVersion: "0.1.0",
	}
	if err := sess.Send(hello); err != nil {
		t.Fatalf("send failed: %v", err)
	}

	sent := sess.SentFrames()
	if len(sent) != 1 {
		t.Fatalf("expected 1 sent frame, got %d", len(sent))
	}
	if sent[0].GetType() != "hello" {
		t.Fatalf("expected frame type hello, got %s", sent[0].GetType())
	}

	// Emit a core frame
	ack := &protocol.CoreHelloAckFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       "frm_01HZX000000000000000000002",
		Type:          "core_hello_ack",
		ServerVersion: "0.1.0",
		SessionID:     "ses_01HZX000000000000000000001",
		ConnectionID:  "con_01HZX000000000000000000001",
		DatabaseName:  "test.db",
		Mode:          "plan",
		AccessLevel:   "read_only",
	}
	go func() {
		sess.EmitCoreFrame(ack)
	}()

	recvd := <-sess.Incoming()
	if recvd == nil || recvd.GetType() != "core_hello_ack" {
		t.Fatalf("expected core_hello_ack, got %+v", recvd)
	}

	// Disconnect simulation
	testErr := errors.New("simulated crash")
	sess.SimulateDisconnect(testErr)

	select {
	case <-sess.Done():
	default:
		t.Fatal("expected done channel to be closed")
	}

	if sess.Err() != testErr {
		t.Fatalf("expected err %v, got %v", testErr, sess.Err())
	}
}

func TestSafeBuffer(t *testing.T) {
	buf := &safeBuffer{}
	buf.Write([]byte("hello "))
	buf.Write([]byte("world\n"))
	if buf.String() != "hello world\n" {
		t.Fatalf("expected 'hello world\\n', got %q", buf.String())
	}
}

func TestFindCoreCommandResolution(t *testing.T) {
	// Without UNSQL_CORE, it should still find unsql or uv or python
	_ = os.Unsetenv("UNSQL_CORE")
	exe, args, err := FindCoreCommand()
	if err != nil {
		t.Fatalf("expected to resolve core command, got err: %v", err)
	}
	if exe == "" {
		t.Fatal("expected non-empty exe")
	}
	if len(args) == 0 {
		t.Fatal("expected non-empty args")
	}
}
