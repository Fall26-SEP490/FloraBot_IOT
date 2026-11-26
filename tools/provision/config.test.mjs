import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createHash } from 'node:crypto';
import {
  configurationImage, configAddress, configSize, firmwareFiles, journalStart, parseConfigHeader, validateConfig,
} from './config.mjs';

const sample = {
  hardwareId: 'TEST_ESP32-1', wifiSsid: 'Phòng thử', wifiPassword: '',
  mqttHost: 'broker.test', mqttPort: '8883', mqttPassword: 'synthetic!',
  hmacKeyHex: '01'.repeat(32),
  caCertificate: '-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----',
};

test('configuration image matches the firmware header and ends in erased bytes', async () => {
  const image = await configurationImage(sample);
  assert.equal(image.length, configSize);
  assert.equal(Buffer.from(image.slice(0, 4)).toString(), 'FBC1');
  const size = new DataView(image.buffer).getUint32(4, true);
  const payload = image.slice(40, 40 + size);
  assert.equal(JSON.parse(Buffer.from(payload)).wifiSsid, sample.wifiSsid);
  assert.deepEqual(JSON.parse(Buffer.from(payload)), validateConfig(sample));
  assert.deepEqual(Buffer.from(image.slice(8, 40)), createHash('sha256').update(payload).digest());
  assert.ok(image.slice(40 + size).every((byte) => byte === 0xff));
});

test('rejects invalid IDs, out-of-range ports, wrong signing keys and oversized UTF-8 SSIDs', () => {
  for (const fields of [
    { hardwareId: 'kiosk/test' }, { mqttPort: '65536' }, { hmacKeyHex: 'test' },
    { wifiSsid: 'é'.repeat(17) }, { wifiPassword: '\0' }, { caCertificate: 'test' },
  ]) {
    assert.throws(() => validateConfig({ ...sample, ...fields }));
  }
});

test('reads only the device fields from the BE-generated C++ header without executing it', () => {
  const text = [
    'inline constexpr char hardwareId[] = "TEST_ESP32-1";',
    'inline constexpr char wifiSsid[] = "do-not-import";',
    'inline constexpr char mqttHost[] = "broker.test";',
    'inline constexpr uint16_t mqttPort = 8883;',
    'inline constexpr char mqttPassword[] = "secret\\042comma,\\134done";',
    'inline constexpr char hmacKeyHex[] = "' + sample.hmacKeyHex + '";',
    'inline constexpr char caCertificate[] = "-----BEGIN CERTIFICATE-----\\012TEST\\012-----END CERTIFICATE-----";',
  ].join('\n') + '\n';
  const parsed = parseConfigHeader(text);
  assert.equal(parsed.hardwareId, sample.hardwareId);
  assert.equal(parsed.mqttPassword, 'secret"comma,\\done');
  assert.equal(parsed.caCertificate, sample.caCertificate);
  assert.equal(parsed.mqttPort, '8883');
  assert.equal(Object.hasOwn(parsed, 'wifiSsid'), false);
  assert.throws(() => parseConfigHeader(text + text));
});

test('firmware and runtime config write ranges exclude the durable journal', () => {
  assert.ok(firmwareFiles.every((file) => file.limit <= journalStart));
  assert.equal(configAddress, journalStart + 0x20000);
  assert.equal(configAddress + configSize, 0x338000);
});
