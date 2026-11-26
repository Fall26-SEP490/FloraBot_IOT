#include "device_config.h"

#include <ArduinoJson.h>
#include <array>
#include <cstring>
#include <esp_partition.h>
#include <mbedtls/sha256.h>
#include <memory>
#include <new>
#include <utility>

namespace {
constexpr char kMagic[] = "FBC1";
constexpr size_t kDigestSize = 32;
constexpr size_t kPayloadOffset = 8 + kDigestSize;
constexpr size_t kMaxPayload = 8192;
constexpr size_t kPartitionSize = 0x8000;
constexpr auto kConfigPartitionType = static_cast<esp_partition_type_t>(0x40);

bool loadString(JsonVariantConst field, std::string& output, size_t maxSize, bool allowEmpty = false) {
  const JsonString value = field.as<JsonString>();
  const size_t size = value.size();
  if (value.isNull() || (!allowEmpty && size == 0) || size > maxSize ||
      std::memchr(value.c_str(), 0, size) != nullptr) {
    return false;
  }
  output.assign(value.c_str(), size);
  return true;
}
}

bool loadDeviceConfig(DeviceConfig& config) {
  const auto* partition = esp_partition_find_first(
      kConfigPartitionType, static_cast<esp_partition_subtype_t>(0x00), "device_cfg");
  if (!partition || partition->size != kPartitionSize) return false;

  std::array<uint8_t, kPayloadOffset> header{};
  if (esp_partition_read(partition, 0, header.data(), header.size()) != ESP_OK ||
      std::memcmp(header.data(), kMagic, 4) != 0) {
    return false;
  }

  const uint32_t length = uint32_t(header[4]) | (uint32_t(header[5]) << 8) |
      (uint32_t(header[6]) << 16) | (uint32_t(header[7]) << 24);
  if (length == 0 || length > kMaxPayload) return false;

  std::unique_ptr<uint8_t[]> payload(new (std::nothrow) uint8_t[length]);
  if (!payload ||
      esp_partition_read(partition, kPayloadOffset, payload.get(), length) != ESP_OK) {
    return false;
  }

  std::array<unsigned char, kDigestSize> digest{};
  if (mbedtls_sha256(payload.get(), length, digest.data(), 0) != 0 ||
      std::memcmp(digest.data(), header.data() + 8, digest.size()) != 0) {
    return false;
  }

  JsonDocument json;
  if (deserializeJson(json, static_cast<const uint8_t*>(payload.get()), length,
                      DeserializationOption::NestingLimit(2))) {
    return false;
  }
  if (!json["version"].is<uint8_t>() || json["version"] != 1 ||
      !json["mqttPort"].is<uint16_t>() || json["mqttPort"] == 0) {
    return false;
  }

  DeviceConfig loaded;
  loaded.mqttPort = json["mqttPort"].as<uint16_t>();
  if (!loadString(json["hardwareId"], loaded.hardwareId, 64) ||
      !loadString(json["wifiSsid"], loaded.wifiSsid, 32) ||
      !loadString(json["wifiPassword"], loaded.wifiPassword, 64, true) ||
      !loadString(json["mqttHost"], loaded.mqttHost, 253) ||
      !loadString(json["mqttPassword"], loaded.mqttPassword, 256) ||
      !loadString(json["hmacKeyHex"], loaded.hmacKeyHex, 64) ||
      !loadString(json["caCertificate"], loaded.caCertificate, 4096)) {
    return false;
  }

  config = std::move(loaded);
  return true;
}
