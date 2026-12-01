import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from aurora.common.v1 import common_pb2
from aurora.conversation.v1 import conversation_pb2
from aurora.file.v1 import file_pb2
from aurora_shared.db.models import Users, Assistants, Conversations, Files


def test_message_round_trip():
    m = common_pb2.Message(
        created_at=common_pb2.Timestamp(seconds=123, nanos=456),
        role="user",
        content="hello",
        audio_path="/tmp/audio.wav",
        thinking="hmm",
        tool_name="search",
    )
    data = m.SerializeToString()
    m2 = common_pb2.Message()
    m2.ParseFromString(data)
    assert m2.role == "user"
    assert m2.content == "hello"
    assert m2.audio_path == "/tmp/audio.wav"
    assert m2.thinking == "hmm"
    assert m2.created_at.seconds == 123
    assert m2.created_at.nanos == 456


def test_wave_round_trip():
    w = common_pb2.Wave(
        audio_input="a",
        text_input="t",
        audio_output="o",
        text_output="o2",
        phonitics_output="p",
    )
    data = w.SerializeToString()
    w2 = common_pb2.Wave()
    w2.ParseFromString(data)
    assert w2.audio_input == "a"
    assert w2.phonitics_output == "p"


def test_service_descriptors():
    req = conversation_pb2.CreateConversationRequest(
        assistant_id="18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"
    )
    assert req.assistant_id == "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"


def test_orm_models_exist():
    assert Users.__tablename__ == "users"
    assert Assistants.__tablename__ == "assistants"
    assert Conversations.__tablename__ == "conversations"
    assert Files.__tablename__ == "files"


def test_file_proto_additive_fields():
    owner = "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"
    req = file_pb2.UploadRequest(
        file_name="notes.txt",
        content=b"hello aurora",
        user_id=owner,
        content_type="text/plain",
    )
    req2 = file_pb2.UploadRequest()
    req2.ParseFromString(req.SerializeToString())
    assert req2.file_name == "notes.txt"
    assert req2.content == b"hello aurora"
    assert req2.user_id == owner
    assert req2.content_type == "text/plain"

    info = file_pb2.FileInfo(owner_id=owner, file_name="notes.txt")
    info2 = file_pb2.FileInfo()
    info2.ParseFromString(info.SerializeToString())
    assert info2.owner_id == owner
    assert info2.file_name == "notes.txt"