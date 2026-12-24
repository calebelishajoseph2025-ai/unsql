package session

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"unsql/tui/protocol"
)

// Session represents a bi-directional session bridge to the Python core over stdio.
type Session interface {
	Start(ctx context.Context) error
	Incoming() <-chan protocol.CoreFrame
	Send(frame protocol.ClientFrame) error
	Close() error
	Done() <-chan struct{}
	Err() error
	StderrOutput() string
}

// FindCoreCommand locates the command and arguments to start the unsql ui-server.
func FindCoreCommand() (string, []string, error) {
	var exe string
	var args []string

	// 1. Explicit UNSQL_CORE environment override
	if envCore := strings.TrimSpace(os.Getenv("UNSQL_CORE")); envCore != "" {
		if info, err := os.Stat(envCore); err == nil && !info.IsDir() {
			exe = envCore
			args = []string{"ui-server"}
		} else {
			parts := strings.Fields(envCore)
			if len(parts) > 0 {
				exe = parts[0]
				args = parts[1:]
			}
		}
	} else if python := os.Getenv("UNSQL_CORE_PYTHON"); python != "" {
		exe = python
		args = []string{"-m", "unsql.cli", "ui-server"}
	} else if p, err := exec.LookPath("unsql"); err == nil {
		exe = p
		args = []string{"ui-server"}
	} else if info, err := os.Stat(filepath.Join(".venv", "Scripts", "unsql.exe")); err == nil && !info.IsDir() {
		exe = filepath.Join(".venv", "Scripts", "unsql.exe")
		args = []string{"ui-server"}
	} else if info, err := os.Stat(filepath.Join(".venv", "bin", "unsql")); err == nil && !info.IsDir() {
		exe = filepath.Join(".venv", "bin", "unsql")
		args = []string{"ui-server"}
	} else if p, err := exec.LookPath("uv"); err == nil {
		exe = p
		args = []string{"run", "unsql", "ui-server"}
	} else if p, err := exec.LookPath("python"); err == nil {
		exe = p
		args = []string{"-m", "unsql.cli", "ui-server"}
	} else if p, err := exec.LookPath("python3"); err == nil {
		exe = p
		args = []string{"-m", "unsql.cli", "ui-server"}
	} else {
		return "", nil, errors.New("failed to find unsql core executable (set UNSQL_CORE or ensure unsql/uv/python is on PATH)")
	}

	return exe, args, nil
}

// ProcessSession manages a live subprocess running `unsql ui-server`.
type ProcessSession struct {
	cmd          *exec.Cmd
	stdinWriter  io.WriteCloser
	stdoutReader io.ReadCloser
	stderrBuf    *safeBuffer

	incoming chan protocol.CoreFrame
	done     chan struct{}
	errMu    sync.RWMutex
	procErr  error

	writeMu sync.Mutex
	closed  bool
}

type safeBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (s *safeBuffer) Write(p []byte) (n int, err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.buf.Write(p)
}

func (s *safeBuffer) String() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.buf.String()
}

// NewProcessSession creates a ProcessSession ready to start.
func NewProcessSession() *ProcessSession {
	return &ProcessSession{
		incoming:  make(chan protocol.CoreFrame, 64),
		done:      make(chan struct{}),
		stderrBuf: &safeBuffer{},
	}
}

// Start launches the core child process and begins the reader goroutine.
func (s *ProcessSession) Start(ctx context.Context) error {
	exe, args, err := FindCoreCommand()
	if err != nil {
		return err
	}

	s.cmd = exec.CommandContext(ctx, exe, args...)

	stdin, err := s.cmd.StdinPipe()
	if err != nil {
		return fmt.Errorf("failed to open stdin pipe: %w", err)
	}
	s.stdinWriter = stdin

	stdout, err := s.cmd.StdoutPipe()
	if err != nil {
		_ = stdin.Close()
		return fmt.Errorf("failed to open stdout pipe: %w", err)
	}
	s.stdoutReader = stdout

	// Capture child stderr safely into memory buffer so alternate screen is not corrupted
	s.cmd.Stderr = s.stderrBuf

	if err := s.cmd.Start(); err != nil {
		_ = stdin.Close()
		_ = stdout.Close()
		return fmt.Errorf("failed to start core process %q: %w", exe, err)
	}

	go s.readLoop()
	return nil
}

func (s *ProcessSession) readLoop() {
	defer func() {
		close(s.incoming)
		close(s.done)
	}()

	// Reader with max frame size support
	reader := bufio.NewReaderSize(s.stdoutReader, protocol.MaxFrameSize+1024)

	for {
		line, err := reader.ReadBytes('\n')
		if len(line) > 0 {
			frame, parseErr := protocol.ParseCoreFrame(line)
			if parseErr != nil {
				s.errMu.Lock()
				s.procErr = fmt.Errorf("protocol violation from core: %w", parseErr)
				s.errMu.Unlock()
				return
			}
			s.incoming <- frame
		}

		if err != nil {
			s.errMu.Lock()
			if !errors.Is(err, io.EOF) && s.procErr == nil {
				s.procErr = fmt.Errorf("stdio read error: %w", err)
			}
			s.errMu.Unlock()
			return
		}
	}
}

// Incoming returns the channel of core frames received from stdout.
func (s *ProcessSession) Incoming() <-chan protocol.CoreFrame {
	return s.incoming
}

// Send serializes and writes a client frame with trailing newline to stdin.
func (s *ProcessSession) Send(frame protocol.ClientFrame) error {
	s.writeMu.Lock()
	defer s.writeMu.Unlock()

	if s.closed {
		return errors.New("session is closed")
	}

	data, err := protocol.SerializeFrame(frame)
	if err != nil {
		return fmt.Errorf("failed to serialize client frame: %w", err)
	}

	_, err = s.stdinWriter.Write(data)
	if err != nil {
		return fmt.Errorf("failed to write frame to core stdin: %w", err)
	}
	return nil
}

// Close gracefully closes stdin and terminates the child process if needed.
func (s *ProcessSession) Close() error {
	s.writeMu.Lock()
	if s.closed {
		s.writeMu.Unlock()
		return nil
	}
	s.closed = true
	var closeErr error
	if s.stdinWriter != nil {
		closeErr = s.stdinWriter.Close()
	}
	s.writeMu.Unlock()

	// Wait up to 500ms for process to exit cleanly before killing
	if s.cmd != nil && s.cmd.Process != nil {
		exited := make(chan struct{})
		go func() {
			_ = s.cmd.Wait()
			close(exited)
		}()

		select {
		case <-exited:
		case <-time.After(500 * time.Millisecond):
			_ = s.cmd.Process.Kill()
		}
	}

	return closeErr
}

// Done returns a channel that is closed when the session reader terminates.
func (s *ProcessSession) Done() <-chan struct{} {
	return s.done
}

// Err returns any fatal protocol or process error encountered.
func (s *ProcessSession) Err() error {
	s.errMu.RLock()
	defer s.errMu.RUnlock()
	return s.procErr
}

// StderrOutput returns captured stderr output from the core process.
func (s *ProcessSession) StderrOutput() string {
	return s.stderrBuf.String()
}

// MockSession provides an in-memory session bridge for deterministic unit and teatest tests.
type MockSession struct {
	mu           sync.Mutex
	incoming     chan protocol.CoreFrame
	sentFrames   []protocol.ClientFrame
	done         chan struct{}
	closed       bool
	sessionErr   error
	stderrOutput string
}

// NewMockSession creates an initialized MockSession.
func NewMockSession() *MockSession {
	return &MockSession{
		incoming: make(chan protocol.CoreFrame, 64),
		done:     make(chan struct{}),
	}
}

func (m *MockSession) Start(ctx context.Context) error {
	return nil
}

func (m *MockSession) Incoming() <-chan protocol.CoreFrame {
	return m.incoming
}

func (m *MockSession) Send(frame protocol.ClientFrame) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.closed {
		return errors.New("session is closed")
	}
	m.sentFrames = append(m.sentFrames, frame)
	return nil
}

func (m *MockSession) Close() error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if !m.closed {
		m.closed = true
		close(m.incoming)
		close(m.done)
	}
	return nil
}

func (m *MockSession) Done() <-chan struct{} {
	return m.done
}

func (m *MockSession) Err() error {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.sessionErr
}

func (m *MockSession) StderrOutput() string {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.stderrOutput
}

// EmitCoreFrame pushes a core frame into the incoming channel (for test driving).
func (m *MockSession) EmitCoreFrame(frame protocol.CoreFrame) {
	m.incoming <- frame
}

// SentFrames returns a copy of all client frames sent through the mock session.
func (m *MockSession) SentFrames() []protocol.ClientFrame {
	m.mu.Lock()
	defer m.mu.Unlock()
	result := make([]protocol.ClientFrame, len(m.sentFrames))
	copy(result, m.sentFrames)
	return result
}

// SimulateDisconnect closes the incoming channel with an error, simulating process exit.
func (m *MockSession) SimulateDisconnect(err error) {
	m.mu.Lock()
	m.sessionErr = err
	if !m.closed {
		m.closed = true
		close(m.incoming)
		close(m.done)
	}
	m.mu.Unlock()
}
