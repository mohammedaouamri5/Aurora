import axios from "axios";

const url = import.meta.env.VITE_BACK_END_URL;

const authHeaders = () => {
  const token = localStorage.getItem("token");
  return token
    ? { Authorization: token }
    : {};
};

// transcribeAudio sends a recorded audio Blob to the STT service and returns
// the transcript text so it can be sent as a regular message.
export async function transcribeAudio(blob) {
  const formData = new FormData();
  const ext = blob.type.includes("mp4") ? "mp4" : "webm";
  formData.append("file", blob, `recording.${ext}`);

  const res = await axios.post(`${url}/api/v1/stt/transcribe`, formData, {
    headers: {
      ...authHeaders(),
      "Content-Type": "multipart/form-data",
    },
  });

  if (res.status !== 200) {
    throw new Error("Transcription failed");
  }
  return res.data.text || "";
}

// The element currently playing. We keep a reference so the browser never
// garbage-collects a freshly created Audio mid-playback (which surfaces as a
// "media was removed from the document" AbortError).
let activeAudio = null

// stopSpeaking pauses any ongoing playback and releases its object URL.
export function stopSpeaking() {
  if (activeAudio) {
    const url = activeAudio._url
    activeAudio.pause()
    if (url) {
      URL.revokeObjectURL(url)
      activeAudio._url = null
    }
  }
}

// speakText asks the TTS service to synthesize the given text (or returns the
// cached bucket object), then plays the returned audio through the browser.
// voice falls back to the shared default (sarah) so old sessions keep working.
export async function speakText(text, voice = "af_sarah") {
  const res = await axios.post(
    `${url}/api/v1/tts/synthesize`,
    { text, voice },
    {
      headers: {
        ...authHeaders(),
        "Content-Type": "application/json",
      },
    }
  );

  if (res.status !== 200 || !res.data.audio) {
    throw new Error("TTS failed");
  }

  const binary = atob(res.data.audio);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  const blob = new Blob([bytes], { type: "audio/wav" });

  stopSpeaking()

  const objectUrl = URL.createObjectURL(blob)
  const audio = new Audio(objectUrl)
  audio._url = objectUrl
  activeAudio = audio
  audio.addEventListener("ended", () => {
    if (activeAudio === audio) {
      activeAudio = null
      URL.revokeObjectURL(objectUrl)
    }
  })

  try {
    await audio.play()
  } catch (err) {
    // AbortError means the previous clip was interrupted by a newer play() or
    // by stopSpeaking() — the audio was delivered fine, so this is expected.
    if (err.name !== "AbortError") throw err
  }
}
