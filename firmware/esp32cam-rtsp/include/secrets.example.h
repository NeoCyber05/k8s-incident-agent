// Copy to secrets.h (git-ignored) and fill in. Never commit real credentials.
#pragma once

#define WIFI_SSID "ITS-LAB"
#define WIFI_PASSWORD "change-me"

#define MQTT_HOST "192.168.0.100"
#define MQTT_PORT 1883
// Broker user limited by infra/local/mosquitto/acl to CAM-LAB-02 topics + lab/lab-vdt/fault.
#define MQTT_USER "esp32-cam"
#define MQTT_PASSWORD "change-me"

// Keep equal to rtsp_host of CAM-LAB-02 in config/inventory/lab-vdt.yaml.
#define STATIC_IP 192, 168, 0, 102
#define STATIC_GATEWAY 192, 168, 0, 1
#define STATIC_SUBNET 255, 255, 255, 0
