import hashlib
import json
import os
from pathlib import Path
import queue
import re
import struct
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from esptool import cmds
from serial.tools.list_ports import comports

from firmware_bundle import FILES, read_bundle

JOURNAL_START = 0x310000
JOURNAL_SIZE = 0x20000
CONFIG_START = 0x330000
CONFIG_SIZE = 0x8000
FIELDS = {
    "hardwareId": 64, "wifiSsid": 32, "wifiPassword": 64, "mqttHost": 253,
    "mqttPassword": 256, "hmacKeyHex": 64, "caCertificate": 4096,
}
HEADER_KEYS = ("hardwareId", "mqttHost", "mqttPassword", "hmacKeyHex", "caCertificate")


def parse_header(text):
    text = '\n'.join(text.splitlines())
    values = {}
    for key in HEADER_KEYS:
        matches = re.findall(
            rf'^[ \t]*inline constexpr char {key}\[\] = "((?:[^"\\\r\n]|\\[0-7]{{3}})*)";[ \t]*$',
            text, re.M,
        )
        if len(matches) != 1:
            raise ValueError("File cấu hình thiếu hoặc lặp trường " + key + ".")
        values[key] = bytes(
            int(octal, 8) if octal else ord(char)
            for octal, char in re.findall(r"\\([0-7]{3})|([^\\])", matches[0])
        ).decode("utf-8")
    ports = re.findall(r"^[ \t]*inline constexpr uint16_t mqttPort = ([0-9]{1,5});[ \t]*$", text, re.M)
    if len(ports) != 1:
        raise ValueError("File cấu hình thiếu hoặc lặp cổng MQTT.")
    values["mqttPort"] = int(ports[0])
    return values


def configuration_image(fields, ssid, wifi_password):
    values = dict(fields, wifiSsid=ssid, wifiPassword=wifi_password)
    config = {"version": 1}
    for key, maximum in FIELDS.items():
        if key == "mqttPassword":
            config["mqttPort"] = values["mqttPort"]
        value = values[key]
        if (not value and key != "wifiPassword") or "\x00" in value or len(value.encode()) > maximum:
            raise ValueError("Kiểm tra lại trường " + key + ".")
        config[key] = value
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", config["hardwareId"]):
        raise ValueError("Mã thiết bị chỉ nhận chữ, số, gạch ngang và gạch dưới.")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", config["mqttHost"]) or not 1 <= config["mqttPort"] <= 65535:
        raise ValueError("Địa chỉ hoặc cổng MQTT không hợp lệ.")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", config["hmacKeyHex"]):
        raise ValueError("Khóa HMAC phải có đúng 64 ký tự hex.")
    if not re.fullmatch(r"-----BEGIN CERTIFICATE-----[\s\S]+-----END CERTIFICATE-----\s*", config["caCertificate"]):
        raise ValueError("Chứng chỉ CA cần ở định dạng PEM.")
    payload = json.dumps(config, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) > 8192:
        raise ValueError("Cấu hình thiết bị vượt kích thước cho phép.")
    return (b"FBC1" + struct.pack("<I", len(payload)) + hashlib.sha256(payload).digest() + payload).ljust(
        CONFIG_SIZE, b"\xff"
    )


def ensure_same_kiosk(data, expected, confirm_transfer=None):
    if data[:4] != b"FBC1":
        return
    length = struct.unpack_from("<I", data, 4)[0]
    payload = data[40:40 + length]
    if not 0 < length <= 8192 or hashlib.sha256(payload).digest() != data[8:40]:
        raise ValueError("Cấu hình đang có trên bo bị lỗi. Liên hệ phụ trách kỹ thuật trước khi nạp.")
    config = json.loads(payload)
    current = config.get("hardwareId") if isinstance(config, dict) else None
    if not isinstance(current, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", current):
        raise ValueError("Mã thiết bị đang lưu trên bo không hợp lệ.")
    if current != expected and not (confirm_transfer and confirm_transfer(current, expected)):
        raise ValueError("Bo đang có cấu hình của tủ khác. Đã dừng trước khi ghi flash.")


def verify_firmware(esp, entries, names):
    for name in names:
        entry = entries[name]
        if esp.flash_md5sum(entry["address"], entry["size"]).lower() != entry["md5"]:
            raise ValueError("Firmware trên bo chưa khớp gói này. Kiểm tra bo và chế độ nạp.")


def flash(port, hardware_id, image, install_firmware, bundle, report, confirm_transfer=None):
    entries, files = bundle
    report("Đang kết nối với ESP32…")
    esp = cmds.connect_esp(port=port, connect_attempts=3)
    try:
        if esp.CHIP_NAME != "ESP32":
            raise ValueError("Chỉ hỗ trợ ESP32 cổ điển.")
        esp = cmds.run_stub(esp)
        cmds.attach_flash(esp)
        size = re.fullmatch(r"(\d+)MB(?:-c1)?", cmds.detect_flash_size(esp) or "")
        if not size or int(size[1]) < 4:
            raise ValueError("Bo phải có bộ nhớ flash ít nhất 4 MB.")
        ensure_same_kiosk(cmds.read_flash(esp, CONFIG_START, CONFIG_SIZE, no_progress=True), hardware_id, confirm_transfer)
        if not install_firmware:
            verify_firmware(esp, entries, ("partitions.bin", "firmware.bin"))
        before = esp.flash_md5sum(JOURNAL_START, JOURNAL_SIZE)
        if not re.fullmatch(r"[a-fA-F0-9]{32}", before):
            raise ValueError("Không đọc được checksum journal.")
        report("Đang nạp và kiểm tra lại qua USB…")
        images = [(address, files[name]) for name, (address, _) in FILES.items()] if install_firmware else []
        images.append((CONFIG_START, image))
        cmds.write_flash(esp, images, compress=True, no_progress=True)
        if install_firmware:
            verify_firmware(esp, entries, FILES)
        if cmds.read_flash(esp, CONFIG_START, CONFIG_SIZE, no_progress=True) != image:
            raise ValueError("Cấu hình đọc lại từ ESP32 sai checksum.")
        if before.lower() != esp.flash_md5sum(JOURNAL_START, JOURNAL_SIZE).lower():
            raise ValueError("Checksum journal đã thay đổi. Báo phụ trách kỹ thuật để kiểm tra.")
        cmds.reset_chip(esp)
    finally:
        esp._port.close()


def bundle_path():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "firmware"
    return Path(__file__).resolve().parents[2] / ".pio" / "provision" / "firmware"


class ProvisioningApp(ttk.Frame):
    def __init__(self, root, bundle):
        super().__init__(root, padding=22)
        self.pack(fill="both", expand=True)
        self.bundle = bundle
        self.messages = queue.Queue()
        self.fields = None
        self.running = False
        self.status = tk.StringVar(value="Chọn file cấu hình đã tải từ phiếu lắp đặt.")
        self.device = tk.StringVar(value="Chưa chọn file")
        self.install = tk.BooleanVar()

        ttk.Label(self, text="Nạp ESP32 · FloraBot", font=("Segoe UI", 21, "bold")).grid(sticky="w", columnspan=2)
        ttk.Label(self, textvariable=self.device, wraplength=410).grid(row=1, sticky="w", pady=10)
        self.pick = ttk.Button(self, text="Chọn config.local.h", command=self.choose_file)
        self.pick.grid(row=1, column=1, sticky="e")
        ttk.Label(self, text="Cổng USB").grid(row=2, sticky="w", pady=(10, 4))
        self.port = ttk.Combobox(self, state="readonly")
        self.port.grid(row=3, sticky="ew", padx=(0, 10))
        self.scan = ttk.Button(self, text="Tìm lại cổng", command=self.refresh_ports)
        self.scan.grid(row=3, column=1, sticky="ew")
        self.ssid = self.entry("Tên Wi-Fi", 4)
        self.password = self.entry("Mật khẩu Wi-Fi", 6, show="•")
        self.include_firmware = ttk.Checkbutton(
            self, variable=self.install, text="Nạp cả firmware lần đầu hoặc khi đổi phiên bản"
        )
        self.include_firmware.grid(row=8, columnspan=2, sticky="w", pady=14)
        self.start = ttk.Button(self, text="Nạp ESP32", command=self.start_flash)
        self.start.grid(row=9, sticky="w")
        self.progress = ttk.Progressbar(self, mode="indeterminate", length=130)
        self.progress.grid(row=9, column=1, sticky="ew")
        ttk.Label(self, textvariable=self.status, wraplength=460).grid(row=10, columnspan=2, sticky="w", pady=(16, 0))
        self.columnconfigure(0, weight=1)
        self.refresh_ports()
        root.protocol("WM_DELETE_WINDOW", lambda: None if self.running else root.destroy())
        self.after(120, self.poll)

    def entry(self, label, row, **options):
        ttk.Label(self, text=label).grid(row=row, sticky="w", pady=(10, 4))
        entry = ttk.Entry(self, **options)
        entry.grid(row=row + 1, columnspan=2, sticky="ew")
        return entry

    def choose_file(self):
        path = filedialog.askopenfilename(filetypes=[("Cấu hình ESP32", "*.h")])
        if not path:
            return
        self.fields = None
        self.device.set("Chưa chọn file")
        try:
            with open(path, "rb") as file:
                header = file.read(16 * 1024 + 1)
            if len(header) > 16 * 1024:
                raise ValueError("File cấu hình vượt kích thước cho phép.")
            self.fields = parse_header(header.decode("utf-8-sig"))
        except (OSError, ValueError):
            self.status.set("File không đúng định dạng. Tải lại config.local.h từ phiếu lắp đặt.")
            return
        self.device.set("Mã thiết bị " + self.fields["hardwareId"])
        self.status.set("Đối chiếu mã trên tủ, chọn cổng USB rồi nhập Wi-Fi.")

    def refresh_ports(self):
        selected = self.port.get()
        ports = sorted(port.device for port in comports())
        self.port.configure(values=ports)
        self.port.set(selected if selected in ports else ports[0] if len(ports) == 1 else "")
        if not ports:
            self.status.set("Chưa thấy cổng USB. Cắm ESP32 rồi bấm Tìm lại cổng.")

    def start_flash(self):
        if self.running:
            return
        if not self.port.get() or not self.fields:
            self.status.set("Chọn cổng USB và file config.local.h trước khi nạp.")
            return
        try:
            image = configuration_image(self.fields, self.ssid.get(), self.password.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        port, hardware_id, install = self.port.get(), self.fields["hardwareId"], self.install.get()
        self.password.delete(0, tk.END)
        self.set_running(True)

        def confirm_transfer(current, expected):
            answer = queue.Queue(maxsize=1)
            self.messages.put(("transfer", (current, expected, answer)))
            return answer.get()

        def background():
            try:
                flash(port, hardware_id, image, install, self.bundle, lambda status: self.messages.put((False, status)), confirm_transfer)
                self.messages.put((True, "Đã nạp và xác nhận journal giữ nguyên. Kiểm tra tủ Online trên web."))
            except ValueError as error:
                self.messages.put((True, str(error)))
            except Exception:
                self.messages.put((True, "Nạp USB chưa hoàn tất. Kiểm tra cáp, cổng COM và thử lại."))

        threading.Thread(target=background, daemon=True).start()

    def set_running(self, running):
        self.running = running
        for widget in (self.pick, self.scan, self.ssid, self.password, self.include_firmware, self.start):
            widget.configure(state="disabled" if running else "normal")
        self.port.configure(state="disabled" if running else "readonly")
        if running:
            self.progress.start(12)
        else:
            self.progress.stop()

    def poll(self):
        while not self.messages.empty():
            done, status = self.messages.get_nowait()
            if done == "transfer":
                current, expected, answer = status
                approved = False
                try:
                    approved = messagebox.askyesno(
                        "Chuyển bo sang tủ khác",
                        f"Chuyển bo từ {current} sang {expected}?\n\n"
                        "App sẽ thay cấu hình thiết bị và kiểm tra checksum journal sau khi nạp.",
                        parent=self, default=messagebox.NO,
                    )
                finally:
                    answer.put(approved)
                continue
            self.status.set(status)
            if done:
                self.set_running(False)
        self.after(120, self.poll)


def main():
    bundle = read_bundle(bundle_path())
    if "--self-test" in sys.argv:
        return
    root = tk.Tk()
    root.title("FloraBot ESP32 USB")
    root.minsize(505, 470)
    ProvisioningApp(root, bundle)
    root.mainloop()


if __name__ == "__main__":
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = sys.stdout
    main()
