"""覆盖 USB 模式的开口帧、延迟转写和会话清理。"""
import asyncio
import base64
from types import SimpleNamespace

import numpy as np
import pytest

from src.omni.gateway_client import GatewayCallbacks
from src.omni.phone_media import PhoneDevices
from src.omni.realtime_protocol import build_input
from src.omni.task_pipeline import TaskPipeline, VadSegmenter, visual_question_key
from src.omni.visual_reply import VisualReply


def test_phone_question_uses_frame_at_speech_onset():
    """模拟先看 A、说话时转向 B，检验视觉请求实际选取和编码的 JPEG。"""
    phone = PhoneDevices(input_device=None, output_device=None, camera=0)
    first = phone.publish_frame(np.full((480, 640, 3), 20, np.uint8))
    second = phone.publish_frame(np.full((480, 640, 3), 180, np.uint8))
    phone.history.extend([(10.0, first), (10.2, second)])
    pipeline = TaskPipeline(GatewayCallbacks())
    pipeline.frame_at = phone.frame_at
    pipeline.begin_session()
    pipeline.segmenter = VadSegmenter(detector=SimpleNamespace(is_speech=lambda *_: True),
                                      on_start=pipeline._response_started)
    pipeline.segmenter.feed(np.ones(4800, dtype=np.float32) * .2, ended_at=10.35)
    assert pipeline.turn_jpeg == first and phone.latest_video() == second
    seq = pipeline.response_sequence
    pipeline.visual_intent = (seq, 'scene', False)
    pipeline.response_policy = 'allow'
    pipeline.user_quiet = lambda: True
    gate = SimpleNamespace(sequence=seq, blocked=False, responded=False)
    visual = VisualReply(pipeline)
    query = asyncio.run(visual.next_input(second, gate, False, 45))
    assert query['kind'] == 'scene'
    sent = build_input(np.zeros(16000, dtype=np.float32), visual.request_jpeg)
    assert base64.b64decode(sent['input']['video_frames'][0]) == first
    pipeline.invalidate()
    assert visual.caption({'id': query['id'], 'state': 'caption', 'text': '旧回复'}) is None
    pipeline.begin_session()
    assert pipeline.turn_jpeg is None
    assert phone.frame_at(9.0) is None and phone.frame_at(12.0) is None


@pytest.mark.parametrize('text', ['这是什么？', '这个是什么东西？', '這是什麼？'])
def test_phone_object_questions(text):
    """只识别完整指代问句，带附加操作的句子不能冒充视觉请求。"""
    assert visual_question_key(text)
    assert not visual_question_key(text + '打开文件')
