package llm

import (
	"context"
	"errors"
	"fmt"
	"strings"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// ProviderError describes a failure returned by an upstream model provider,
// carrying enough detail for the gRPC layer to pick a meaningful status code
// instead of collapsing everything into Unavailable.
type ProviderError struct {
	// Code is the provider's HTTP-like status code, 0 when not reported.
	Code int
	// Message is the provider's error text.
	Message string
	// Provider names the backend that failed.
	Provider string
	// Unreachable marks a transport failure: the server could not be reached.
	Unreachable bool
	// Cause is the original error, retained so callers can inspect it (for
	// example to match a context cancellation).
	Cause error
}

// Unwrap exposes the underlying error so errors.Is can match a context
// cancellation that arrived wrapped in an HTTP client error.
func (e *ProviderError) Unwrap() error { return e.Cause }

func (e *ProviderError) Error() string {
	var b strings.Builder
	b.WriteString(e.Provider)
	b.WriteString(" provider error")
	if e.Code > 0 {
		fmt.Fprintf(&b, " (status %d)", e.Code)
	}
	if e.Message != "" {
		b.WriteString(": ")
		b.WriteString(e.Message)
	}
	return b.String()
}

// GRPCCode maps a provider failure onto a gRPC status code.
//
// The distinction that matters most to a caller: a missing model or a
// malformed request is the caller's problem and should not be retried, while
// a down or overloaded server is transient and should be.
func (e *ProviderError) GRPCCode() codes.Code {
	if e.Unreachable {
		return codes.Unavailable
	}
	switch e.Code {
	case 400:
		return codes.InvalidArgument
	case 401, 403:
		return codes.PermissionDenied
	case 404:
		// Ollama answers 404 for "model not found" and "endpoint not found";
		// both mean the caller asked for something absent.
		return codes.NotFound
	case 408:
		return codes.DeadlineExceeded
	case 413:
		return codes.ResourceExhausted
	case 429:
		return codes.ResourceExhausted
	case 500, 502, 503, 504:
		return codes.Unavailable
	}
	if e.Code >= 500 {
		return codes.Unavailable
	}
	return codes.Unknown
}

// GRPCStatus converts any adapter error into a status error, mapping known
// error types onto specific codes and wrapping the rest as Internal.
func GRPCStatus(err error, fallbackMsg string) error {
	if err == nil {
		return nil
	}

	// A context cancellation or deadline is the caller's concern, and gRPC
	// has dedicated codes for both. This is checked first and unwraps through
	// the provider error, because a cancelled request surfaces from the HTTP
	// client as a wrapped context error rather than a status code.
	switch {
	case errors.Is(err, context.DeadlineExceeded):
		return status.Error(codes.DeadlineExceeded, err.Error())
	case errors.Is(err, context.Canceled):
		return status.Error(codes.Canceled, err.Error())
	}

	var provErr *ProviderError
	if errors.As(err, &provErr) {
		return status.Error(provErr.GRPCCode(), provErr.Error())
	}

	// A rejected image is a client problem, not a server one.
	var visErr *VisionError
	if errors.As(err, &visErr) {
		return status.Error(codes.InvalidArgument, visErr.Error())
	}

	return status.Error(codes.Internal, fmt.Sprintf("%s: %v", fallbackMsg, err))
}
