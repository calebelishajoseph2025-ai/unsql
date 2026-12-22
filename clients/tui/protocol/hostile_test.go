package protocol_test

import (
	"os"
	"path/filepath"
	"testing"

	"unsql/tui/protocol"
)

func TestHostileFramesFailClosed(t *testing.T) {
	hostileDir := filepath.Join("..", "..", "..", "tests", "fixtures", "hostile_frames")
	entries, err := os.ReadDir(hostileDir)
	if err != nil {
		t.Fatalf("failed to read hostile_frames dir: %v", err)
	}

	for _, entry := range entries {
		t.Run(entry.Name(), func(t *testing.T) {
			path := filepath.Join(hostileDir, entry.Name())
			data, err := os.ReadFile(path)
			if err != nil {
				t.Fatalf("failed to read %s: %v", path, err)
			}

			// Must fail closed on both ParseCoreFrame and ParseClientFrame
			coreFrame, coreErr := protocol.ParseCoreFrame(data)
			if coreErr == nil {
				t.Fatalf("%s unexpectedly parsed as valid core frame: %#v", entry.Name(), coreFrame)
			}

			clientFrame, clientErr := protocol.ParseClientFrame(data)
			if clientErr == nil {
				t.Fatalf("%s unexpectedly parsed as valid client frame: %#v", entry.Name(), clientFrame)
			}
		})
	}
}
