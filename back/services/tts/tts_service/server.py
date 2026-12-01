import logging
import os
from concurrent import futures

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection

from aurora.tts.v1 import tts_pb2, tts_pb2_grpc

from . import kokoro

logger = logging.getLogger("aurora-tts")

SERVICE_NAME = "aurora.tts.v1.TTSService"
PORT = int(os.environ.get("TTS_PORT", "50055"))


def _rid(context) -> str:
    """Trace id injected by the gateway (x-request-id metadata)."""
    try:
        md = dict(context.invocation_metadata())
    except Exception:
        return ""
    return md.get("x-request-id", "")


class TTSService(tts_pb2_grpc.TTSServiceServicer):
    def Synthesize(self, request, context):
        logger.info("Synthesize voice=%s text_len=%d request_id=%s", request.voice, len(request.text), _rid(context))
        text = request.text
        if not text.strip():
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("text must not be empty")
            return tts_pb2.SynthesizeResponse()

        try:
            audio, phonetics, audio_path = kokoro.synthesize(text, request.voice or None)
        except kokoro.KokoroError as exc:
            context.set_code(grpc.StatusCode.UNAVAILABLE)
            context.set_details(str(exc))
            return tts_pb2.SynthesizeResponse()

        return tts_pb2.SynthesizeResponse(
            audio=audio,
            phonetics=phonetics,
            audio_path=audio_path,
        )


def serve(port: int = PORT) -> grpc.Server:
    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=10),
        options=[
            ("grpc.max_send_message_length", 512 * 1024 * 1024),
            ("grpc.max_receive_message_length", 512 * 1024 * 1024),
        ],
    )
    tts_pb2_grpc.add_TTSServiceServicer_to_server(TTSService(), server)

    health_servicer = health.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    health_servicer.set(SERVICE_NAME, health_pb2.HealthCheckResponse.SERVING)

    service_names = (
        SERVICE_NAME,
        health.SERVICE_NAME,
        reflection.SERVICE_NAME,
    )
    reflection.enable_server_reflection(service_names, server)

    server.add_insecure_port(f"[::]:{port}")
    return server


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    server = serve()
    logger.info("TTS service listening on :%d", PORT)
    server.start()
    server.wait_for_termination()