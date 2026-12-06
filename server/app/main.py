"""Server SIAGA UDARA: subscriber MQTT + REST API + dashboard.

Jalankan dari folder server/:   uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from fastapi import Body, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from .db import DB
from .engine import Engine
from .notify import Notifier

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("siaga")

with open(os.environ.get("SIAGA_CONFIG", "config.yaml"), encoding="utf-8") as fh:
    cfg = yaml.safe_load(fh)
cfg["server"]["db_path"] = os.environ.get("SIAGA_DB", cfg["server"]["db_path"])
if os.environ.get("MQTT_HOST"):
    cfg["mqtt"]["host"] = os.environ["MQTT_HOST"]

engine = Engine(cfg, DB(cfg["server"]["db_path"]), Notifier())


def start_mqtt():
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        log.warning("paho-mqtt tidak terpasang; hanya /api/ingest yang aktif")
        return
    m = cfg["mqtt"]
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)  # paho-mqtt >= 2.0
    except AttributeError:
        client = mqtt.Client()  # paho-mqtt 1.x
    if m.get("username"):
        client.username_pw_set(m["username"], m.get("password"))

    def on_connect(c, userdata, flags, rc, *extra):
        log.info("MQTT terhubung (%s), berlangganan %s", rc, m["topic"])
        c.subscribe(m["topic"])

    def on_message(c, userdata, msg):
        try:
            engine.handle_reading(json.loads(msg.payload))
        except Exception as e:
            log.warning("Pesan %s ditolak: %s", msg.topic, e)

    client.on_connect, client.on_message = on_connect, on_message
    client.connect_async(m["host"], m["port"], 60)  # otomatis menyambung ulang
    client.loop_start()


def ticker():
    """Evaluasi berkala meski tidak ada data masuk (mis. semua node mati)."""
    while True:
        time.sleep(30)
        try:
            engine.maybe_evaluate()
        except Exception:
            log.exception("evaluasi gagal")


@asynccontextmanager
async def lifespan(app):
    start_mqtt()
    threading.Thread(target=ticker, daemon=True).start()
    yield


app = FastAPI(title="SIAGA UDARA", lifespan=lifespan)


@app.get("/api/state")
def api_state():
    return engine.state()


@app.get("/api/map")
def api_map(field: str = "pm_win"):
    if field not in ("pm_win", "pm_c", "R"):
        raise HTTPException(400, "field harus pm_win, pm_c, atau R")
    return engine.grid(field)


@app.get("/api/history/{node_id}")
def api_history(node_id: str, hours: int = 48):
    if node_id not in engine.nodes:
        raise HTTPException(404, "node tidak ada")
    return engine.history(node_id, min(hours, 24 * 14))


@app.get("/api/alerts")
def api_alerts(limit: int = 30):
    return engine.db.recent_alerts(min(limit, 200))


@app.post("/api/ingest")
def api_ingest(payload: dict = Body(...)):
    """Jalur HTTP alternatif (uji/simulator): format sama dengan payload MQTT."""
    try:
        engine.handle_reading(payload)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"ok": True}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
