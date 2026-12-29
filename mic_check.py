"""独立麦克风排障。沿用 Gateway 的输入参数，在本机计算四秒电平，不保存或发送声音。"""

import argparse

RATE = 48_000
CHUNK = 4_800


def diagnose(input_device: int | None) -> int:
    """显示输入设备，检查选定设备的电平及溢出，不据此推断转写或网络可用性。"""
    import numpy as np
    import sounddevice as sd

    for index, info in enumerate(sd.query_devices()):
        if info["max_input_channels"]:
            print(f"输入 {index}  {info['name']}  {int(info['default_samplerate'])} Hz")
    selected = sd.query_devices(input_device, kind="input")
    print(f"正在检测 {selected['name']}。请正常说话四秒。")
    peak_rms = 0.0
    overflow_count = 0
    with sd.InputStream(device=input_device, samplerate=RATE, channels=1,
                        dtype="float32", blocksize=CHUNK) as stream:
        for block in range(4 * RATE // CHUNK):
            samples, overflowed = stream.read(CHUNK)
            overflow_count += int(overflowed)
            if samples.shape != (CHUNK, 1) or not np.isfinite(samples).all():
                print("输入帧缺失或采样值异常。请检查设备与采样率。")
                return 1
            rms = float(np.sqrt(np.mean(samples ** 2, dtype=np.float64)))
            peak_rms = max(peak_rms, rms)
            print(f"{(block + 1) * CHUNK / RATE:4.1f}s  RMS={rms:.5f}  "
                  f"峰值={np.abs(samples).max():.5f}", flush=True)
    if overflow_count:
        print(f"检测到 {overflow_count} 次缓冲溢出，可能丢失部分声音。")
    if peak_rms < 1e-4:
        print("输入接近静音。请检查麦克风权限、输入音量和设备选择。")
        return 1
    print(f"本机采集到声音，最大 RMS 为 {peak_rms:.5f}。")
    return int(overflow_count > 0)


def main(argv: list[str] | None = None) -> int:
    """先确认本次本机采集授权，仅在用户明确要求时加载设备库。"""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--consent-devices", action="store_true", required=True,
                        help="同意本次麦克风电平检测")
    parser.add_argument("--input-device", type=int, help="输入设备编号，省略时使用系统默认输入")
    args = parser.parse_args(argv)
    if args.input_device is not None and args.input_device < 0:
        parser.error("输入设备编号必须为非负整数")
    try:
        return diagnose(args.input_device)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"麦克风检测失败，请检查设备与系统权限。{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
