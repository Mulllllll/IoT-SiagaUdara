// SIAGA UDARA — firmware node (ESP32-S3, Arduino framework).
// Siklus: bangun -> pemanasan PMS5003 (Wi-Fi tersambung paralel) -> baca -> QC -> koreksi RH (pers.1)
//         -> fitur tren -> inferensi TinyML -> peringatan lokal (LED/buzzer) -> log SD
//         -> kirim MQTT (atau antre di SD bila offline) -> deep sleep sampai siklus berikutnya.
#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <SPI.h>
#include <SD.h>
#include <Adafruit_BME280.h>
#include <ArduinoJson.h>
#include <time.h>
#include "driver/gpio.h"
#include "esp_sleep.h"
#include "config.h"
#include "tinyml_model.h"   // dibuat oleh tools/train_tinyml.py

// Penanda kualitas data (bitmask) — HARUS sama dengan server/app/core.py
enum : uint16_t {
  Q_RH_HIGH = 1, Q_RANGE = 2, Q_STUCK = 4, Q_SENSOR_FAIL = 8,
  Q_BME_FAIL = 16, Q_LOW_BAT = 32, Q_NO_TIME = 64, Q_WARMUP = 128
};

// ---- Keadaan yang bertahan melewati deep sleep (RTC memory; hilang bila daya putus total) ----
RTC_DATA_ATTR float    hPm[HIST_N];     // riwayat PMc
RTC_DATA_ATTR float    hPr[HIST_N];     // riwayat tekanan (hPa)
RTC_DATA_ATTR uint16_t hHead = 0, hCount = 0;
RTC_DATA_ATTR uint32_t cycleNo = 0;
RTC_DATA_ATTR float    lastRawPm = -1;
RTC_DATA_ATTR uint8_t  stuckCnt = 0;
RTC_DATA_ATTR int8_t   lastCat = -1;

WiFiClient net;
PubSubClient mqtt(net);
Adafruit_BME280 bme;
bool sdOk = false;

// ================================ ISPU (pers. 2) ================================
static const float SEG[6] = {0, 15.5f, 55.4f, 150.4f, 250.4f, 500.0f};  // verifikasi dgn Permen LHK P.14/2020
static const float ISP[6] = {0, 50, 100, 200, 300, 500};

float ispuPm25(float x) {
  if (x <= 0) return 0;
  for (int i = 0; i < 5; i++)
    if (x <= SEG[i + 1]) return (ISP[i + 1] - ISP[i]) / (SEG[i + 1] - SEG[i]) * (x - SEG[i]) + ISP[i];
  return 500;
}
int ispuCat(float i) { return i <= 50 ? 0 : i <= 100 ? 1 : i <= 200 ? 2 : i <= 300 ? 3 : 4; }

// ============================== Riwayat (ring buffer) ==============================
void histPush(float pm, float pr) {
  hPm[hHead] = pm; hPr[hHead] = pr;
  hHead = (hHead + 1) % HIST_N;
  if (hCount < HIST_N) hCount++;
}
float histBack(const float *a, int k) {          // k = 0 -> nilai terbaru
  int idx = (int)hHead - 1 - k;
  while (idx < 0) idx += HIST_N;
  return a[idx];
}
float histMean() {
  if (!hCount) return NAN;
  float s = 0;
  for (int k = 0; k < hCount; k++) s += histBack(hPm, k);
  return s / hCount;
}

// Urutan fitur HARUS sama dengan FEATURES di tools/train_tinyml.py
void buildFeatures(float *f, float pmc, float t, float rh, float pr, float hourF) {
  f[0] = pmc;
  f[1] = pmc - histBack(hPm, 2);                 // d10: 2 langkah x 5 menit
  f[2] = pmc - histBack(hPm, 6);                 // d30
  f[3] = pmc - histBack(hPm, 12);                // d60
  f[4] = histMean();                             // pm24
  f[5] = t; f[6] = rh; f[7] = pr;
  f[8] = pr - histBack(hPr, 36);                 // dp3h
  f[9]  = sinf(2 * PI * hourF / 24.0f);
  f[10] = cosf(2 * PI * hourF / 24.0f);
}

// ================================== PMS5003 ==================================
void pmsWake()  { digitalWrite(PIN_PMS_PWR, HIGH); digitalWrite(PIN_PMS_SET, HIGH); }
void pmsSleep() { digitalWrite(PIN_PMS_SET, LOW);  digitalWrite(PIN_PMS_PWR, LOW); }

bool readPmsFrame(float &pm25, uint32_t timeoutMs) {
  uint8_t buf[32];
  uint32_t t0 = millis();
  while (millis() - t0 < timeoutMs) {
    if (!Serial1.available()) { delay(2); continue; }
    if (Serial1.read() != 0x42) continue;
    uint32_t t1 = millis();
    while (!Serial1.available() && millis() - t1 < 50) delay(1);
    if (Serial1.read() != 0x4D) continue;
    buf[0] = 0x42; buf[1] = 0x4D;
    if (Serial1.readBytes(buf + 2, 30) != 30) continue;
    uint16_t sum = 0;
    for (int i = 0; i < 30; i++) sum += buf[i];
    if (sum != (uint16_t)((buf[30] << 8) | buf[31])) continue;   // checksum salah
    pm25 = (float)((buf[6] << 8) | buf[7]);                      // PM2.5 CF=1 (nilai pabrik)
    return true;
  }
  return false;
}

bool samplePms(float &pmRaw) {
  pmsWake();
  delay(PMS_WARMUP_S * 1000UL);
  while (Serial1.available()) Serial1.read();    // buang frame lama
  float sum = 0; int n = 0, tries = 0;
  while (n < PMS_SAMPLES && tries < PMS_SAMPLES + 10) {
    tries++;
    float v;
    if (!readPmsFrame(v, 2500)) continue;
    if (tries <= 2) continue;                    // abaikan 2 frame pertama setelah pemanasan
    sum += v; n++;
  }
  pmsSleep();
  if (n < PMS_MIN_VALID) return false;
  pmRaw = sum / n;
  return true;
}

// ================================== BME280 ==================================
bool readBme(float &t, float &rh, float &p) {
  if (!bme.begin(0x76) && !bme.begin(0x77)) return false;
  bme.setSampling(Adafruit_BME280::MODE_FORCED, Adafruit_BME280::SAMPLING_X1, Adafruit_BME280::SAMPLING_X1,
                  Adafruit_BME280::SAMPLING_X1, Adafruit_BME280::FILTER_OFF);
  if (!bme.takeForcedMeasurement()) return false;
  t = bme.readTemperature(); rh = bme.readHumidity(); p = bme.readPressure() / 100.0f;
  return !isnan(t) && !isnan(rh) && !isnan(p) && rh > 0;
}

float readVbat() {
  uint32_t mv = 0;
  for (int i = 0; i < 8; i++) { mv += analogReadMilliVolts(PIN_VBAT); delay(2); }
  return (mv / 8.0f) * VBAT_DIV / 1000.0f;
}

// ============================ Peringatan lokal (F-05) ============================
// Baik=hijau, Sedang=biru, Tidak Sehat=kuning, Sangat Tidak Sehat=merah, Berbahaya=magenta.
static const uint8_t LED_MASK[5] = {0b010, 0b001, 0b110, 0b100, 0b101};  // bit2=R, bit1=G, bit0=B
void ledShow(uint8_t m) {
  digitalWrite(PIN_LED_R, (m & 4) ? HIGH : LOW);
  digitalWrite(PIN_LED_G, (m & 2) ? HIGH : LOW);
  digitalWrite(PIN_LED_B, (m & 1) ? HIGH : LOW);
}
void beep(int n) {
  for (int i = 0; i < n; i++) { digitalWrite(PIN_BUZZER, HIGH); delay(120); digitalWrite(PIN_BUZZER, LOW); delay(120); }
}
void localAlert(int cat, int prevCat, float pup) {
  if (pup >= SIAGA_P_THRESHOLD && cat < 4) {       // prakiraan model: kedip warna kategori berikutnya
    for (int i = 0; i < 3; i++) { ledShow(LED_MASK[cat + 1]); delay(250); ledShow(0); delay(150); }
  }
  ledShow(LED_MASK[cat]);
  if (cat >= 2 && cat > prevCat) beep(cat - 1);    // bunyi hanya saat kategori naik
  if (cat < 2) { delay(1500); ledShow(0); }        // Baik/Sedang: indikator singkat, hemat daya
}                                                  // Tidak Sehat+: LED ditahan menyala selama tidur

// ============================== Kartu SD & antrean ==============================
bool sdAppend(const char *path, const String &line, size_t maxBytes = 0) {
  File f = SD.open(path, FILE_APPEND);
  if (!f) return false;
  if (maxBytes && f.size() > maxBytes) { f.close(); return false; }
  f.println(line); f.close();
  return true;
}

// Kirim ulang paket antrean (maks MAX_FLUSH_PER_CYCLE); sisanya ditulis kembali.
void flushPending() {
  if (!sdOk || !SD.exists(PENDING_FILE)) return;
  File in = SD.open(PENDING_FILE, FILE_READ);
  File out = SD.open(PENDING_TMP, FILE_WRITE);
  if (!in || !out) { if (in) in.close(); if (out) out.close(); return; }
  int sent = 0, remaining = 0;
  bool ok = true;
  while (in.available()) {
    String line = in.readStringUntil('\n');
    line.trim();
    if (line.length() < 5) continue;
    if (ok && sent < MAX_FLUSH_PER_CYCLE && mqtt.publish(MQTT_TOPIC, line.c_str())) {
      sent++; mqtt.loop(); delay(20);
    } else { ok = false; out.println(line); remaining++; }
  }
  in.close(); out.close();
  SD.remove(PENDING_FILE);
  if (remaining > 0) SD.rename(PENDING_TMP, PENDING_FILE); else SD.remove(PENDING_TMP);
}

// ================================== Jaringan ==================================
bool waitWifi(uint32_t ms) {
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < ms) delay(100);
  return WiFi.status() == WL_CONNECTED;
}
bool mqttConnect() {
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
  mqtt.setSocketTimeout(5);
  String cid = String("siaga-") + NODE_ID;
  if (strlen(MQTT_USER)) return mqtt.connect(cid.c_str(), MQTT_USER, MQTT_PASS);
  return mqtt.connect(cid.c_str());
}

// ================================ Deep sleep ================================
const int HOLD_PINS[] = {PIN_PMS_SET, PIN_PMS_PWR, PIN_LED_R, PIN_LED_G, PIN_LED_B, PIN_BUZZER};
void releaseHolds() {
  gpio_deep_sleep_hold_dis();
  for (int p : HOLD_PINS) gpio_hold_dis((gpio_num_t)p);
}
[[noreturn]] void goSleep(uint32_t seconds) {
  digitalWrite(PIN_BUZZER, LOW);
  pmsSleep();
  if (sdOk) SD.end();
  WiFi.disconnect(true); WiFi.mode(WIFI_OFF);
  for (int p : HOLD_PINS) gpio_hold_en((gpio_num_t)p);   // pertahankan level pin (LED peringatan, PMS mati)
  gpio_deep_sleep_hold_en();
  esp_sleep_enable_timer_wakeup((uint64_t)seconds * 1000000ULL);
  esp_deep_sleep_start();
  while (true) {}
}

// =================================== Utama ===================================
void setup() {
  uint32_t tStart = millis();
  Serial.begin(115200);
  releaseHolds();
  for (int p : HOLD_PINS) { pinMode(p, OUTPUT); }
  pmsSleep(); ledShow(0); digitalWrite(PIN_BUZZER, LOW);
  cycleNo++;

  float vbat = readVbat();
  bool hasBat = vbat > 1.0f;                       // ~0 V = tanpa baterai (uji lewat USB)
  if (hasBat && vbat < VBAT_CRIT) {                // F-09: lindungi baterai
    Serial.printf("[%s] baterai kritis %.2f V — tidur panjang\n", NODE_ID, vbat);
    goSleep(CRIT_SLEEP_S);
  }
  bool lowBat = hasBat && vbat < VBAT_LOW;
  bool wantSend = !lowBat || (cycleNo % LOW_BAT_SEND_EVERY == 0);

  Serial1.begin(9600, SERIAL_8N1, PIN_PMS_RX, PIN_PMS_TX);
  Serial1.setTimeout(200);
  Wire.begin(PIN_SDA, PIN_SCL);
  SPI.begin(PIN_SD_SCK, PIN_SD_MISO, PIN_SD_MOSI, PIN_SD_CS);
  sdOk = SD.begin(PIN_SD_CS);
  if (wantSend) { WiFi.mode(WIFI_STA); WiFi.begin(WIFI_SSID, WIFI_PASS); }  // tersambung selama pemanasan sensor

  // ---- akuisisi (F-01) ----
  float pmRaw = 0, t = NAN, rh = NAN, pr = NAN;
  bool pmOk = samplePms(pmRaw);
  bool bmeOk = readBme(t, rh, pr);

  bool online = wantSend && waitWifi(WIFI_TIMEOUT_MS);
  if (online) {
    configTime(0, 0, NTP_SERVER);
    uint32_t t0 = millis();
    while (time(nullptr) < 1700000000 && millis() - t0 < 5000) delay(100);
  }
  time_t now = time(nullptr);
  bool timeOk = now > 1700000000;
  float hourF = timeOk ? (float)((now + TZ_OFFSET_S) % 86400) / 3600.0f : 12.0f;

  // ---- pemeriksaan kualitas data (F-02) ----
  uint16_t q = 0;
  if (!pmOk) q |= Q_SENSOR_FAIL;
  if (!bmeOk) q |= Q_BME_FAIL;
  if (bmeOk && rh > RH_HIGH) q |= Q_RH_HIGH;
  if (pmOk && pmRaw >= PM_RANGE_MAX) q |= Q_RANGE;
  if (pmOk) {
    if (pmRaw >= 1.0f && fabsf(pmRaw - lastRawPm) < 1e-3f) { if (stuckCnt < 255) stuckCnt++; } else stuckCnt = 0;
    lastRawPm = pmRaw;
    if (stuckCnt >= STUCK_CYCLES) q |= Q_STUCK;
  }
  if (lowBat) q |= Q_LOW_BAT;
  if (!timeOk) q |= Q_NO_TIME;

  // ---- koreksi, fitur, prediksi (F-03, F-04) ----
  float pmc = NAN, pup = 0, pm24 = NAN;
  int cat = -1;
  if (pmOk) {
    pmc = fmaxf(0.0f, ALPHA * pmRaw + BETA * (bmeOk ? rh : 60.0f) + GAMMA);   // pers. (1)
    if (!(q & Q_STUCK)) {
      float prUse = bmeOk ? pr : (hCount ? histBack(hPr, 0) : 1013.0f);
      histPush(pmc, prUse);
      pm24 = histMean();
      cat = ispuCat(ispuPm25(pm24));
      if (hCount >= MIN_HIST_INFER && bmeOk) {
        float f[SIAGA_N_FEATURES];
        buildFeatures(f, pmc, t, rh, pr, hourF);
        pup = siaga_tinyml_predict(f);
      } else {
        q |= Q_WARMUP;
      }
    }
  }

  // ---- peringatan lokal (F-05): tidak bergantung internet ----
  if (cat >= 0) { localAlert(cat, lastCat, pup); lastCat = cat; }

  // ---- paket data ----
  JsonDocument d;
  d["id"] = NODE_ID;
  d["ts"] = (uint32_t)(timeOk ? now : 0);
  if (pmOk) { d["pm_raw"] = roundf(pmRaw * 10) / 10; d["pm_c"] = roundf(pmc * 10) / 10; }
  if (bmeOk) { d["t"] = roundf(t * 10) / 10; d["rh"] = roundf(rh * 10) / 10; d["p"] = roundf(pr * 10) / 10; }
  if (hasBat) d["vbat"] = roundf(vbat * 100) / 100;
  d["p_up"] = roundf(pup * 1000) / 1000;
  d["q"] = q;
  String payload;
  serializeJson(d, payload);

  // ---- log SD (F-06) ----
  if (sdOk) {
    if (!SD.exists(LOG_FILE)) sdAppend(LOG_FILE, "ts,pm_raw,pm_c,t,rh,p,vbat,p_up,q");
    char line[128];
    snprintf(line, sizeof(line), "%lu,%.1f,%.1f,%.1f,%.1f,%.1f,%.2f,%.3f,%u",
             (unsigned long)(timeOk ? now : 0), pmOk ? pmRaw : NAN, pmOk ? pmc : NAN,
             bmeOk ? t : NAN, bmeOk ? rh : NAN, bmeOk ? pr : NAN, vbat, pup, q);
    sdAppend(LOG_FILE, String(line));
  }

  // ---- kirim, atau antre bila offline (F-06) ----
  bool sent = false;
  if (online && mqttConnect()) {
    flushPending();
    sent = mqtt.publish(MQTT_TOPIC, payload.c_str());
    mqtt.loop(); delay(50);
    mqtt.disconnect();
  }
  if (!sent && sdOk) sdAppend(PENDING_FILE, payload, PENDING_MAX_BYTES);

  Serial.printf("[%s] #%lu PMraw=%.1f PMc=%.1f RH=%.0f ISPUcat=%d p_up=%.2f q=%u vbat=%.2f %s\n", NODE_ID,
                (unsigned long)cycleNo, pmRaw, pmc, rh, cat, pup, q, vbat, sent ? "terkirim" : "ANTRE");

  // tidur sampai siklus berikutnya; jaga ritme CYCLE_S
  uint32_t elapsed = (millis() - tStart) / 1000;
  goSleep(elapsed + 10 < CYCLE_S ? CYCLE_S - elapsed : 10);
}

void loop() {}
