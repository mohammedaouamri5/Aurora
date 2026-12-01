"use client"

import { useRef, useState } from "react"
import { transcribeAudio } from "../utils/speech.js"

// useRecording captures microphone audio, sends it to the STT service when the
// user stops, and hands the transcript back through onTranscript.
export function useRecording(onTranscript) {
  const [isRecording, setIsRecording] = useState(false)
  const mediaRecorderRef = useRef(null)
  const streamRef = useRef(null)
  const chunksRef = useRef([])

  const startRecording = async () => {
    if (mediaRecorderRef.current) {
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const recorder = new MediaRecorder(stream)
      mediaRecorderRef.current = recorder
      streamRef.current = stream
      chunksRef.current = []

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          chunksRef.current.push(event.data)
        }
      }

      recorder.onstop = async () => {
        const type = recorder.mimeType || "audio/webm"
        const blob = new Blob(chunksRef.current, { type })
        streamRef.current?.getTracks().forEach((track) => track.stop())
        streamRef.current = null
        mediaRecorderRef.current = null
        setIsRecording(false)

        try {
          const text = await transcribeAudio(blob)
          if (onTranscript && text.trim()) {
            onTranscript(text.trim())
          }
        } catch (err) {
          console.error("Transcription failed:", err)
        }
      }

      recorder.start()
      setIsRecording(true)
    } catch (err) {
      console.error("Microphone unavailable:", err)
    }
  }

  const stopRecording = () => {
    const recorder = mediaRecorderRef.current
    if (recorder && recorder.state !== "inactive") {
      recorder.stop()
    }
  }

  const toggleRecording = () => {
    if (isRecording) {
      stopRecording()
    } else {
      startRecording()
    }
  }

  return {
    isRecording,
    startRecording,
    stopRecording,
    toggleRecording,
  }
}
