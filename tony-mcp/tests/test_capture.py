from PIL import Image

from tony_mcp import capture


def test_black_frame_falls_back(monkeypatch):
    monkeypatch.setattr(capture, "_grab_mss", lambda: Image.new("RGB", (10, 10), "black"))
    monkeypatch.setattr(capture, "_grab_with_tool", lambda name, args: Image.new("RGB", (10, 10), "red"))
    _image, method = capture.grab_screen()
    assert method == capture.FALLBACK_TOOLS[0][0]


def test_no_method_raises(monkeypatch):
    monkeypatch.setattr(capture, "_grab_mss", lambda: Image.new("RGB", (10, 10), "black"))
    monkeypatch.setattr(capture, "_grab_with_tool", lambda name, args: None)
    try:
        capture.grab_screen()
    except capture.CaptureError:
        return
    raise AssertionError("expected CaptureError")


def test_concurrent_captures_take_turns(monkeypatch):
    import threading
    import time

    from PIL import Image

    from tony_mcp import capture

    active, peak = [0], [0]

    def slow_grab():
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        active[0] -= 1
        return Image.new("RGB", (4, 4), (200, 10, 10)), "fake"

    monkeypatch.setattr(capture, "_grab_screen_unlocked", slow_grab)
    threads = [threading.Thread(target=capture.grab_screen) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak[0] == 1  # never two captures at once
