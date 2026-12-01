package llm

import (
	"encoding/base64"

	"google.golang.org/grpc/status"
)

// base64Decode is a thin wrapper so tests read clearly at the call site.
func base64Decode(s string) ([]byte, error) {
	return base64.StdEncoding.DecodeString(s)
}

// grpcCodeName renders the gRPC code of an error for assertion messages.
func grpcCodeName(err error) string {
	return status.Code(err).String()
}
