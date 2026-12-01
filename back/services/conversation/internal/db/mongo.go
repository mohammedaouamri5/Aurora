package db

import (
	"context"
	"errors"
	"time"

	"go.mongodb.org/mongo-driver/bson"
	"go.mongodb.org/mongo-driver/mongo"
	"go.mongodb.org/mongo-driver/mongo/options"
)

// Message is the Mongo document shape for a chat message. The field keys
// match the monolith's models.Message so existing data round-trips unchanged.
type Message struct {
	CreatedAt *time.Time `bson:"createdAt" json:"createdAt"`
	Role      string     `bson:"role" json:"role"`
	Content   string     `bson:"content" json:"content"`
	AudioPath string     `bson:"audioPath" json:"audioPath"`
	Thinking  string     `bson:"thinking,omitempty" json:"thinking,omitempty"`
}

type chatDoc struct {
	ConversationID string    `bson:"conversationID"`
	Messages       []Message `bson:"messages"`
}

// Messages is the Mongo conversations surface used by the service; tests can
// substitute a fake.
type Messages interface {
	Push(ctx context.Context, conversationID string, message Message) error
	Load(ctx context.Context, conversationID string) ([]Message, error)
	Create(ctx context.Context, conversationID string, messages []Message) error
}

// Mongo implements Messages against the "conversations" collection.
type Mongo struct {
	col *mongo.Collection
}

// NewMongo builds a Mongo store on the given database.
func NewMongo(database *mongo.Database) *Mongo {
	return &Mongo{col: database.Collection("conversations")}
}

// Push appends a message to the conversation (port of utile.PushMessageToMongodb).
func (m *Mongo) Push(ctx context.Context, conversationID string, message Message) error {
	ctx, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
	defer cancel()

	filter := bson.M{"conversationID": conversationID}
	update := bson.M{"$push": bson.M{"messages": message}}
	opts := options.Update().SetUpsert(true)

	_, err := m.col.UpdateOne(ctx, filter, update, opts)
	return err
}

// Load returns the message list for a conversation (port of
// utile.LoadChatFromMongo).
func (m *Mongo) Load(ctx context.Context, conversationID string) ([]Message, error) {
	ctx, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
	defer cancel()

	filter := bson.M{"conversationID": conversationID}
	var chat chatDoc
	if err := m.col.FindOne(ctx, filter).Decode(&chat); err != nil {
		if errors.Is(err, mongo.ErrNoDocuments) {
			return nil, ErrNotFound
		}
		return nil, err
	}
	return chat.Messages, nil
}

// Create seeds the conversation document (port of NewChat's SaveToMongoDB:
// {conversationID, messages:[system]}). It upserts with $setOnInsert so a
// doc that already exists (e.g. a message was pushed first) is never
// overwritten and no duplicate conversationID document is created.
func (m *Mongo) Create(ctx context.Context, conversationID string, messages []Message) error {
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()

	filter := bson.M{"conversationID": conversationID}
	update := bson.M{"$setOnInsert": bson.M{"messages": messages}}
	opts := options.Update().SetUpsert(true)

	_, err := m.col.UpdateOne(ctx, filter, update, opts)
	return err
}
