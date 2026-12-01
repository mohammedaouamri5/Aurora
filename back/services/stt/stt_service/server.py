import logging
import os
from concurrent import futures

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection

from aurora.stt.v1 import stt_pb2, stt_pb2_grpc

from .transcribe import TranscribeError, transcribe

logger = logging.getLogger("aurora-stt")

SERVICE_NAME = "aurora.stt.v1.STTService"
PORT = int(os.environ.get("STT_PORT", "50054"))


def _rid(context) -> str:
    """Trace id injected by the gateway (x-request-id metadata)."""
    try:
        md = dict(context.invocation_metadata())
    except Exception:
        return ""
    return md.get("x-request-id", "")


class STTService(stt_pb2_grpc.STTServiceServicer):
    def Transcribe(self, request, context):
        logger.info("Transcribe filename=%s language=%s bytes=%d request_id=%s", request.filename, request.language, len(request.audio), _rid(context))
        audio = request.audio
        if not audio:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("audio bytes must not be empty")
            return stt_pb2.TranscribeResponse()

        try:
            result = transcribe(
                audio,
                filename=request.filename or "audio",
                language=request.language or None,
            )
        except TranscribeError as exc:
            context.set_code(grpc.StatusCode.UNAVAILABLE)
            context.set_details(str(exc))
            return stt_pb2.TranscribeResponse()

        response = stt_pb2.TranscribeResponse(
            text=result["text"],
            language=result["language"],
            task=result["task"],
        )
        for i, seg in enumerate(result["segments"]):
            response.segments.add(
                id=seg.get("id", i),
                start=seg.get("start", 0.0),
                end=seg.get("end", 0.0),
                text=seg.get("text", ""),
            )
        return response


def serve(port: int = PORT) -> grpc.Server:
    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=10),
        options=[
            ("grpc.max_send_message_length", 512 * 1024 * 1024),
            ("grpc.max_receive_message_length", 512 * 1024 * 1024),
        ],
    )
    stt_pb2_grpc.add_STTServiceServicer_to_server(STTService(), server)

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
    logger.info("STT service listening on :%d", PORT)
    server.start()
    server.wait_for_termination()