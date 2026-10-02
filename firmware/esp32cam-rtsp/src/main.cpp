// ESP32-CAM (AI-Thinker) as CAM-LAB-02: RTSP (MJPEG) on :8554/mjpeg/1 + MQTT.
//
// Demo fault "hang" (plan §6 S1): the RTSP server is closed while Wi-Fi and
// MQTT stay up, like a firmware whose video pipeline died. The gateway then
// sees TCP 8554 refused + MQTT online (host alive) -> the agent proposes a
// PoE reset -> the cabinet relay cuts power -> this board reboots healthy.
// The fault lives in RAM only, so a power cycle is the real fix.
//
// Fault triggers: MQTT lab/lab-vdt/fault {"target":"CAM-LAB-02","fault":"hang"}
// (scripts/lab_fault.py) or a push button between GPIO13 and GND. GPIO0 (the
// "BOOT" button on the MB board) is the camera XCLK on AI-Thinker and cannot
// be used once the camera runs.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <WiFi.h>

#include "CRtspSession.h"
#include "OV2640.h"
#include "OV2640Streamer.h"
#include "secrets.h"

static const char *NODE = "CAM-LAB-02";
static const char *TOPIC_TELEMETRY = "its/lab-vdt/CAM-LAB-02/telemetry";
static const char *TOPIC_STATUS = "its/lab-vdt/CAM-LAB-02/status";
static const char *TOPIC_FAULT = "lab/lab-vdt/fault";
static const int RTSP_PORT = 8554;
static const int PIN_HANG_BUTTON = 13;
static const unsigned long TELEMETRY_PERIOD_MS = 2000;
static const unsigned long FRAME_PERIOD_MS = 100;  // ~10 fps

OV2640 cam;
WiFiServer rtspServer(RTSP_PORT);
WiFiClient rtspClient;
CStreamer *streamer = nullptr;
CRtspSession *session = nullptr;

WiFiClient mqttNet;
PubSubClient mqtt(mqttNet);

bool hung = false;
bool cameraOk = false;
unsigned long lastFrame = 0;
unsigned long lastTelemetry = 0;
unsigned long lastMqttAttempt = 0;
unsigned long mqttBackoffMs = 1000;
uint32_t framesSinceTelemetry = 0;

void closeSession() {
  if (session != nullptr) {
    delete session;
    session = nullptr;
  }
  if (streamer != nullptr) {
    delete streamer;
    streamer = nullptr;
  }
  rtspClient.stop();
}

void enterHang(const char *reason) {
  if (hung) return;
  hung = true;
  closeSession();
  rtspServer.end();  // port 8554 now refuses connections: host alive, stream dead
  Serial.printf("HANG: RTSP stopped (%s); only a power cycle recovers\n", reason);
}

void leaveHang() {  // rehearsal helper ("recover"); the real fix is the relay power cycle
  if (!hung) return;
  hung = false;
  rtspServer.begin();
  Serial.println("RTSP server restarted (recover)");
}

void onMessage(char *topic, byte *payload, unsigned int length) {
  if (strcmp(topic, TOPIC_FAULT) != 0) return;
  JsonDocument doc;
  if (deserializeJson(doc, payload, length)) return;
  if (strcmp(doc["target"] | "", NODE) != 0) return;
  const char *fault = doc["fault"] | "";
  if (strcmp(fault, "hang") == 0) enterHang("mqtt fault");
  if (strcmp(fault, "recover") == 0) leaveHang();
}

void ensureMqtt() {
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  unsigned long now = millis();
  if (now - lastMqttAttempt < mqttBackoffMs) return;
  lastMqttAttempt = now;
  if (mqtt.connect("esp32-CAM-LAB-02", MQTT_USER, MQTT_PASSWORD, TOPIC_STATUS, 1, true, "offline")) {
    mqtt.publish(TOPIC_STATUS, "online", true);
    mqtt.subscribe(TOPIC_FAULT, 1);
    mqttBackoffMs = 1000;
  } else {
    mqttBackoffMs = min(mqttBackoffMs * 2, 30000UL);
  }
}

void publishTelemetry() {
  float seconds = (millis() - lastTelemetry) / 1000.0f;
  JsonDocument doc;
  doc["ts"] = (uint32_t)(millis() / 1000);
  doc["stream_ok"] = cameraOk && !hung;
  doc["fps"] = seconds > 0 ? roundf(framesSinceTelemetry / seconds * 10) / 10 : 0;
  doc["rssi"] = WiFi.RSSI();
  doc["heap_free"] = ESP.getFreeHeap();
  doc["rtsp_client"] = session != nullptr;
  char buffer[256];
  size_t n = serializeJson(doc, buffer, sizeof(buffer));
  mqtt.publish(TOPIC_TELEMETRY, (const uint8_t *)buffer, n, false);
  framesSinceTelemetry = 0;
}

void serveRtsp() {
  if (hung || !cameraOk) return;
  if (session != nullptr) {
    session->handleRequests(0);  // non-blocking
    unsigned long now = millis();
    if (now - lastFrame >= FRAME_PERIOD_MS) {
      session->broadcastCurrentFrame(now);
      lastFrame = now;
      framesSinceTelemetry++;
    }
    if (session->m_stopped) closeSession();
    return;
  }
  rtspClient = rtspServer.accept();
  if (rtspClient) {
    streamer = new OV2640Streamer(&rtspClient, cam);
    session = new CRtspSession(&rtspClient, streamer);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_HANG_BUTTON, INPUT_PULLUP);

  cameraOk = cam.init(esp32cam_aithinker_config) == ESP_OK;
  if (!cameraOk) Serial.println("camera init failed");

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);  // modem sleep adds seconds of RTSP latency
  WiFi.setAutoReconnect(true);
#ifdef STATIC_IP
  WiFi.config(IPAddress(STATIC_IP), IPAddress(STATIC_GATEWAY), IPAddress(STATIC_SUBNET));
#endif
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  while (WiFi.status() != WL_CONNECTED && millis() < 20000) delay(200);
  Serial.printf("rtsp://%s:%d/mjpeg/1\n", WiFi.localIP().toString().c_str(), RTSP_PORT);

  rtspServer.begin();
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMessage);
  mqtt.setKeepAlive(10);
  lastTelemetry = millis();
}

void loop() {
  if (digitalRead(PIN_HANG_BUTTON) == LOW) enterHang("button");
  ensureMqtt();
  mqtt.loop();
  serveRtsp();
  if (millis() - lastTelemetry >= TELEMETRY_PERIOD_MS) {
    if (mqtt.connected()) publishTelemetry();
    lastTelemetry = millis();
  }
}
