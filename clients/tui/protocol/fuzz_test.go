package protocol_test

import (
	"testing"

	"unsql/tui/protocol"
)

// FuzzParseCoreFrame fuzzes the core frame decoder with mutated bytes to ensure it never panics.
func FuzzParseCoreFrame(f *testing.F) {
	// Seed valid inputs
	f.Add([]byte(`{"schema_version":"1.0","frame_id":"f1","type":"error","code":"test","message":"fail","recoverable":false}`))
	f.Add([]byte(`{"schema_version":"1.0","frame_id":"f2","type":"status","mode":"plan","access_level":"read-only (database)","connection_id":"c1","database_name":"d1","active_model":"m1","active_turn_id":null,"step_summary":null}`))
	f.Add([]byte(`{"schema_version":"1.0","frame_id":"f3","type":"hello_ack","server_version":"0.1.0","session_id":"s1","connection_id":"c1","database_name":"d1","mode":"plan","access_level":"ro"}`))

	// Seed invalid inputs
	f.Add([]byte(`{}`))
	f.Add([]byte(`{"schema_version":"2.0"}`))
	f.Add([]byte(`[1, 2, 3]`))
	f.Add([]byte("\x00\xff\xfe"))
	f.Add([]byte(""))

	f.Fuzz(func(t *testing.T, data []byte) {
		// Decoder must either return a valid CoreFrame or an error; it must never panic.
		frame, err := protocol.ParseCoreFrame(data)
		if err == nil && frame == nil {
			t.Fatal("ParseCoreFrame returned nil frame with nil error")
		}
	})
}

// FuzzParseClientFrame fuzzes the client frame decoder with mutated bytes to ensure it never panics.
func FuzzParseClientFrame(f *testing.F) {
	// Seed valid inputs
	f.Add([]byte(`{"schema_version":"1.0","frame_id":"f1","type":"hello","client_name":"tui","client_version":"0.1.0"}`))
	f.Add([]byte(`{"schema_version":"1.0","frame_id":"f2","type":"cancel","request_id":"r1"}`))
	f.Add([]byte(`{"schema_version":"1.0","frame_id":"f3","type":"command","command_line":"/mode plan"}`))

	// Seed invalid inputs
	f.Add([]byte(`{}`))
	f.Add([]byte(`{"schema_version":"2.0"}`))
	f.Add([]byte(`not json`))
	f.Add([]byte("\xff\xfe\x00"))

	f.Fuzz(func(t *testing.T, data []byte) {
		frame, err := protocol.ParseClientFrame(data)
		if err == nil && frame == nil {
			t.Fatal("ParseClientFrame returned nil frame with nil error")
		}
	})
}
