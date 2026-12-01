package main

import (
	"fmt"
	"net/http"
	"path/filepath"
	"strings"

	"github.com/minio/minio-go/v7"
	"github.com/minio/minio-go/v7/pkg/credentials"
)

// s3Client lazily builds an authenticated S3 client (Garage in dev) from
// config — the minio-go client is a generic S3 client.
func (gw *Gateway) s3Client() (*minio.Client, error) {
	gw.s3Once.Do(func() {
		gw.s3, gw.s3InitErr = minio.New(gw.cfg.S3Endpoint, &minio.Options{
			Creds:  credentials.NewStaticV4(gw.cfg.S3AccessKey, gw.cfg.S3SecretKey, ""),
			Secure: gw.cfg.S3UseSSL,
		})
	})
	return gw.s3, gw.s3InitErr
}

// validObjectKey rejects anything that could escape the bucket's tts prefix.
func validObjectKey(key string) bool {
	if !strings.HasPrefix(key, "tts/") || !strings.HasSuffix(key, ".wav") {
		return false
	}
	if strings.Contains(key, "..") || strings.ContainsAny(key, " \t\r\n") {
		return false
	}
	for _, r := range key {
		if !(r == '/' || r == '.' || r == '-' || r == '_' ||
			(r >= 'a' && r <= 'z') || (r >= '0' && r <= '9')) {
			return false
		}
	}
	return true
}

// handleTTSAudio streams a cached TTS clip from the tts-cache bucket. The
// object key is embedded in the URL path (e.g. /tts/audio/tts/<hash>.wav) so
// the browser can seek and download the file named by the message hash.
func (gw *Gateway) handleTTSAudio(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	key := strings.TrimPrefix(r.URL.Path, "/api/v1/tts/audio/")
	if !validObjectKey(key) {
		writePlain(w, http.StatusBadRequest, `{"error":"invalid audio path"}`)
		return
	}

	client, err := gw.s3Client()
	if err != nil {
		writePlain(w, http.StatusBadGateway, `{"error":"storage unavailable"}`)
		return
	}

	obj, err := client.GetObject(r.Context(), gw.cfg.S3TTSBucket, key, minio.GetObjectOptions{})
	if err != nil {
		writePlain(w, http.StatusBadGateway, `{"error":"storage unavailable"}`)
		return
	}
	defer obj.Close()

	info, err := obj.Stat()
	if err != nil {
		// minio returns an error wrapping an "object not found" response.
		writePlain(w, http.StatusNotFound, `{"error":"audio not found"}`)
		return
	}

	w.Header().Set("Content-Type", "audio/wav")
	w.Header().Set("Content-Disposition", `inline; filename="`+filepath.Base(key)+`"`)
	w.Header().Set("Cache-Control", "public, max-age=604800, immutable")
	http.ServeContent(w, r, filepath.Base(key), info.LastModified, obj)
}

// audioURL builds the absolute URL at which a cached TTS clip can be fetched,
// so the client gets a real file (named by the message hash) instead of only
// inline base64. The bucket prefix is stripped: audio_path from the TTS service
// is "tts-cache/tts/<hash>.wav" and the clip lives at /api/v1/tts/audio/tts/<hash>.wav.
func audioURL(r *http.Request, audioPath string) string {
	clip := strings.TrimPrefix(audioPath, "tts-cache/")
	if !validObjectKey(clip) {
		return ""
	}
	scheme := "http"
	if r.TLS != nil || r.Header.Get("X-Forwarded-Proto") == "https" {
		scheme = "https"
	}
	return fmt.Sprintf("%s://%s/api/v1/tts/audio/%s", scheme, r.Host, clip)
}
