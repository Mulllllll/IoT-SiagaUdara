#pragma once
// ===================== KONFIGURASI NODE SIAGA UDARA =====================
// Satu firmware untuk semua node: cukup ubah NODE_ID (harus terdaftar di server/config.yaml).
#define NODE_ID         "node-A"

// ---- Jaringan ----
#define WIFI_SSID       "NAMA_WIFI"
#define WIFI_PASS       "PASSWORD_WIFI"
#define MQTT_HOST       "192.168.1.10"      // IP komputer/server yang menjalankan broker
#define MQTT_PORT       1883
#define MQTT_USER       ""                  // kosongkan bila broker tanpa autentikasi
#define MQTT_PASS       ""
#define MQTT_TOPIC      "siaga/" NODE_ID "/data"
#define NTP_SERVER      "pool.ntp.org"
#define TZ_OFFSET_S     (7 * 3600)          // WIB
#define WIFI_TIMEOUT_MS 15000

// ---- Siklus kerja ----
#define CYCLE_S         300                 // 5 menit; HARUS sama dengan STEP_MIN*60 di tools/train_tinyml.py
#define PMS_WARMUP_S    30                  // pemanasan kipas/laser PMS5003 setelah bangun
#define PMS_SAMPLES     10                  // jumlah frame valid yang dirata-ratakan
#define PMS_MIN_VALID   5                   // minimal frame valid agar pembacaan dianggap sah

// ---- Riwayat & model ----
#define HIST_N          288                 // 24 jam pada 5 menit
#define MIN_HIST_INFER  37                  // 3 jam riwayat dulu sebelum inferensi (fitur dP 3 jam)

// ---- Koreksi PM2.5, pers. (1): PMc = ALPHA*PMraw + BETA*RH + GAMMA ----
// Nilai awal = Barkjohn et al. (2021) untuk PurpleAir. KALIBRASI ULANG: python tools/calibrate.py
#define ALPHA           0.524f
#define BETA           -0.0862f
#define GAMMA           5.75f

// ---- Pemeriksaan kualitas data ----
#define RH_HIGH         85.0f               // RH di atas ini -> penanda kualitas rendah
#define PM_RANGE_MAX    500.0f              // PMS5003 efektif sampai ~500 µg/m³ -> "di atas rentang"
#define STUCK_CYCLES    6                   // nilai identik berturut-turut sebanyak ini -> macet

// ---- Baterai (1S2P 18650, pembagi tegangan 100k/100k pada PIN_VBAT) ----
#define VBAT_DIV        2.0f
#define VBAT_LOW        3.55f               // di bawah ini: kirim jarang (log SD tetap tiap siklus)
#define VBAT_CRIT       3.30f               // di bawah ini: tidur panjang untuk melindungi sel
#define LOW_BAT_SEND_EVERY 3
#define CRIT_SLEEP_S    3600

// ---- Kartu SD ----
#define LOG_FILE        "/log.csv"
#define PENDING_FILE    "/pending.ndjson"   // paket yang belum terkirim (offline)
#define PENDING_TMP     "/pending.tmp"
#define PENDING_MAX_BYTES 4000000
#define MAX_FLUSH_PER_CYCLE 60

// ---- Pin ESP32-S3 DevKitC-1 (hindari GPIO 0/3/45/46 strapping, 19/20 USB, 26-37 flash/PSRAM) ----
#define PIN_PMS_RX      18                  // ESP32 RX  <- PMS5003 TX
#define PIN_PMS_TX      17                  // ESP32 TX  -> PMS5003 RX
#define PIN_PMS_SET     16                  // PMS5003 SET: HIGH = aktif, LOW = tidur
#define PIN_PMS_PWR     15                  // gerbang MOSFET catu 5 V PMS5003
#define PIN_SDA         8
#define PIN_SCL         9
#define PIN_SD_CS       10
#define PIN_SD_MOSI     11
#define PIN_SD_SCK      12
#define PIN_SD_MISO     13
#define PIN_LED_R       4                   // LED RGB common-cathode (HIGH = menyala)
#define PIN_LED_G       5
#define PIN_LED_B       6
#define PIN_BUZZER      7                   // buzzer aktif
#define PIN_VBAT        1                   // ADC1_CH0
