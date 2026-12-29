"""独立摄像头排障。仅预览指定的本机摄像头，不保存图像、不推流，按 Q 或 Esc 退出。"""

import argparse
import time


def diagnose(camera: int) -> int:
    """只尝试选定设备。首次授权可能延迟生效，打开失败时释放设备后重试一次。"""
    import cv2

    title = "J.A.C. Camera"
    for attempt in range(2):
        capture = cv2.VideoCapture(camera)
        visible = False
        try:
            if capture.isOpened():
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                print(f"正在预览摄像头 {camera}，按 Q 或 Esc 退出。")
                while True:
                    ok, frame = capture.read()
                    if not ok or frame is None or not frame.size:
                        print("摄像头未返回有效画面，请检查设备连接或是否被占用。")
                        return 1
                    cv2.imshow(title, frame)
                    visible = True
                    if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q"), 27):
                        return 0
                    if cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                        return 0
        finally:
            capture.release()
            if visible:
                cv2.destroyAllWindows()
        if attempt == 0:
            print("摄像头暂未就绪，请检查系统授权。两秒后重试同一设备。")
            time.sleep(2)
    print("未能打开摄像头，请检查设备编号、系统权限或占用状态。")
    return 1


def main(argv: list[str] | None = None) -> int:
    """先确认本次预览授权，避免参数错误时打开设备或扫描其他摄像头。"""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--consent-devices", action="store_true", required=True,
                        help="同意本次本机摄像头预览")
    parser.add_argument("--camera", type=int, default=0, help="摄像头编号，默认为 0")
    args = parser.parse_args(argv)
    if args.camera < 0:
        parser.error("摄像头编号必须为非负整数")
    try:
        return diagnose(args.camera)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"摄像头预览失败。{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
