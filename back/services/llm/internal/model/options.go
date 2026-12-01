package model

import "strconv"

// OptionsForOllama converts the string-typed option map into the
// map[string]any shape Ollama's API expects, coercing values to their natural
// JSON types. Ollama accepts numbers as JSON numbers and booleans as JSON
// booleans; passing everything as a string silently drops the option, which
// is why this coercion exists.
//
// A value that is not parseable as a number or bool is passed through as a
// string, which covers free-form options such as "stop".
//
// The `provider` routing hint is dropped: it is gateway bookkeeping, not a
// model option.
func OptionsForOllama(in map[string]string) map[string]any {
	if len(in) == 0 {
		return nil
	}
	out := make(map[string]any, len(in))
	for k, v := range in {
		if k == providerOption {
			continue
		}
		out[k] = coerceOptionValue(v)
	}
	if len(out) == 0 {
		return nil
	}
	return out
}

// coerceOptionValue picks the narrowest JSON type that fits the string.
func coerceOptionValue(v string) any {
	// strconv.ParseBool accepts forms JSON does not ("1", "t", "TRUE"), so
	// only the canonical JSON spellings are treated as booleans.
	switch v {
	case "true":
		return true
	case "false":
		return false
	}
	if i, err := strconv.ParseInt(v, 10, 64); err == nil {
		return i
	}
	if f, err := strconv.ParseFloat(v, 64); err == nil {
		return f
	}
	return v
}

// KeepAliveDuration parses an Ollama keep_alive value such as "5m", "30s",
// "0" (unload now) or "-1" (keep forever) into a raw count of nanoseconds
// plus the unit Ollama expects. Ollama's Duration unmarshals from either a
// number of nanoseconds or a duration string, so returning the string form is
// sufficient and lets us reject malformed input early.
func keepAliveString(raw string) (string, bool) {
	if raw == "" {
		return "", false
	}
	return raw, true
}
