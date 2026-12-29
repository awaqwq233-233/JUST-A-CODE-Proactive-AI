"""两套工作台共享的界面规则和任务指令，不采集媒体或申请额外权限。"""

PREVIEW_TIMEOUT = 1.5
VIEW_TESTS = {"scene": "识别当前画面", "model": "识别物品型号"}
TASK_ACTIVE = {"running", "publishing", "pausing", "cancelling"}
TASK_NOTICES = {
    "completed": "任务已完成，结果在「后台任务」里。",
    "partial": "任务部分完成，可在「后台任务」查看已有结果。",
    "failed": "任务未完成，请在「后台任务」查看原因。",
    "paused": "任务已暂停，进度已保存。",
    "needs_input": "请在「后台任务」补充资料或核对操作。",
    "cancelled": "任务已取消，已执行的操作不会撤回。",
}


def phone_test_status(config, ready, fresh):
    """只读本次生效的选项，关闭联网时也可按已有视觉能力识别物品。"""
    if config.gateway_phone_usb is not True:
        return False, "先选择「USB 手机后摄与麦克风」，再启动语音。"
    if not ready:
        return False, "启动手机语音后，在这里测试当前画面。"
    if not fresh:
        return False, "正在等待手机实时画面。"
    cloud = config.omni_backend == "bailian"
    if not cloud and config.gateway_transcription_enabled is not True:
        return False, "停止语音后，在设置里开启「本地转写与视觉问答」。"
    if config.gateway_consent_devices is not True or (cloud and config.bailian_consent is not True):
        return False, "请重新启动语音并确认本次设备及传输权限。"
    try:
        config.validate_phone_search()
    except ValueError:
        return False, "请重新启动语音并确认本次型号检索方式。"
    if config.phone_reverse_search:
        scope = "查型号时可向百度传图，并用必应核对。"
    elif config.phone_web_search:
        scope = "查型号时仅向必应发送产品词，图片在 Mac 比对。"
    elif config.phone_image_search:
        scope = "查型号时可向百炼传图搜索，另行计费。"
    else:
        scope = "未开启联网查款，仅依据画面识别型号。"
    voice = "每次测试可能发一张图给百炼，按用量计费。" if cloud else "本地语音处理。"
    return True, voice + scope


def request_view_test(runtime, config, kind, ready, fresh):
    """只传递白名单问题类型，不传图片、用户文字、授权开关或联网参数。"""
    if not isinstance(kind, str) or kind not in VIEW_TESTS:
        return "无法识别这项测试。"
    allowed, hint = phone_test_status(config, ready, fresh)
    if not allowed:
        return hint
    if runtime.test_phone_view(kind):
        return f"已提交「{VIEW_TESTS[kind]}」，回答会出现在对话里。"
    return "尚未提交。请等手机画面恢复、当前回答结束后重试。"


def task_snapshot(manager):
    """发布占锁时保留上一帧。兼容只提供轻量列表的旧管理器。"""
    records = manager.list(blocking=False) if hasattr(manager, 'overview') else manager.list()
    if records is None:
        return None

    def order(record):
        """分组排序只改变查看顺序，不改变执行队列。"""
        status = record.get("status")
        if status in TASK_ACTIVE:
            return (0, 0)
        if status == "queued":
            return (1, 0)
        group = {"needs_input": 2, "paused": 3}.get(status, 4)
        return (group, -(record.get("updated_at") or 0))

    return sorted(records, key=order)


def task_action(manager, message):
    """按稳定编号处理任务控制，批准时再次核对界面实际展示过的动作摘要。"""
    identifier, action = message['id'], message['action']
    if action in {'pause', 'cancel'}:
        if manager.control(identifier, action) is False:
            raise ValueError('任务已结束，请核对当前结果')
    elif action == 'resume':
        manager.resume(identifier)
    elif action == 'extend':
        manager.resume(identifier, extra_seconds=1800, extra_calls=120)
    elif action == 'supplement':
        manager.resume(identifier, inputs={'files': message.get('files', [])}, note=message['note'],
                       refresh=message.get('refresh') is True, reviewed=message.get('reviewed') is True)
    elif action == 'approve':
        with manager.lock:
            request = manager.records[identifier].get('action_request')
            if not request or request['digest'] != message.get('digest'):
                raise ValueError('操作已变化，请重新核对')
            manager.approve_action(identifier)
    elif action == 'prioritize':
        manager.prioritize(identifier)
    elif action == 'delete':
        manager.delete(identifier)
    elif action == 'stopActions':
        manager.stop_computer_actions()
    else:
        raise ValueError('不支持的任务操作')
