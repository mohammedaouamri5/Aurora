// Package ragclient is the gRPC gateway from the Conversation Service to the
// Memory and File services (goal §12/§13/§19). It exposes exactly the calls
// the context builder needs and hides the transport from the service layer.
package ragclient

import (
	"context"

	filev1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/file/v1"
	memoryv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/memory/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
)

// Client satisfies the service.Memory and service.Files interfaces.
type Client struct {
	memoryConn *grpc.ClientConn
	fileConn   *grpc.ClientConn
	memory     memoryv1.MemoryServiceClient
	files      filev1.FileServiceClient
}

// New dials the memory + file services.
func New(memoryAddr, fileAddr string) (*Client, error) {
	memoryConn, err := grpc.NewClient(memoryAddr, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		return nil, err
	}
	fileConn, err := grpc.NewClient(fileAddr, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		_ = memoryConn.Close()
		return nil, err
	}
	return &Client{
		memoryConn: memoryConn,
		fileConn:   fileConn,
		memory:     memoryv1.NewMemoryServiceClient(memoryConn),
		files:      filev1.NewFileServiceClient(fileConn),
	}, nil
}

// Search queries long-term memory (owner-scoped by the memory service).
func (c *Client) Search(ctx context.Context, req *memoryv1.SearchRequest) (*memoryv1.SearchResponse, error) {
	return c.memory.Search(ctx, req)
}

// Extract asks the memory service to persist anything worth remembering.
func (c *Client) Extract(ctx context.Context, req *memoryv1.ExtractRequest) (*memoryv1.ExtractResponse, error) {
	return c.memory.Extract(ctx, req)
}

// Retrieve fetches relevant file chunks (owner-scoped by the file service).
func (c *Client) Retrieve(ctx context.Context, req *filev1.RetrieveRequest) (*filev1.RetrieveResponse, error) {
	return c.files.Retrieve(ctx, req)
}

// Close releases both connections.
func (c *Client) Close() error {
	if err := c.memoryConn.Close(); err != nil {
		_ = c.fileConn.Close()
		return err
	}
	return c.fileConn.Close()
}
