package app

import (
	"context"
	"testing"
	"time"

	"unsql/tui/protocol"
	"unsql/tui/session"
)

func TestRealProcessSessionBridge(t *testing.T) {
	if testing.Short() {
		t.Skip("skipping real process test in short mode")
	}

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	sess := session.NewProcessSession()
	if err := sess.Start(ctx); err != nil {
		t.Fatalf("failed to start real process session: %v", err)
	}
	defer func() {
		_ = sess.Close()
	}()

	// 1. Send client hello
	hello := &protocol.ClientHelloFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       generateID("frm"),
		Type:          "hello",
		ClientName:    "unsql-tui",
		ClientVersion: "0.1.0",
	}
	if err := sess.Send(hello); err != nil {
		t.Fatalf("failed to send client hello: %v", err)
	}

	// 2. Expect CoreHelloAckFrame and StatusFrame
	select {
	case frame := <-sess.Incoming():
		if frame == nil || (frame.GetType() != "hello_ack" && frame.GetType() != "core_hello_ack") {
			t.Fatalf("expected hello_ack, got %+v (stderr: %s)", frame, sess.StderrOutput())
		}
	case <-time.After(5 * time.Second):
		t.Fatalf("timed out waiting for hello_ack (stderr: %s)", sess.StderrOutput())
	}

	select {
	case frame := <-sess.Incoming():
		if frame == nil || frame.GetType() != "status" {
			t.Fatalf("expected status frame, got %+v", frame)
		}
	case <-time.After(5 * time.Second):
		t.Fatalf("timed out waiting for status frame")
	}

	// 3. Send a submit_request query
	submit := &protocol.SubmitRequestFrame{
		SchemaVersion: protocol.ProtocolVersion,
		FrameID:       generateID("frm"),
		Type:          "submit_request",
		RequestID:     generateID("req"),
		Prompt:        "SELECT 1 AS live_test;",
	}
	if err := sess.Send(submit); err != nil {
		t.Fatalf("failed to send submit_request: %v", err)
	}

	// 4. Collect status frames until active turn finishes
	executingSeen := false
	completed := false
	deadline := time.After(5 * time.Second)
	for !completed {
		select {
		case frame, ok := <-sess.Incoming():
			if !ok {
				t.Fatalf("core disconnected unexpectedly: %v (stderr: %s)", sess.Err(), sess.StderrOutput())
			}
			t.Logf("received frame: type=%s, data=%+v", frame.GetType(), frame)
			if frame.GetType() == "status" {
				st := frame.(*protocol.StatusFrame)
				if st.ActiveTurnID != nil && *st.ActiveTurnID != "" {
					executingSeen = true
				} else if executingSeen && st.ActiveTurnID == nil {
					completed = true
				}
			}
		case <-deadline:
			t.Fatalf("timed out waiting for turn completion status (stderr: %s)", sess.StderrOutput())
		}
	}

	if !completed {
		t.Fatal("expected turn to complete")
	}
}
