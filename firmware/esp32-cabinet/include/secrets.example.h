// Copy to secrets.h (git-ignored) and fill in. Never commit real credentials.
#pragma once

#define WIFI_SSID "ITS-LAB"
#define WIFI_PASSWORD "change-me"

// Laptop running Mosquitto (compose profile "field"), reachable on the ITS-LAB network.
#define MQTT_HOST "192.168.0.100"
#define MQTT_PORT 1883
// Broker user limited by infra/local/mosquitto/acl to CB-LAB-01 and TSC-LAB-01 topics.
#define MQTT_USER "esp32-cab"
#define MQTT_PASSWORD "change-me"

// Optional static IP (outside the router's DHCP pool). Leave STATIC_IP undefined for DHCP.
// #define STATIC_IP 192, 168, 0, 110
// #define STATIC_GATEWAY 192, 168, 0, 1
// #define STATIC_SUBNET 255, 255, 255, 0
