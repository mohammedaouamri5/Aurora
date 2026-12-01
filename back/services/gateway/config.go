package main

import (
	"os"
	"strconv"
	"strings"
)

type Config struct {
	HTTPPort              string
	TLSCert               string
	TLSKey                string
	DBHost                string
	DBPort                string
	DBUser                string
	DBPassword            string
	DBName                string
	JWTSecret             string
	JWTExpireHours        int
	JWTRefreshExpireHours int
	InternalToken         string
	NULLUUID              string
	ConversationGRPCAddr  string
	LLMGRPCAddr           string
	STTGRPCAddr           string
	TTSGRPCAddr           string
	FileGRPCAddr          string
	MemoryGRPCAddr        string
	KokoroHTTPAddr        string
	AgentHTTPAddr         string
	S3Endpoint            string
	S3AccessKey           string
	S3SecretKey           string
	S3UseSSL              bool
	S3TTSBucket           string
}

func loadConfig() Config {
	return Config{
		HTTPPort:              getenv("HTTP_PORT", getenv("PORT", "8443")),
		TLSCert:               getenv("TLS_CERT", "certs/cert.pem"),
		TLSKey:                getenv("TLS_KEY", "certs/key.pem"),
		DBHost:                getenv("POSTGRES_HOST", "localhost"),
		DBPort:                getenv("POSTGRES_PORT", "6500"),
		DBUser:                getenv("POSTGRES_USER", "postgres"),
		DBPassword:            getenv("POSTGRES_PASSWORD", "password1234"),
		DBName:                getenv("POSTGRES_DB", "Aurora"),
		JWTSecret:             getenv("JWT_SECRET", "BRUH"),
		JWTExpireHours:        getenvInt("JWT_EXPIRE_HOURS", 24),
		JWTRefreshExpireHours: getenvInt("JWT_REFRESH_EXPIRE_HOURS", 720),
		InternalToken:         getenv("INTERNAL_TOKEN", "aurora-internal-token"),
		NULLUUID:              getenv("NULL_UUID", "00000000-0000-0000-0000-000000000000"),
		ConversationGRPCAddr:  getenv("CONVERSATION_ADDR", "localhost:50052"),
		LLMGRPCAddr:           getenv("LLM_ADDR", "localhost:50053"),
		STTGRPCAddr:           getenv("STT_ADDR", "localhost:50054"),
		TTSGRPCAddr:           getenv("TTS_ADDR", "localhost:50055"),
		FileGRPCAddr:          getenv("FILE_ADDR", "localhost:50056"),
		MemoryGRPCAddr:        getenv("MEMORY_ADDR", "localhost:50057"),
		KokoroHTTPAddr:        getenv("KOKORO_HTTP_ADDR", "http://localhost:8006"),
		AgentHTTPAddr:         getenv("AGENT_HTTP_ADDR", "http://localhost:50101"),
		S3Endpoint:            getenv("S3_ENDPOINT", "localhost:3900"),
		S3AccessKey:           getenv("S3_ACCESS_KEY", "GKauroradevaccesskey00001"),
		S3SecretKey:           getenv("S3_SECRET_KEY", "auroradevsecretkey00000000000000000000000000000000000000000000000000001"),
		S3UseSSL:              getenvBool("S3_API_USE_SSL", false),
		S3TTSBucket:           getenv("S3_TTS_BUCKET", "tts-cache"),
	}
}

func getenv(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func getenvInt(key string, def int) int {
	if v := os.Getenv(key); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return n
		}
	}
	return def
}

// getenvBool accepts the same truthy spellings as the Python services (in
// particular "1", which is what S3_API_USE_SSL uses in .env).
func getenvBool(key string, def bool) bool {
	v := strings.TrimSpace(strings.ToLower(os.Getenv(key)))
	if v == "" {
		return def
	}
	switch v {
	case "1", "true", "yes", "on":
		return true
	default:
		return false
	}
}
