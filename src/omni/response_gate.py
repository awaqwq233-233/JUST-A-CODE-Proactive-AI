"""在用户转写判定前暂存普通回复，系统查询只允许经核验的任务播报。"""

from collections import Counter
import re
import threading
import time


class ResponseGate:
    """仅在 WS 线程管理有界内存；不等待转写，不改变音视频上行。"""

    def __init__(self, pipeline, callbacks, clock=time.monotonic, request_listen=None):
        """绑定线程安全的用户句子判定，普通播放使用同句取消标志。"""
        self.pipeline, self.callbacks, self.clock = pipeline, callbacks, clock
        self.sequence = None
        self.buffer, self.size, self.started = [], Counter(), 0
        self.blocked = False
        self.counters = Counter()
        self.waited = self.responded = self.notified = False
        self.allowed_since = None
        self.request_listen = request_listen
        self.free_sequence, self.free_guard = 0, threading.Event()
        self.tail = ''

    def listening(self):
        """无转写时以听说切换划分回复；有转写时由用户话轮代次解除屏蔽。"""
        if self.pipeline is None:
            self.free_sequence += 1
            self.free_guard = threading.Event()

    def _state(self):
        """新句子丢弃旧暂存；超时或超限后该句不再恢复普通回复。"""
        sequence, policy, guard = (self.pipeline.response_state() if self.pipeline is not None else
                                   (self.free_sequence, 'allow', self.free_guard))
        if sequence != self.sequence:
            self.counters["discarded"] += len(self.buffer)
            self.buffer, self.size, self.blocked = [], Counter(), False
            self.sequence = sequence
            self.waited = self.responded = self.notified = False
            self.allowed_since = None
            self.tail = ''
        if self.buffer and self.clock() - self.started >= 15 and not self.blocked:
            self._reject("response_wait_timeout")
        if policy == "pending":
            self.waited = True
        elif (policy == "allow" and self.waited and self.allowed_since is None
              and getattr(self.pipeline, "confirmed_ordinary_sequence", sequence) == sequence):
            self.allowed_since = self.clock()
        return ("block" if self.blocked else policy), guard

    def _reject(self, code):
        """有界暂存失败明确拒绝，不把残缺普通音频冒充任务结果。"""
        self.blocked = True
        self.callbacks.on_task_event("rejected", {"code": code})

    def poll(self, *, suppress=False):
        """即使后端没有新输出，也在转写完成后及时放行普通对话。"""
        policy, guard = self._state()
        if policy == "pending":
            return []
        buffered, self.buffer = self.buffer, []
        self.size.clear()
        if policy == "block" or suppress:
            self.counters["discarded"] += len(buffered)
            buffered = []
            if policy == "block":
                return []
        if buffered:
            self.responded = True
        elif (self.allowed_since is not None and not self.responded and not self.notified
              and self.clock() - self.allowed_since >= 12):
            self.notified = True
            self.counters["no_reply_notices"] += 1
            self.callbacks.on_task_event("conversation_waiting", {"code": "conversation_no_response"})
        self.counters["released"] += len(buffered)
        return self._release(buffered, guard)

    def _release(self, outputs, guard):
        """跨增量识别连续两遍相同完整句，撤销本轮排队 PCM 并要求下一步聆听。"""
        released = []
        for kind, value in outputs:
            if kind == 'text':
                joined = self.tail + value
                if re.search(r'([^。！？!?\n]{4,100}[。！？!?])\s*\1', joined):
                    self.blocked = True
                    guard.set()
                    self.counters['repeat_interrupts'] += 1
                    if self.request_listen:
                        self.request_listen()
                    self.callbacks.on_task_event('playback_stopped', {'code': 'repeated_reply'})
                    break
                self.tail = joined[-310:]
            released.append((kind, value, guard))
        return released

    def offer(self, kind, value):
        """暂存最多 8 秒 PCM/8192 文本字节，系统请求永不放行普通回答。"""
        released = self.poll()
        policy, guard = self._state()
        if policy == "block":
            self.counters["discarded"] += 1
            return released
        if policy == "allow":
            self.responded = True
            return released + self._release([(kind, value)], guard)
        size = value.nbytes if kind == "audio" else len(value.encode("utf-8"))
        limit = 8 * 24000 * 4 if kind == "audio" else 8192
        if len(self.buffer) >= 256 or self.size[kind] + size > limit:
            self._reject("response_buffer_full")
            self.poll()
            self.counters["discarded"] += 1
            return released
        if not self.buffer:
            self.started = self.clock()
        self.buffer.append((kind, value))
        self.size[kind] += size
        self.counters["held"] += 1
        return released
