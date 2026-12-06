# SIAGA UDARA — kode realisasi

Implementasi konsep pada laporan: node IoT tenaga surya (ESP32-S3 + PMS5003 + BME280) dengan TinyML,
server pemetaan hyper-local (IDW), indeks risiko ISPA R(t), dan peringatan terarah ke puskesmas/sekolah.

```
node (ESP32-S3)                       server (Python/FastAPI)                 pengguna
PMS5003+BME280 → QC → koreksi RH      MQTT → SQLite → snapshot node           dashboard peta
→ fitur tren → TinyML (p_naik)  ──►   → IDW → R(t) per penerima               Telegram/webhook
→ LED/buzzer + log SD (offline OK)    → aturan peringatan + histeresis ─────► puskesmas/sekolah
```

## Struktur

| Folder | Isi |
|---|---|
| `firmware/` | Proyek PlatformIO untuk node. `src/main.cpp` (siklus tidur), `src/config.h` (pin, jaringan, ambang), `src/tinyml_model.h` (dibuat `tools/train_tinyml.py`) |
| `server/` | `app/core.py` (ISPU, R(t), IDW, histeresis), `engine.py`, `db.py`, `notify.py`, `main.py` (API+MQTT), `static/index.html` (dashboard), `config.yaml`, `tests/` |
| `tools/` | `simulator.py` (uji tanpa hardware), `calibrate.py` (koefisien pers. 1), `train_tinyml.py` (latih + ekspor ke C) |

## 1. Coba dulu tanpa hardware (± 2 menit)

```bash
cd server
pip install -r requirements.txt
# aktifkan jam data untuk replay: ubah di config.yaml  ->  demo_mode: true
uvicorn app.main:app --port 8000          # terminal 1
python ../tools/simulator.py --http http://localhost:8000 --rate 0.02   # terminal 2
# buka http://localhost:8000
```
Simulator memutar 48 jam dengan satu episode asap; lihat peta, status penerima, dan riwayat peringatan.
Dengan MQTT: `docker compose up --build`, lalu `simulator.py --mqtt localhost:1883`.
Uji otomatis: `python server/tests/test_core.py && python server/tests/test_engine.py`.

## 2. Rakit & flash node

Sambungan (pin dapat diubah di `config.h`):

| Perangkat | Pin ESP32-S3 |
|---|---|
| PMS5003 TX → RX / RX ← TX | GPIO18 / GPIO17 (UART1, logika 3,3 V) |
| PMS5003 SET / catu 5 V via MOSFET | GPIO16 / GPIO15 |
| BME280 SDA / SCL | GPIO8 / GPIO9 (3,3 V) |
| microSD CS / MOSI / SCK / MISO | GPIO10 / 11 / 12 / 13 |
| LED RGB (R, G, B) / buzzer | GPIO4, 5, 6 / GPIO7 |
| Pembagi tegangan baterai 100k/100k | GPIO1 (ADC) |

1. Ubah `NODE_ID`, Wi-Fi, dan `MQTT_HOST` di `firmware/src/config.h`; daftarkan node & koordinat di `server/config.yaml`.
2. `cd firmware && pio run -t upload` (tiap node: ganti `NODE_ID`).
3. Kalibrasi: ko-lokasikan node dengan alat referensi, lalu
   `python tools/calibrate.py --node log.csv --ref ref.csv` → tempel `ALPHA/BETA/GAMMA` ke `config.h`.
4. Kumpulkan `log.csv` dari SD selama berbulan-bulan (termasuk episode asap/puncak emisi), lalu
   `python tools/train_tinyml.py --csv log.csv --out firmware/src/tinyml_model.h` dan flash ulang.
5. Notifikasi: isi `channel`/`chat_id` penerima di `server/config.yaml`; untuk Telegram set env `TELEGRAM_BOT_TOKEN`.

## Pemetaan ke laporan

F-01/02 akuisisi + QC → `main.cpp` · F-03 koreksi & tren (pers. 1, 3) → `main.cpp`, `engine.py` ·
F-04 TinyML → `train_tinyml.py` + `tinyml_model.h` · F-05 peringatan lokal → `localAlert()` ·
F-06 MQTT + log SD + antrean offline → `flushPending()` · F-07 IDW (pers. 4) → `core.idw`, `/api/map` ·
F-08 R(t), ambang penerima + histeresis (pers. 3, 6) → `core.risk_index`, `core.step_level` ·
F-09 manajemen daya → `VBAT_LOW/CRIT` di `main.cpp`.

## Yang perlu Anda ketahui (jujur)

**Status pengujian.** Server (logika, replay 48 jam), ekspor model ke C (identik dengan scikit-learn), dan
sintaks firmware (terhadap stub) sudah diuji. **Firmware belum dijalankan pada ESP32-S3 sungguhan**, dan
`main.py` (FastAPI/MQTT) belum dijalankan penuh karena paket tidak tersedia di lingkungan pengujian — ekspektasikan
penyesuaian kecil saat integrasi pertama.

**Penyimpangan dari laporan (disengaja, dapat dimatikan).**
- R(t) memakai jendela rata-rata pendek (`risk_window_h: 6`) untuk Pn dan D(t); kategori ISPU resmi tetap 24 jam.
  Uji replay menunjukkan jendela 24 jam membuat R turun dan peringatan "pulih" saat PM masih tinggi (plateau).
  Set `risk_window_h: 24` untuk mengikuti pers. (2)–(3) secara harfiah. Ini layak dibahas di laporan.
- Tn dan p_naik dihaluskan (rata-rata beberapa pembacaan) agar peringatan tidak bolak-balik.
- Model TinyML berupa pohon keputusan yang diekspor ke if-else C (laporan 3.2 mengizinkan "pohon keputusan kecil"),
  sehingga tidak butuh kuantisasi/pustaka inferensi.

**Nilai awal yang HARUS divalidasi:** koefisien koreksi (default Barkjohn untuk PurpleAir, bukan PMS5003), segmen ISPU
(verifikasi ke lampiran Permen LHK P.14/2020), bobot `w`, `d_ref_*`, `theta`, `m`, `n`, `h`, `delta`, serta teks
rekomendasi (harus ditinjau puskesmas). Model yang dikirim dilatih pada data **sintetis** — hanya bukti alur, bukan kinerja.

**Keterbatasan.**
- Riwayat 24 jam ada di RTC memory: hilang bila daya putus total (inferensi mulai lagi setelah ±3 jam).
- LoRa belum diimplementasikan (laporan menyebutnya opsional); node memakai Wi-Fi/MQTT.
- Waktu aktif sensor ±40–45 detik per siklus (pemanasan 30 s + sampling + jaringan), bukan 30 s seperti
  asumsi perhitungan daya di laporan 5.2 → rata-rata arus PMS5003 naik ±40% (10 → ±14 mA), total beban sekitar 10–15% lebih tinggi; hitung ulang anggaran surya.
- IDW tidak memodelkan arah angin; SQLite cukup untuk prototipe, bukan skala besar.
- Pada PMS5003 yang dipakai di atas ±500 µg/m³ (asap ekstrem) nilai ditandai `di atas rentang`.
