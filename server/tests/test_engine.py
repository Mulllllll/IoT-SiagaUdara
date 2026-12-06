"""Uji integrasi: replay simulator 48 jam ke Engine (tanpa MQTT/HTTP). Jalankan: python tests/test_engine.py"""
import pathlib
import sys
import tempfile

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "tools")]
from app.db import DB  # noqa: E402
from app.engine import Engine  # noqa: E402
import simulator  # noqa: E402


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send(self, rec, text):
        self.sent.append((rec["id"], text))
        return True, "console"


def run(verbose=False):
    cfg = yaml.safe_load(open(ROOT / "server" / "config.yaml", encoding="utf-8"))
    cfg["demo_mode"] = True
    notifier = FakeNotifier()
    eng = Engine(cfg, DB(tempfile.mktemp(suffix=".db")), notifier)
    for p in simulator.generate(hours=48, seed=1, episode_start=20):
        eng.handle_reading(p)
    alerts = list(reversed(eng.db.recent_alerts(200)))
    if verbose:
        t0 = alerts[0]["ts"] if alerts else 0
        for a in alerts:
            print(f"+{(a['ts'] - eng.db.latest_reading('node-B')['ts'])/3600:6.1f} j  {a['rec_id']:7} "
                  f"{a['kind']:6} -> {a['level_name']:8} cat={a['category']} PM={a['pm']:.0f} R={a['r']}")
    return eng, notifier, alerts


def test_replay_alerts_rise_and_clear():
    eng, notifier, alerts = run()
    kinds = {a["kind"] for a in alerts}
    assert "naik" in kinds, "episode asap harus memicu peringatan"
    assert "pulih" in kinds, "peringatan harus pulih setelah episode"
    first = {}
    for a in alerts:
        if a["kind"] == "naik":
            first.setdefault(a["rec_id"], a)
    # penerima yang lebih peka (δ lebih besar) tidak boleh diperingatkan lebih lambat dari yang kurang peka
    assert first["sd-1"]["ts"] <= first["pusk-1"]["ts"] + 1
    assert all(" ug/m3" in t and "Rekomendasi" in t for _, t in notifier.sent)
    st = eng.state()
    assert len(st["nodes"]) == 3 and all(n["online"] for n in st["nodes"])
    g = eng.grid("pm_win")
    assert len(g["cells"]) > 100


def test_unknown_node_rejected():
    eng, _, _ = run()
    try:
        eng.handle_reading({"id": "node-Z", "ts": 1.8e9})
        raise AssertionError("harus ditolak")
    except ValueError:
        pass


if __name__ == "__main__":
    run(verbose=True)
    test_replay_alerts_rise_and_clear()
    test_unknown_node_rejected()
    print("ok engine")
