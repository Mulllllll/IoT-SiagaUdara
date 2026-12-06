"""Pengiriman notifikasi ke penerima (puskesmas/sekolah).

Kanal per penerima (di config.yaml):
  console  — hanya dicetak ke log (default, aman untuk uji coba)
  telegram — butuh env TELEGRAM_BOT_TOKEN dan `chat_id` penerima
  webhook  — POST JSON {"to", "message"} ke `webhook_url` (mis. gateway WhatsApp/SMS pilihan Anda)
"""
import json
import logging
import os
import urllib.request

log = logging.getLogger("siaga.notify")


class Notifier:
    def send(self, rec, text):
        """Return (berhasil, kanal)."""
        ch = rec.get("channel", "console")
        log.info("[NOTIFIKASI via %s -> %s]\n%s", ch, rec.get("name"), text)
        try:
            if ch == "telegram":
                token = os.environ.get("TELEGRAM_BOT_TOKEN")
                if not token:
                    raise RuntimeError("env TELEGRAM_BOT_TOKEN belum diatur")
                self._post(f"https://api.telegram.org/bot{token}/sendMessage",
                           {"chat_id": rec["chat_id"], "text": text})
            elif ch == "webhook":
                self._post(rec["webhook_url"], {"to": rec.get("to"), "message": text})
            elif ch != "console":
                raise ValueError(f"kanal tidak dikenal: {ch}")
            return True, ch
        except Exception as e:  # jangan sampai kegagalan kirim menghentikan server
            log.warning("Gagal mengirim notifikasi ke %s: %s", rec.get("name"), e)
            return False, ch

    @staticmethod
    def _post(url, body):
        req = urllib.request.Request(
            url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
