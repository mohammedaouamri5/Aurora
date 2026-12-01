package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"time"

	"google.golang.org/grpc/metadata"

	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
)

// watchConversations opens the global ConversationService.Watch firehose in
// the background and routes every event to its owner's sockets, replicating
// the monolith's constant.Broadcast fan-out.
func (gw *Gateway) watchConversations() {
	ctx := metadata.NewOutgoingContext(context.Background(),
		metadata.Pairs("authorization", "Bearer "+gw.cfg.InternalToken))
	for {
		stream, err := gw.cli.Conversation.Watch(ctx, &conversationv1.WatchRequest{})
		if err != nil {
			log.Printf("ws upstream conversations unavailable: %v", err)
			time.Sleep(2 * time.Second)
			continue
		}
		for {
			resp, err := stream.Recv()
			if err != nil {
				if !errors.Is(err, io.EOF) {
					log.Printf("conversation watch stream: %v", err)
				}
				break
			}

			switch event := resp.GetEvent().(type) {
			case *conversationv1.WatchResponse_MessageEvent:
				payload, err := json.Marshal(MessageStream{
					ConversationID: event.MessageEvent.GetConversationId(),
					Message:        MessageFromProto(event.MessageEvent.GetMessage()),
				})
				if err != nil {
					continue
				}
				gw.hub.broadcast("messages", resp.GetUserId(), payload)

			case *conversationv1.WatchResponse_TitleEvent:
				payload, err := json.Marshal(TitleStream{
					ConversationID: event.TitleEvent.GetConversationId(),
					Title:          event.TitleEvent.GetTitle(),
				})
				if err != nil {
					continue
				}
				gw.hub.broadcast("titles", resp.GetUserId(), payload)
			}
		}
		log.Printf("ws upstream conversations reconnecting")
		time.Sleep(2 * time.Second)
	}
}
