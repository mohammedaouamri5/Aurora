package llm

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"strings"
)

// Vision attachment limits. These bound the request before it reaches
// Ollama, which would otherwise base64 everything and try to load the image
// into VRAM.
const (
	// MaxImageBytes is the per-image ceiling (20 MiB). Ollama resizes to the
	// model's input resolution, but the full file still crosses the wire.
	MaxImageBytes = 20 << 20
	// MaxImagesPerMessage is how many images a single message may carry.
	MaxImagesPerMessage = 16
)

// VisionError describes why an image payload was rejected. It is returned
// before any provider call so the caller sees an actionable message.
type VisionError struct {
	// Index is the position of the offending image within the message.
	Index int
	// Reason is a short machine-friendly cause.
	Reason string
	// Detail is the human-readable explanation.
	Detail string
}

func (e *VisionError) Error() string {
	return fmt.Sprintf("image %d rejected (%s): %s", e.Index, e.Reason, e.Detail)
}

// ValidateImages checks a message's image attachments for problems that
// Ollama would otherwise report as an opaque decode failure, or that would
// waste VRAM. It returns the first violation found, or nil.
//
// Detection is format-agnostic by sniffing magic bytes, so a mislabelled but
// genuine image still passes.
func ValidateImages(index int, images [][]byte) error {
	if len(images) > MaxImagesPerMessage {
		return &VisionError{
			Index:  index,
			Reason: "too_many_images",
			Detail: fmt.Sprintf("%d images attached, limit is %d", len(images), MaxImagesPerMessage),
		}
	}
	for _, img := range images {
		if len(img) == 0 {
			return &VisionError{
				Index:  index,
				Reason: "empty_image",
				Detail: "image has zero bytes",
			}
		}
		if len(img) > MaxImageBytes {
			return &VisionError{
				Index:  index,
				Reason: "image_too_large",
				Detail: fmt.Sprintf("image is %.1f MiB, limit is %d MiB",
					float64(len(img))/(1<<20), MaxImageBytes>>20),
			}
		}
		if _, ok := sniffImageFormat(img); !ok {
			return &VisionError{
				Index:  index,
				Reason: "unsupported_format",
				Detail: "payload is not a PNG, JPEG, GIF, BMP, WebP, TIFF or AVIF image",
			}
		}
	}
	return nil
}

// CountImages returns the total number of image attachments across a chat.
func CountImages[T interface{ GetImages() [][]byte }](messages []T) int {
	n := 0
	for _, m := range messages {
		n += len(m.GetImages())
	}
	return n
}

// sniffImageFormat reports whether data looks like a supported image, and
// its format name when recognised. Magic bytes are checked directly rather
// than trusting a filename or content type, since the gateway receives raw
// bytes.
func sniffImageFormat(data []byte) (string, bool) {
	// Container magic prefixes, longest-first where prefixes overlap.
	prefixes := []struct {
		magic []byte
		name  string
	}{
		{[]byte("\x89PNG\r\n\x1a\n"), "png"},
		{[]byte("\xff\xd8\xff"), "jpeg"},
		{[]byte("GIF87a"), "gif"},
		{[]byte("GIF89a"), "gif"},
		{[]byte("BM"), "bmp"},
		{[]byte("II*\x00"), "tiff"},
		{[]byte("MM\x00*"), "tiff"},
	}
	for _, p := range prefixes {
		if bytes.HasPrefix(data, p.magic) {
			return p.name, true
		}
	}
	// RIFF....WEBP
	if len(data) >= 12 && bytes.Equal(data[0:4], []byte("RIFF")) &&
		bytes.Equal(data[8:12], []byte("WEBP")) {
		return "webp", true
	}
	// ....ftyp<brand> for AVIF/HEIF.
	if len(data) >= 12 && bytes.Equal(data[4:8], []byte("ftyp")) {
		brand := strings.ToLower(string(data[8:12]))
		if strings.HasPrefix(brand, "avif") || strings.HasPrefix(brand, "avis") {
			return "avif", true
		}
	}
	return "", false
}

// EncodeImageForLog returns a short, non-reversible descriptor for an image
// payload, safe to include in logs and error messages.
func EncodeImageForLog(img []byte) string {
	sum := sha256.Sum256(img)
	return fmt.Sprintf("<image %d bytes sha256:%s>", len(img),
		hex.EncodeToString(sum[:4]))
}

// base64Len reports the encoded size of raw image bytes, which is what
// actually crosses the wire to Ollama.
func base64Len(n int) int {
	return base64.StdEncoding.EncodedLen(n)
}
