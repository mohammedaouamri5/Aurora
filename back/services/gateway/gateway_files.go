package main

import (
	"io"
	"log"
	"net/http"
	"path/filepath"
	"strings"

	filev1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/file/v1"
)

// allowedUploadExtensions mirrors the file service's ingestion pipeline
// (TEXT_EXTENSIONS + IMAGE_EXTENSIONS, plus pdf/docx): anything else is
// refused because the service cannot extract text from it.
var allowedUploadExtensions = map[string]bool{
	// text formats
	".txt": true, ".md": true, ".markdown": true, ".csv": true, ".tsv": true,
	".json": true, ".log": true, ".yaml": true, ".yml": true, ".ini": true,
	".cfg": true, ".conf": true, ".rtf": true, ".py": true, ".go": true,
	".js": true, ".jsx": true, ".ts": true, ".tsx": true, ".java": true,
	".c": true, ".h": true, ".cpp": true, ".rs": true, ".rb": true,
	".php": true, ".sh": true, ".html": true, ".xml": true, ".sql": true,
	".toml": true,
	// office + pdf
	".pdf": true, ".docx": true, ".doc": true,
	// images (OCR candidates)
	".png": true, ".jpg": true, ".jpeg": true, ".tiff": true, ".tif": true,
	".bmp": true, ".webp": true, ".gif": true,
}

type fileResponse struct {
	FileID   string `json:"FileID"`
	OwnerID  string `json:"OwnerID"`
	FileName string `json:"FileName"`
	MetaData string `json:"MetaData"`
}

// handleUploadFile forwards POST /api/v1/files/upload to FileService. The
// multipart form carries one file per `file` field (frontend file-upload.js).
func (gw *Gateway) handleUploadFile(w http.ResponseWriter, r *http.Request) {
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

	for _, headers := range files {
		for _, fh := range headers {
			if !allowedUploadExtensions[strings.ToLower(filepath.Ext(fh.Filename))] {
				writePlain(w, http.StatusBadRequest, `{"error":"unsupported file type: `+fh.Filename+`"}`)
				return
			}
		}
	}

	uploaded := 0
	for _, headers := range files {
		for _, fh := range headers {
			f, err := fh.Open()
			if err != nil {
				continue
			}
			content, err := io.ReadAll(f)
			f.Close()
			if err != nil {
				continue
			}

			if _, err := gw.cli.File.Upload(gw.outgoingCtx(r.Context()), &filev1.UploadRequest{
				FileName:    fh.Filename,
				Content:     content,
				UserId:      userID,
				ContentType: fh.Header.Get("Content-Type"),
			}); err != nil {
				log.Printf("upload %s: %v", fh.Filename, err)
				continue
			}
			uploaded++
		}
	}

	if uploaded == 0 {
		writePlain(w, http.StatusBadRequest, `{"error":"no files uploaded"}`)
		return
	}
	w.WriteHeader(http.StatusOK)
}

// handleListFiles forwards GET /api/v1/files to FileService (the user's own
// documents, formerly /RAG/my-docs).
func (gw *Gateway) handleListFiles(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	resp, err := gw.cli.File.List(gw.outgoingCtx(r.Context()), &filev1.ListFilesRequest{
		UserId: userID,
	})
	if err != nil {
		writeErr(w, err)
		return
	}

	files := make([]fileResponse, 0, len(resp.GetFiles()))
	for _, f := range resp.GetFiles() {
		files = append(files, fileResponse{
			FileID:   f.GetFileId().GetValue(),
			OwnerID:  f.GetOwnerId(),
			FileName: f.GetFileName(),
			MetaData: f.GetMetadata(),
		})
	}

	writeJSON(w, http.StatusOK, map[string]any{"files": files})
}
