import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "provision"))
import desktop


class DesktopProvisioningTest(unittest.TestCase):
    def setUp(self):
        self.fields = desktop.parse_header("\r\n".join((
            'inline constexpr char hardwareId[] = "TEST-KIOSK";',
            'inline constexpr char mqttHost[] = "broker.test";',
            'inline constexpr uint16_t mqttPort = 8883;',
            'inline constexpr char mqttPassword[] = "synthetic-pass";',
            'inline constexpr char hmacKeyHex[] = "' + '01' * 32 + '";',
            'inline constexpr char caCertificate[] = "-----BEGIN CERTIFICATE-----\\012TEST\\012-----END CERTIFICATE-----";',
        )))
        self.image = desktop.configuration_image(self.fields, "Phòng thử", "synthetic-wifi")
        self.bundle = desktop.read_bundle(desktop.bundle_path())

    def test_configuration_matches_browser_image(self):
        length = int.from_bytes(self.image[4:8], "little")
        self.assertEqual(self.image[:4], b"FBC1")
        self.assertEqual(
            hashlib.sha256(self.image).hexdigest(),
            "20cc38e6036e49211a847c33930a09f445ea5bf5c7338b4793f256f7bc83e6e9",
        )
        self.assertEqual(hashlib.sha256(self.image[40:40 + length]).digest(), self.image[8:40])
        self.assertEqual(self.image[40 + length:], b"\xff" * (desktop.CONFIG_SIZE - 40 - length))
        desktop.ensure_same_kiosk(self.image, "TEST-KIOSK")
        with self.assertRaisesRegex(ValueError, "tủ khác"):
            desktop.ensure_same_kiosk(self.image, "OTHER-KIOSK")

    def test_flash_scopes_and_journal(self):
        for whole_firmware in (False, True):
            with self.subTest(whole_firmware=whole_firmware):
                self.simulate_flash(whole_firmware)

    def test_changed_journal_does_not_reset(self):
        self.simulate_flash(False, changed_journal=True)

    def test_foreign_device_does_not_write(self):
        self.simulate_flash(True, foreign_device=True)

    def test_confirmed_transfer(self):
        for install in (False, True):
            self.simulate_flash(install, foreign_device=True, approve=True)

    def simulate_flash(self, install, changed_journal=False, foreign_device=False, approve=False):
        esp = Mock(CHIP_NAME="ESP32")
        entries, _ = self.bundle
        md5 = {entry["address"]: entry["md5"] for entry in entries.values()}
        journal_values = iter(("a" * 32, ("b" if changed_journal else "a") * 32))
        esp.flash_md5sum.side_effect = lambda address, _: (
            next(journal_values) if address == desktop.JOURNAL_START else md5[address]
        )
        with patch.object(desktop, "cmds") as cmds:
            cmds.connect_esp.return_value = esp
            cmds.run_stub.return_value = esp
            cmds.detect_flash_size.return_value = "4MB"
            installed = desktop.configuration_image(dict(self.fields, hardwareId="OLD"), "wifi", "") if foreign_device else b"\xff" * desktop.CONFIG_SIZE
            cmds.read_flash.side_effect = [installed, self.image]
            hardware_id = "TEST-KIOSK"
            confirmation = Mock(return_value=approve)
            if foreign_device and not approve:
                with self.assertRaisesRegex(ValueError, "tủ khác"):
                    desktop.flash("COM1", hardware_id, self.image, install, self.bundle, lambda _: None, confirmation)
                cmds.write_flash.assert_not_called()
            elif changed_journal:
                with self.assertRaisesRegex(ValueError, "Checksum journal"):
                    desktop.flash("COM1", hardware_id, self.image, install, self.bundle, lambda _: None, confirmation)
                cmds.reset_chip.assert_not_called()
            else:
                desktop.flash("COM1", hardware_id, self.image, install, self.bundle, lambda _: None, confirmation)
                written = [address for address, _ in cmds.write_flash.call_args.args[1]]
                self.assertEqual(written, [0x1000, 0x8000, 0xE000, 0x10000, 0x330000] if install else [0x330000])
                self.assertFalse(cmds.write_flash.call_args.kwargs.get("erase_all", False))
                cmds.reset_chip.assert_called_once()
        if foreign_device:
            confirmation.assert_called_once_with('OLD', hardware_id)
        esp._port.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
