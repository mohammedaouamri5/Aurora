package main

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"io"
	"mime/multipart"
	"net/http"
	"strings"

	sttv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/stt/v1"
	ttsv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/tts/v1"
)

// firstFile returns the first uploaded file header from a multipart form.
func firstFile(files map[string][]*multipart.FileHeader) *multipart.FileHeader {
	for _, headers := range files {
		if len(headers) > 0 {
			return headers[0]
		}
	}
	return nil
}

// handleSTTTranscribe forwards a recorded audio file to the STT service and
// returns the transcript so the frontend can send it as a normal message.
func (gw *Gateway) handleSTTTranscribe(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	files, err := uploadedFiles(r)
	if err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"invalid multipart form"}`)
		return
	}
	fh := firstFile(files)
	if fh == nil {
		writePlain(w, http.StatusBadRequest, `{"error":"audio file is required"}`)
		return
	}

	f, err := fh.Open()
	if err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"cannot read audio"}`)
		return
	}
	defer f.Close()
	audio, err := io.ReadAll(f)
	if err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"cannot read audio"}`)
		return
	}

	resp, err := gw.cli.STT.Transcribe(gw.outgoingCtx(r.Context()), &sttv1.TranscribeRequest{
		Audio:    audio,
		Filename: fh.Filename,
	})
	if err != nil {
		writeErr(w, err)
		return
	}

	segments := make([]map[string]any, 0, len(resp.GetSegments()))
	for _, s := range resp.GetSegments() {
		segments = append(segments, map[string]any{
			"id":    s.GetId(),
			"start": s.GetStart(),
			"end":   s.GetEnd(),
			"text":  s.GetText(),
		})
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"text":     resp.GetText(),
		"language": resp.GetLanguage(),
		"task":     resp.GetTask(),
		"segments": segments,
	})
}

// handleTTSSynthesize turns any text into audio via the TTS service so the
// frontend can play it back. The user's default voice is used unless the
// request overrides it with `voice`.
func (gw *Gateway) handleTTSSynthesize(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	var body struct {
		Text  string `json:"text"`
		Voice string `json:"voice,omitempty"`
	}
	if err := decodeJSON(r, &body); err != nil || strings.TrimSpace(body.Text) == "" {
		writePlain(w, http.StatusBadRequest, `{"error":"text is required"}`)
		return
	}

	voice := strings.TrimSpace(body.Voice)
	if voice == "" {
		var user User
		if err := gw.db.First(&user, "user_id = ?", userID).Error; err == nil {
			voice = user.Voice
		}
	}

	resp, err := gw.cli.TTS.Synthesize(gw.outgoingCtx(r.Context()), &ttsv1.SynthesizeRequest{
		Text:  body.Text,
		Voice: voice,
	})
	if err != nil {
		writeErr(w, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"audio":      base64.StdEncoding.EncodeToString(resp.GetAudio()),
		"phonetics":  resp.GetPhonetics(),
		"audio_path": audioURL(r, resp.GetAudioPath()),
	})
}

// handleTTSStream proxies the kokoro SSE stream to the frontend.
func (gw *Gateway) handleTTSStream(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	var body struct {
		Text  string `json:"text"`
		Voice string `json:"voice,omitempty"`
	}
	if err := decodeJSON(r, &body); err != nil || strings.TrimSpace(body.Text) == "" {
		writePlain(w, http.StatusBadRequest, `{"error":"text is required"}`)
		return
	}

	voice := strings.TrimSpace(body.Voice)
	if voice == "" {
		var user User
		if err := gw.db.First(&user, "user_id = ?", userID).Error; err == nil {
			voice = user.Voice
		}
	}

	payload := map[string]any{"text": body.Text, "voice": voice}
	gw.proxySSE(w, r, "POST", "/tts/stream", payload)
}

// handleTTSVoices lists the voices the kokoro backend knows about.
func (gw *Gateway) handleTTSVoices(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyJSON(w, r, "GET", "/voices", nil)
}

// handleTTSAddVoice forwards an uploaded .npz to the kokoro backend.
func (gw *Gateway) handleTTSAddVoice(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyMultipart(w, r, "POST", "/voices")
}

// proxySSE forwards an authenticated request to the kokoro backend and pumps
// its text/event-stream back to the client as-is.
func (gw *Gateway) proxySSE(w http.ResponseWriter, r *http.Request, method, path string, body any) {
	b, err := json.Marshal(body)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	req, err := http.NewRequestWithContext(r.Context(), method, gw.cfg.KokoroHTTPAddr+path, bytes.NewReader(b))
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	req.Header.Set("Content-Type", "application/json")

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": "kokoro unreachable"})
		return
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		bodyBytes, _ := io.ReadAll(resp.Body)
		writeplainOrJSON(w, resp.StatusCode, bodyBytes)
		return
	}

	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.WriteHeader(http.StatusOK)
	flusher, ok := w.(http.Flusher)
	if !ok {
		io.Copy(w, resp.Body)
		return
	}
	buf := make([]byte, 4096)
	for {
		n, err := resp.Body.Read(buf)
		if n > 0 {
			if _, werr := w.Write(buf[:n]); werr != nil {
				return
			}
			flusher.Flush()
		}
		if err != nil {
			return
		}
	}
}

// proxyJSON forwards a JSON request to the kokoro backend and echoes the JSON.
func (gw *Gateway) proxyJSON(w http.ResponseWriter, r *http.Request, method, path string, body any) {
	req, err := http.NewRequestWithContext(r.Context(), method, gw.cfg.KokoroHTTPAddr+path, nil)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
			return
		}
		req.Body = io.NopCloser(bytes.NewReader(b))
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": "kokoro unreachable"})
		return
	}
	defer resp.Body.Close()
	bodyBytes, _ := io.ReadAll(resp.Body)
	writeplainOrJSON(w, resp.StatusCode, bodyBytes)
}

// proxyMultipart forwards the incoming multipart form to the kokoro backend.
func (gw *Gateway) proxyMultipart(w http.ResponseWriter, r *http.Request, method, path string) {
	req, err := http.NewRequestWithContext(r.Context(), method, gw.cfg.KokoroHTTPAddr+path, r.Body)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	req.Header.Set("Content-Type", r.Header.Get("Content-Type"))
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": "kokoro unreachable"})
		return
	}
	defer resp.Body.Close()
	bodyBytes, _ := io.ReadAll(resp.Body)
	writeplainOrJSON(w, resp.StatusCode, bodyBytes)
}

// writeplainOrJSON echoes the backend's response body, preserving a plain
// error string when the body is not JSON.
func writeplainOrJSON(w http.ResponseWriter, status int, body []byte) {
	if len(body) > 0 && body[0] == '{' {
		writeRaw(w, status, "application/json", body)
		return
	}
	writePlain(w, status, string(body))
}
