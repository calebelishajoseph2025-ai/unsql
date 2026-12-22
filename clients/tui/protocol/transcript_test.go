package protocol_test

import (
	"bufio"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"unsql/tui/protocol"
)

func TestGoldenTranscriptsReplay(t *testing.T) {
	transcriptDir := filepath.Join("..", "..", "..", "tests", "fixtures", "golden_transcripts")
	files := []string{
		"session_lifecycle.ndjson",
		"approval_destructive.ndjson",
	}

	for _, filename := range files {
		t.Run(filename, func(t *testing.T) {
			path := filepath.Join(transcriptDir, filename)
			f, err := os.Open(path)
			if err != nil {
				t.Fatalf("failed to open transcript %s: %v", path, err)
			}
			defer f.Close()

			scanner := bufio.NewScanner(f)
			lineNum := 0
			for scanner.Scan() {
				lineNum++
				lineBytes := scanner.Bytes()
				if len(lineBytes) == 0 {
					continue
				}

				// Inspect type to know if it's ClientFrame or CoreFrame
				var disc struct {
					Type string `json:"type"`
				}
				if err := json.Unmarshal(lineBytes, &disc); err != nil {
					t.Fatalf("line %d malformed JSON: %v", lineNum, err)
				}

				switch disc.Type {
				case "hello", "submit_request", "approval_response", "clarification_response", "cancel", "command", "switch_model", "switch_connection":
					frame, err := protocol.ParseClientFrame(lineBytes)
					if err != nil {
						t.Fatalf("line %d: client frame parse error: %v", lineNum, err)
					}
					if frame.GetType() != disc.Type {
						t.Fatalf("line %d: expected type %q, got %q", lineNum, disc.Type, frame.GetType())
					}
				case "hello_ack", "event", "approval_request", "clarification_request", "status", "error":
					frame, err := protocol.ParseCoreFrame(lineBytes)
					if err != nil {
						t.Fatalf("line %d: core frame parse error: %v", lineNum, err)
					}
					if frame.GetType() != disc.Type {
						t.Fatalf("line %d: expected type %q, got %q", lineNum, disc.Type, frame.GetType())
					}
				default:
					t.Fatalf("line %d: unknown frame type %q in golden transcript", lineNum, disc.Type)
				}
			}

			if err := scanner.Err(); err != nil {
				t.Fatalf("scanner error: %v", err)
			}
		})
	}
}
