# Aurora kokoro TTS backend.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libespeak-ng1 \
        espeak-ng-data \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Model + voices (kokoro-onnx does not auto-download; ship them in the image).
ARG RELEASE=model-files-v1.0
ARG MODEL_VERSION=v1.0
RUN mkdir -p /data \
    && curl -fsSL -o /data/kokoro-${MODEL_VERSION}.onnx \
       https://github.com/thewh1teagle/kokoro-onnx/releases/download/${RELEASE}/kokoro-${MODEL_VERSION}.onnx \
    && curl -fsSL -o /data/voices-${MODEL_VERSION}.bin \
       https://github.com/thewh1teagle/kokoro-onnx/releases/download/${RELEASE}/voices-${MODEL_VERSION}.bin

COPY . .

ENV KOKORO_MODEL_PATH=/data/kokoro-v1.0.onnx \
    KOKORO_VOICES_PATH=/data/voices-v1.0.bin \
    KOKORO_DATA_DIR=/data \
    DEFAULT_VOICE=af_sarah

EXPOSE 8006

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8006"]