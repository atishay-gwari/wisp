import pytest
from core.capture import CoordSpace


def mon(left, top, w, h):
    return {"left": left, "top": top, "width": w, "height": h}


def test_defaults():
    cs = CoordSpace()
    assert cs.scale == 1.0 and cs.left == 0 and cs.top == 0
    assert cs.img_w == 0 and cs.img_h == 0


def test_update_stores_fields():
    cs = CoordSpace()
    cs.update(mon(10, 20, 1920, 1080), 1024, 576)
    assert (cs.left, cs.top, cs.screen_w, cs.screen_h) == (10, 20, 1920, 1080)
    assert (cs.img_w, cs.img_h) == (1024, 576)


def test_scale_downscaled_1920_to_1024():
    cs = CoordSpace()
    cs.update(mon(0, 0, 1920, 1080), 1024, 576)
    assert cs.scale == pytest.approx(1.875)


def test_to_screen_downscaled():
    cs = CoordSpace()
    cs.update(mon(0, 0, 1920, 1080), 1024, 576)
    assert cs.to_screen(0, 0) == (0, 0)
    assert cs.to_screen(1024, 576) == (1920, 1080)
    assert cs.to_screen(100, 100) == (188, 188)  # 187.5 rounds to 188 (banker's: 188)


def test_to_image_downscaled():
    cs = CoordSpace()
    cs.update(mon(0, 0, 1920, 1080), 1024, 576)
    assert cs.to_image(1920, 1080) == (1024, 576)
    assert cs.to_image(960, 540) == (512, 288)


def test_negative_origin_monitor():
    cs = CoordSpace()
    cs.update(mon(-1920, 0, 1920, 1080), 1280, 720)
    assert cs.scale == pytest.approx(1.5)
    assert cs.to_screen(0, 0) == (-1920, 0)
    assert cs.to_screen(100, 100) == (-1770, 150)
    assert cs.to_image(-1920, 0) == (0, 0)


def test_positive_origin_with_negative_top():
    cs = CoordSpace()
    cs.update(mon(1920, -200, 1920, 1080), 1280, 720)
    assert cs.to_screen(0, 0) == (1920, -200)
    assert cs.to_screen(200, 200) == (2220, 100)
    assert cs.to_image(2220, 100) == (200, 200)


@pytest.mark.parametrize("m,iw,ih", [
    (mon(0, 0, 1920, 1080), 1024, 576),
    (mon(-1920, 0, 1920, 1080), 1280, 720),
    (mon(1920, -200, 2560, 1440), 1280, 720),
    (mon(0, 0, 1280, 720), 1280, 720),
])
def test_round_trip_within_one_pixel(m, iw, ih):
    cs = CoordSpace()
    cs.update(m, iw, ih)
    for x, y in [(0, 0), (1, 1), (333, 77), (iw // 2, ih // 2), (iw, ih)]:
        sx, sy = cs.to_screen(x, y)
        rx, ry = cs.to_image(sx, sy)
        assert abs(rx - x) <= 1 and abs(ry - y) <= 1


def test_zero_img_w_gives_scale_one():
    cs = CoordSpace()
    cs.update(mon(0, 0, 1920, 1080), 0, 0)
    assert cs.scale == 1.0
    assert cs.to_screen(5, 6) == (5, 6)


def test_no_downscale_is_identity_plus_origin():
    cs = CoordSpace()
    cs.update(mon(100, 50, 1280, 720), 1280, 720)
    assert cs.to_screen(10, 10) == (110, 60)


def test_monitor_rect_picks_negative_coordinate_monitor(monkeypatch):
    import core.capture as cap
    mons = [{"left": -2560, "top": -226, "width": 4480, "height": 1440},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": -2560, "top": -226, "width": 2560, "height": 1440}]

    class FakeMss:
        monitors = mons
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(cap.mss, "mss", lambda: FakeMss())
    assert cap.monitor_rect(-100, 50) == (-2560, -226, 2560, 1440)
    assert cap.monitor_rect(10, 10) == (0, 0, 1920, 1080)
    monkeypatch.setattr(cap, "_foreground_center", lambda: (-1000, 300))
    assert cap.monitor_rect() == (-2560, -226, 2560, 1440)
