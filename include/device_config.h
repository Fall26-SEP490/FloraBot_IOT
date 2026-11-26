#pragma once

#include <cstdint>
#include <string>

struct DeviceConfig {
  std::string hardwareId;
  std::string wifiSsid;
  std::string wifiPassword;
  std::string mqttHost;
  uint16_t mqttPort = 0;
  std::string mqttPassword;
  std::string hmacKeyHex;
  std::string caCertificate;
};

bool loadDeviceConfig(DeviceConfig& config);
