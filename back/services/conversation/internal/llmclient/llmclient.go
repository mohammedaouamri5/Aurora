// Package llmclient is the gRPC gateway to the LLM service (Phase 3).
package llmclient

import (
	"context"
	"io"

	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
)

// Client talks to aurora-llm over gRPC.
type Client struct {
	conn *grpc.ClientConn
	stub llmv1.LLMServiceClient
}

// New dials the LLM service at addr (e.g. "localhost:50053").
func New(addr string) (*Client, error) {
	conn, err := grpc.NewClient(addr, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		return nil, err
	}
	return &Client{conn: conn, stub: llmv1.NewLLMServiceClient(conn)}, nil
}

// Close releases the underlying connection.
func (c *Client) Close() error {
	return c.conn.Close()
}

// Chat runs LLMService.Chat, returning content + thinking.
func (c *Client) Chat(ctx context.Context, messages []*commonv1.Message, cfg *llmv1.ModelConfig) (string, string, error) {
	resp, err := c.stub.Chat(ctx, &llmv1.ChatRequest{Messages: messages, ModelConfig: cfg})
	if err != nil {
		return "", "", err
	}
	return resp.GetContent(), resp.GetThinking(), nil
}

// Usage reports the token accounting of a completed Chat, so a caller can
// surface cost or context consumption.
func (c *Client) Usage(ctx context.Context, messages []*commonv1.Message, cfg *llmv1.ModelConfig) (*llmv1.Usage, error) {
	resp, err := c.stub.Chat(ctx, &llmv1.ChatRequest{Messages: messages, ModelConfig: cfg})
	if err != nil {
		return nil, err
	}
	return resp.GetUsage(), nil
}

// ChatStream runs LLMService.ChatStream, invoking onEvent for each chunk.
// Returning an error from onEvent aborts the stream, which is how a
// disconnected caller stops the model from generating further tokens.
func (c *Client) ChatStream(ctx context.Context, messages []*commonv1.Message, cfg *llmv1.ModelConfig, onEvent func(*llmv1.ChatStreamResponse) error) error {
	stream, err := c.stub.ChatStream(ctx, &llmv1.ChatStreamRequest{Messages: messages, ModelConfig: cfg})
	if err != nil {
		return err
	}
	for {
		ev, err := stream.Recv()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
		if err := onEvent(ev); err != nil {
			// Cancelling frees the server-side generation immediately.
			_ = stream.CloseSend()
			return err
		}
	}
}

// GenerateTitle runs LLMService.GenerateTitle (already cleanTitle'd there).
func (c *Client) GenerateTitle(ctx context.Context, messages []*commonv1.Message, cfg *llmv1.ModelConfig) (string, error) {
	resp, err := c.stub.GenerateTitle(ctx, &llmv1.GenerateTitleRequest{Messages: messages, ModelConfig: cfg})
	if err != nil {
		return "", err
	}
	return resp.GetTitle(), nil
}
