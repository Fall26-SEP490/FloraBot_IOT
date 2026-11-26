import { createHash } from 'node:crypto';
import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises';
import { configAddress, configSize, firmwareFiles, journalStart } from './config.mjs';

const source = new URL('../../.pio/build/esp32dev-provisioning/', import.meta.url);
const output = new URL('../../.pio/provision/', import.meta.url);
const firmware = new URL('firmware/', output);
const table = await readFile(new URL('partitions.bin', source));
const partitions = {};
for (let offset = 0; offset + 32 <= table.length && table.readUInt16LE(offset) === 0x50aa; offset += 32) {
  const name = table.subarray(offset + 12, offset + 28).toString('ascii').replace(/\0.*$/, '');
  partitions[name] = {
    type: table[offset + 2],
    address: table.readUInt32LE(offset + 4),
    size: table.readUInt32LE(offset + 8),
  };
}
if (partitions.device_cfg?.type !== 0x40 || partitions.device_cfg.address !== configAddress ||
    partitions.device_cfg.size !== configSize || partitions.journal?.address !== journalStart ||
    partitions.journal.size !== configAddress - journalStart ||
    partitions.factory?.address !== 0x10000 ||
    partitions.factory.address + partitions.factory.size !== journalStart) {
  throw new Error('Unexpected configuration or journal partition layout');
}

await mkdir(firmware, { recursive: true });
const digest = (algorithm, data) => createHash(algorithm).update(data).digest('hex');
const merged = await readFile(new URL('firmware.factory.bin', source));
const manifest = [];
for (const file of firmwareFiles) {
  // PlatformIO embeds the 8 KiB OTA initialization image in the factory bundle.
  const bytes = file.name === 'boot_app0.bin'
    ? merged.subarray(file.address, file.limit)
    : await readFile(new URL(file.name, source));
  if (bytes.length === 0 || file.address + Math.ceil(bytes.length / 4096) * 4096 > file.limit) {
    throw new Error(file.name + ' exceeds its flash range');
  }
  await writeFile(new URL(file.name, firmware), bytes);
  manifest.push({ ...file, size: bytes.length, sha256: digest('sha256', bytes), md5: digest('md5', bytes) });
}
await writeFile(new URL('manifest.json', firmware), JSON.stringify(manifest, null, 2) + '\n');
if (!process.argv.includes('--firmware-only')) {
  for (const name of ['index.html', 'config.mjs', 'flash.mjs', 'provision.mjs', 'serve.ps1']) {
    await copyFile(new URL(name, import.meta.url), new URL(name, output));
  }
  const vendor = new URL('./node_modules/esptool-js/', import.meta.url);
  await copyFile(new URL('bundle.js', vendor), new URL('esptool.js', output));
  await copyFile(new URL('LICENSE', vendor), new URL('esptool-LICENSE.txt', output));
  console.log('Provisioning page built in .pio/provision');

}
