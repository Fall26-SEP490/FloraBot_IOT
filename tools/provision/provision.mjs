import { ESPLoader, Transport } from './esptool.js';
import { parseConfigHeader, validateConfig } from './config.mjs';
import { flashEsp32 } from './flash.mjs';

const form = document.querySelector('#provision');
const status = document.querySelector('#status');
const fields = document.querySelector('#fields');
const progress = document.querySelector('#progress');

const supported = 'serial' in navigator && window.isSecureContext;
if (!supported) {
  status.textContent = 'Mở trang này bằng Chrome hoặc Edge trên máy tính qua localhost hoặc HTTPS.';
}

const headerFile = document.querySelector('#config-header');
headerFile.addEventListener('change', async () => {
  const file = headerFile.files[0];
  if (!file) return;
  try {
    if (file.size > 16 * 1024) throw new Error('File cấu hình vượt 16 KB.');
    const values = parseConfigHeader(await file.text());
    for (const [name, value] of Object.entries(values)) form.elements.namedItem(name).value = value;
    status.textContent = 'Đã đọc cấu hình thiết bị. Nhập Wi-Fi tại máy này.';
  } catch (error) {
    status.textContent = error.message;
  } finally {
    headerFile.value = '';
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (fields.disabled) return;
  const input = Object.fromEntries(new FormData(form));
  fields.disabled = true;
  progress.value = 0;
  try {
    const config = validateConfig(input);
    const port = await navigator.serial.requestPort();
    await flashEsp32({
      port, config, installFirmware: input.installFirmware === 'on', firmwareBase: './firmware',
      onStatus: (message) => { status.textContent = message; },
      onProgress: (percent) => {
        progress.value = percent;
        status.textContent = 'Đang nạp qua USB · ' + percent + '%';
      },
    }, { ESPLoader, Transport });
    progress.value = 100;
    status.textContent = 'Đã nạp qua USB. Vùng journal giữ nguyên. Chờ tủ ' + config.hardwareId + ' gửi heartbeat lên BE.';
    for (const name of ['wifiPassword', 'mqttPassword', 'hmacKeyHex']) form.elements.namedItem(name).value = '';
  } catch (error) {
    status.textContent = error.name === 'NotFoundError' ? 'Chưa chọn cổng USB.' : error.message;
  } finally {
    fields.disabled = false;
  }
});
fields.disabled = !supported;
