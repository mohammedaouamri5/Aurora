// Command healthprobe is a tiny grpc_health_probe replacement used by the
// docker-compose healthchecks. It calls the standard gRPC health service and
// exits 0 only when the target reports SERVING.
//
//	healthprobe -addr 127.0.0.1:50052 -service aurora.conversation.v1.ConversationService
package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
)

func main() {
	addr := flag.String("addr", "", "target host:port")
	service := flag.String("service", "", "gRPC service name (empty = overall health)")
	timeout := flag.Duration("timeout", 3*time.Second, "dial + check timeout")
	flag.Parse()

	if *addr == "" {
		fmt.Fprintln(os.Stderr, "healthprobe: -addr is required")
		os.Exit(2)
	}

	ctx, cancel := context.WithTimeout(context.Background(), *timeout)
	defer cancel()

	conn, err := grpc.NewClient(*addr, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		fmt.Fprintf(os.Stderr, "healthprobe: dial %s: %v\n", *addr, err)
		os.Exit(1)
	}
	defer conn.Close()

	resp, err := healthpb.NewHealthClient(conn).Check(ctx, &healthpb.HealthCheckRequest{Service: *service})
	if err != nil {
		fmt.Fprintf(os.Stderr, "healthprobe: check %s: %v\n", *addr, err)
		os.Exit(1)
	}
	if resp.GetStatus() != healthpb.HealthCheckResponse_SERVING {
		fmt.Fprintf(os.Stderr, "healthprobe: %s is %s\n", *addr, resp.GetStatus())
		os.Exit(1)
	}
}
