"""Uji logika murni.  Jalankan:  python tests/test_core.py   (atau pytest)"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app import core  # noqa: E402


def test_ispu_breakpoints():
    for x, i in [(0, 0), (15.5, 50), (55.4, 100), (150.4, 200), (250.4, 300)]:
        assert abs(core.ispu_pm25(x) - i) < 1e-9
    assert core.ispu_pm25(900) == 500.0 and core.ispu_pm25(None) is None


def test_category():
    assert [core.category_index(v) for v in (10, 50, 51, 100, 150, 250, 301)] == [0, 0, 1, 1, 2, 3, 4]


def test_idw():
    pts = [(0.0, 0.0, 10.0), (0.0, 0.1, 30.0)]
    assert core.idw(pts, 0.0, 0.0) == 10.0                       # tepat di node
    assert abs(core.idw(pts, 0.0, 0.05) - 20.0) < 1e-6           # titik tengah
    assert core.idw(pts, 5.0, 5.0, max_km=15) is None            # di luar radius


def test_risk_bounds():
    r, parts = core.risk_index(500, 999, 999, 5, [0.4, 0.2, 0.2, 0.2], 40, 6)
    assert abs(r - 1.0) < 1e-9 and all(0 <= v <= 1 for v in parts.values())
    assert core.risk_index(None, -5, 0, None, [1, 1, 1, 1], 40, 6)[0] == 0.0


def test_step_level_hysteresis():
    th, lvl, up, down = [0.3, 0.5, 0.7], 0, 0, 0
    lvl, up, down, ch = core.step_level(lvl, up, down, 0.55, th, 0, 2, 3, 0.05)
    assert (lvl, ch) == (0, False)                               # baru 1 evaluasi
    lvl, up, down, ch = core.step_level(lvl, up, down, 0.55, th, 0, 2, 3, 0.05)
    assert (lvl, ch) == (2, True)                                # m=2 terpenuhi
    for r in (0.48, 0.48):                                       # di dalam pita histeresis
        lvl, up, down, ch = core.step_level(lvl, up, down, r, th, 0, 2, 3, 0.05)
        assert (lvl, ch) == (2, False)
    for _ in range(3):                                           # di bawah θ−h selama n=3
        lvl, up, down, ch = core.step_level(lvl, up, down, 0.40, th, 0, 2, 3, 0.05)
    assert (lvl, ch) == (1, True)


def test_vulnerable_recipient_more_sensitive():
    th = [0.3, 0.5, 0.7]
    a = core.step_level(0, 0, 0, 0.27, th, 0.0, 1, 1, 0.05)[0]
    b = core.step_level(0, 0, 0, 0.27, th, 0.1, 1, 1, 0.05)[0]
    assert (a, b) == (0, 1)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
