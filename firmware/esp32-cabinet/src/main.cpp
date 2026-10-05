// ESP32 cabinet monitor CB-LAB-01.
//
// Powered from the "UPS" (power bank), so it keeps reporting when the 12V
// mains rail drops. Publishes cabinet telemetry, bridges the STM32 traffic
// signal controller (UART -> MQTT) and executes relay power cycles requested
// by the field gateway. Topic/payload contract: plan §4.2.
//
// Relays are wired normally-closed (NC): a reboot of this board never cuts the
// cameras' power; energising a relay opens the circuit for duration_s.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <esp_task_wdt.h>

#include "secrets.h"

// ---- identity / topics -----------------------------------------------------
static const char *SITE = "lab-vdt";
static const char *NODE = "CB-LAB-01";
static const char *TSC_NODE = "TSC-LAB-01";
static const char *TOPIC_TELEMETRY = "its/lab-vdt/CB-LAB-01/telemetry";
static const char *TOPIC_STATUS = "its/lab-vdt/CB-LAB-01/status";
static const char *TOPIC_CMD = "its/lab-vdt/CB-LAB-01/cmd";
static const char *TOPIC_ACK = "its/lab-vdt/CB-LAB-01/cmd/ack";
static const char *TOPIC_TSC_TELEMETRY = "its/lab-vdt/TSC-LAB-01/telemetry";

// ---- pins (plan §3.3) ------------------------------------------------------
static const int PIN_MAINS_ADC = 34;   // 47k/10k divider from the 12V rail (ADC1: works with Wi-Fi)
static const int PIN_DHT = 4;
static const int PIN_FAN_TACH = 35;    // input-only, external 10k pull-up to 3V3
static const int PIN_FAN_MOSFET = 25;  // IRF520 SIG
static const int PIN_RELAY[3] = {-1, 26, 27};  // index = relay number; module inputs are active-LOW
static const int PIN_TSC_RX = 16;      // from DISC1 UART5 TX (PC12)
static const int PIN_TSC_TX = 17;      // to DISC1 UART5 RX (PD2)

// ---- tuning ----------------------------------------------------------------
static const float DIVIDER_RATIO = (47.0f + 10.0f) / 10.0f;
static const float MAINS_OK_VOLTS = 10.5f;
static const float FAN_ON_C = 40.0f;
static const float FAN_OFF_C = 37.0f;
static const float UPS_CAPACITY_S = 30.0f * 60.0f;  // keep equal to ups_capacity_min in the topology
static const unsigned long TELEMETRY_PERIOD_MS = 2000;
static const int WDT_TIMEOUT_S = 15;

DHT dht(PIN_DHT, DHT22);
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

volatile uint32_t tachPulses = 0;
void IRAM_ATTR onTachPulse() { tachPulses++; }

struct RelayCycle {
  bool active = false;
  unsigned long endsAt = 0;
  char commandId[48] = {0};
};
RelayCycle cycles[3];

// Recently executed command ids: QoS 1 may redeliver, a repeat must not cycle twice.
static const int SEEN_SIZE = 8;
char seenIds[SEEN_SIZE][48];
int seenNext = 0;

float upsRatio = 1.0f;
float lastTemperature = NAN;
float lastHumidity = NAN;
bool fanOn = false;
unsigned long lastTelemetry = 0;
unsigned long lastTach = 0;
float fanRpm = 0;
uint32_t seq = 0;

String tscLine;
unsigned long lastTscAt = 0;
unsigned long lastMqttAttempt = 0;
unsigned long mqttBackoffMs = 1000;

// ---- helpers -----------------------------------------------------------------

void setRelayOpen(int relay, bool open) {
  // NC contact: energising the coil (LOW on an active-LOW module) opens the circuit.
  digitalWrite(PIN_RELAY[relay], open ? LOW : HIGH);
}

bool seen(const char *id) {
  for (int i = 0; i < SEEN_SIZE; i++) {
    if (strncmp(seenIds[i], id, sizeof(seenIds[i])) == 0) return true;
  }
  return false;
}

void remember(const char *id) {
  strlcpy(seenIds[seenNext], id, sizeof(seenIds[seenNext]));
  seenNext = (seenNext + 1) % SEEN_SIZE;
}

void ack(const char *commandId, const char *status, const char *detail) {
  JsonDocument doc;
  doc["command_id"] = commandId;
  doc["status"] = status;
  doc["detail"] = detail;
  char buffer[256];
  size_t n = serializeJson(doc, buffer, sizeof(buffer));
  mqtt.publish(TOPIC_ACK, (const uint8_t *)buffer, n, false);
}

float readMainsVolts() {
  uint32_t millivolts = 0;
  for (int i = 0; i < 8; i++) millivolts += analogReadMilliVolts(PIN_MAINS_ADC);
  return (millivolts / 8.0f) / 1000.0f * DIVIDER_RATIO;
}

// ---- MQTT ----------------------------------------------------------------------

void onCommand(char *topic, byte *payload, unsigned int length) {
  if (strcmp(topic, TOPIC_CMD) != 0) return;
  JsonDocument doc;
  if (deserializeJson(doc, payload, length)) return;
  const char *commandId = doc["command_id"] | "";
  if (strlen(commandId) == 0 || strlen(commandId) >= 48) return;

  if (seen(commandId)) {  // redelivery: report the original outcome again, do not act twice
    ack(commandId, "done", "duplicate command_id ignored");
    return;
  }
  const char *action = doc["action"] | "";
  int relay = doc["relay"] | 0;
  int duration = doc["duration_s"] | 0;
  // Allowlist: anything else is rejected, never interpreted.
  if (strcmp(action, "power_cycle") != 0) return ack(commandId, "rejected", "unsupported action");
  if (relay < 1 || relay > 2) return ack(commandId, "rejected", "relay must be 1 or 2");
  if (duration < 3 || duration > 10) return ack(commandId, "rejected", "duration_s must be 3..10");
  if (cycles[relay].active) return ack(commandId, "rejected", "relay already cycling");

  remember(commandId);
  cycles[relay].active = true;
  cycles[relay].endsAt = millis() + (unsigned long)duration * 1000UL;
  strlcpy(cycles[relay].commandId, commandId, sizeof(cycles[relay].commandId));
  setRelayOpen(relay, true);
  Serial.printf("power_cycle relay %d for %ds (%s)\n", relay, duration, commandId);
}

void ensureMqtt() {
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  unsigned long now = millis();
  if (now - lastMqttAttempt < mqttBackoffMs) return;
  lastMqttAttempt = now;
  String clientId = String("esp32-") + NODE;
  // LWT: the broker publishes retained "offline" if this node vanishes.
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASSWORD, TOPIC_STATUS, 1, true, "offline")) {
    mqtt.publish(TOPIC_STATUS, "online", true);
    mqtt.subscribe(TOPIC_CMD, 1);
    mqttBackoffMs = 1000;
    Serial.println("MQTT connected");
  } else {
    mqttBackoffMs = min(mqttBackoffMs * 2, 30000UL);
    Serial.printf("MQTT connect failed rc=%d, retry in %lums\n", mqtt.state(), mqttBackoffMs);
  }
}

// ---- periodic work ---------------------------------------------------------------

void finishCycles() {
  for (int relay = 1; relay <= 2; relay++) {
    RelayCycle &cycle = cycles[relay];
    if (cycle.active && (long)(millis() - cycle.endsAt) >= 0) {
      setRelayOpen(relay, false);
      cycle.active = false;
      ack(cycle.commandId, "done", "power restored");
    }
  }
}

void updateFanAndUps(float dtSeconds, bool mainsOk) {
  if (!isnan(lastTemperature)) {
    if (!fanOn && lastTemperature > FAN_ON_C) fanOn = true;
    if (fanOn && lastTemperature < FAN_OFF_C) fanOn = false;
  }
  // The fan sits on the mains rail: without mains it cannot spin whatever we ask.
  digitalWrite(PIN_FAN_MOSFET, fanOn ? HIGH : LOW);
  if (mainsOk) {
    upsRatio = min(1.0f, upsRatio + dtSeconds / (UPS_CAPACITY_S * 4.0f));  // slow recharge
  } else {
    upsRatio = max(0.0f, upsRatio - dtSeconds / UPS_CAPACITY_S);
  }
}

void publishTelemetry() {
  unsigned long now = millis();
  float dt = (now - lastTach) / 1000.0f;
  noInterrupts();
  uint32_t pulses = tachPulses;
  tachPulses = 0;
  interrupts();
  fanRpm = dt > 0 ? (pulses / 2.0f) * 60.0f / dt : 0;  // 2 pulses per revolution
  lastTach = now;

  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (!isnan(t)) lastTemperature = t;
  if (!isnan(h)) lastHumidity = h;

  float mainsV = readMainsVolts();
  bool mainsOk = mainsV > MAINS_OK_VOLTS;
  updateFanAndUps(dt, mainsOk);

  JsonDocument doc;
  doc["ts"] = (uint32_t)(now / 1000);
  doc["seq"] = ++seq;
  doc["mains_v"] = roundf(mainsV * 10) / 10;
  doc["power_supply_ok"] = mainsOk;
  if (!isnan(lastTemperature)) doc["temperature_c"] = roundf(lastTemperature * 10) / 10;
  if (!isnan(lastHumidity)) doc["humidity_pct"] = roundf(lastHumidity);
  doc["fan_rpm"] = roundf(fanRpm);
  doc["fan_on"] = fanOn;
  doc["ups_battery_ratio"] = roundf(upsRatio * 1000) / 1000;
  JsonObject relays = doc["relays"].to<JsonObject>();
  relays["1"] = cycles[1].active ? "open" : "closed";
  relays["2"] = cycles[2].active ? "open" : "closed";
  doc["rssi"] = WiFi.RSSI();

  char buffer[512];
  size_t n = serializeJson(doc, buffer, sizeof(buffer));
  mqtt.publish(TOPIC_TELEMETRY, (const uint8_t *)buffer, n, false);
}

// STM32 sends one JSON object per line at 1 Hz; forward it with the UART age.
void bridgeTsc() {
  while (Serial2.available()) {
    char c = (char)Serial2.read();
    if (c == '\n') {
      JsonDocument doc;
      if (!deserializeJson(doc, tscLine)) {
        lastTscAt = millis();
        doc["uart_age_ms"] = 0;
        char buffer[256];
        size_t n = serializeJson(doc, buffer, sizeof(buffer));
        if (mqtt.connected()) mqtt.publish(TOPIC_TSC_TELEMETRY, (const uint8_t *)buffer, n, false);
      }
      tscLine = "";
    } else if (c != '\r' && tscLine.length() < 240) {
      tscLine += c;
    }
  }
  // Only received lines are forwarded: when the STM32 goes silent ("Treo"), nothing is published
  // and the gateway's 5s freshness check marks TSC-LAB-01 down.
}

// ---- Arduino ------------------------------------------------------------------------

void setup() {
  // Relays first so the NC contacts stay closed (cameras powered) during boot.
  for (int relay = 1; relay <= 2; relay++) {
    pinMode(PIN_RELAY[relay], OUTPUT);
    setRelayOpen(relay, false);
  }
  pinMode(PIN_FAN_MOSFET, OUTPUT);
  digitalWrite(PIN_FAN_MOSFET, LOW);
  pinMode(PIN_FAN_TACH, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_FAN_TACH), onTachPulse, FALLING);
  analogSetPinAttenuation(PIN_MAINS_ADC, ADC_11db);

  Serial.begin(115200);
  Serial2.begin(115200, SERIAL_8N1, PIN_TSC_RX, PIN_TSC_TX);
  dht.begin();
  memset(seenIds, 0, sizeof(seenIds));

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
#ifdef STATIC_IP
  WiFi.config(IPAddress(STATIC_IP), IPAddress(STATIC_GATEWAY), IPAddress(STATIC_SUBNET));
#endif
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(768);
  mqtt.setCallback(onCommand);
  mqtt.setKeepAlive(10);  // LWT fires ~15s after a silent loss

  esp_task_wdt_init(WDT_TIMEOUT_S, true);
  esp_task_wdt_add(NULL);
  lastTach = millis();
  Serial.printf("%s cabinet monitor for site %s (TSC bridge %s)\n", NODE, SITE, TSC_NODE);
}

void loop() {
  esp_task_wdt_reset();
  ensureMqtt();
  mqtt.loop();
  bridgeTsc();
  finishCycles();
  if (millis() - lastTelemetry >= TELEMETRY_PERIOD_MS) {
    lastTelemetry = millis();
    if (mqtt.connected()) publishTelemetry();
  }
}
