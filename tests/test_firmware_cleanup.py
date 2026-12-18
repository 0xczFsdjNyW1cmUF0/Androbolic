import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from androbolic import cleanup
from androbolic import firmware_cleanup
from androbolic.adb_tools import CheckupError
from androbolic.batch_journal import BatchJournal, ChangeRejected
from test_cleanup import Android, PACKAGE as FIXTURE_PACKAGE
from test_firmware_profiles import IDENTITY, PACKAGE, reviewed_profile


class FactoryAndroid(Android):
    def __init__(self):
        super().__init__()
        self.api = str(IDENTITY["sdk"])
        self.build = IDENTITY["fingerprint"]
        self.manufacturer = IDENTITY["manufacturer"]
        self.code_path = "/product/app/OptionalFactoryApp"
        self.shared_uid = False
        self.system = True

    def adb(self, *args, transport_id=None, executable=None):
        if args[:3] != ("-s", self.port, "shell"):
            return super().adb(*args, transport_id=transport_id, executable=executable)
        assert transport_id == self.transport
        command = args[3:]
        facts = {
            ("getprop", "ro.product.manufacturer"): self.manufacturer,
            ("getprop", "ro.product.device"): IDENTITY["device"],
            ("uname", "-r"): IDENTITY["kernel"],
        }
        if command in facts:
            return facts[command]
        if command == ("pm", "list", "packages", "--user", "0", "-U"):
            shared = "\npackage:example.other uid:10042" if self.shared_uid else ""
            return f"package:android uid:1000\npackage:{PACKAGE} uid:10042{shared}"
        if command[:2] == ("sh", "-c"):
            _, _, guard, _, serial, android_id, build, action, package, *values = command
            assert (serial, android_id, build) == (self.serial, "0123456789abcdef", self.build)
            assert package == PACKAGE and "-s" in guard and "get-current-user" in guard
            if self.replace_at_write:
                self.version = "12"
            expected = (self.version, self.code_path, str(self.state), "10042",
                        self.manufacturer, IDENTITY["device"], self.api, IDENTITY["kernel"])
            if tuple(values[:-1]) != expected or not values[-1]:
                return "androbolic_precondition_failed"
            self.writes.append(action)
            self.state = {"disable-user": 3, "default-state": 0, "enable": 1}[action]
            return ""
        command = tuple(FIXTURE_PACKAGE if word == PACKAGE else word for word in command)
        raw = super().adb(*args[:3], *command, transport_id=transport_id, executable=executable)
        return raw.replace("/data/app/org.example.game-1", self.code_path).replace(FIXTURE_PACKAGE, PACKAGE)


class FirmwareCleanupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.profile = self.folder / "local-review.json"
        self.profile.write_text(json.dumps(reviewed_profile()), encoding="utf-8")
        self.android = FactoryAndroid()
        self.device = cleanup.Device(self.android.adb, (self.android.port, self.android.transport))

    def plan(self, **options):
        return firmware_cleanup.plan(self.device, PACKAGE, self.profile, **options)

    def test_factory_package_restores_its_original_explicit_enabled_state_without_profile(self):
        self.android.state = 1
        step = self.plan(keep_functions=("media",))
        self.assertEqual(step["id"], f"firmware:{PACKAGE}")
        self.assertEqual(self.android.writes, [])
        device = self.device

        class Backend:
            identity = [device.key, device.build]

            def read(self, key):
                return firmware_cleanup.read(device, key)

            def change(self, key, expected, target):
                firmware_cleanup.change(device, key, expected, target)

        path = self.folder / "batch.sqlite3"
        journal = BatchJournal(path, Backend())
        applied = journal.apply([step], journal.plan([step])["plan_id"])
        self.assertEqual((self.android.state, applied["status"]), (3, "applied"))
        self.profile.unlink()
        restored = BatchJournal(path, Backend()).rollback(applied["receipt"])
        self.assertEqual((self.android.state, restored["status"]), (1, "restored"))
        self.assertEqual(self.android.writes, ["disable-user", "enable"])

    def test_ad_cleanup_requires_an_ad_impressions_measurement_for_exact_firmware(self):
        with self.assertRaises(CheckupError):
            self.plan(kind="ads")
        record = reviewed_profile()
        record["purpose"] = "Dedicated promotional surface for this device"
        record["benefit"].update(kind="ads", metric="ad_impressions", baseline=[5, 6, 8],
                                 after=[0, 0, 0], recovered=[5, 6, 8])
        self.profile.write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(self.plan(kind="ads")["before"]["enabled"], 0)
        self.android.manufacturer = "Another OEM"
        with self.assertRaises(CheckupError):
            self.plan(kind="ads")
        self.assertFalse(self.android.writes)

    def test_protects_owner_critical_and_non_factory_packages(self):
        with self.assertRaises(CheckupError):
            self.plan(keep_packages=(PACKAGE,))
        for field, value in (
            ("code_path", "/product/priv-app/Critical"),
            ("code_path", "/data/app/Updated"),
            ("code_path", "/system/app/../priv-app/Critical"),
            ("shared_uid", True),
            ("role_holder", True),
            ("extra", "    privateFlags=[ PRIVILEGED ]"),
            ("extra_homes", (f"{PACKAGE}/.Home",)),
            ("camera_button_receiver", True),
        ):
            initial = getattr(self.android, field)
            with self.subTest(field=field, value=value):
                setattr(self.android, field, value)
                try:
                    with self.assertRaises(CheckupError):
                        self.plan()
                finally:
                    setattr(self.android, field, initial)
        self.assertFalse(self.android.writes)

    def test_rejects_replaced_package_at_guard_and_external_state_change(self):
        step = self.plan()
        self.android.replace_at_write = True
        with self.assertRaises(ChangeRejected):
            firmware_cleanup.change(self.device, step["id"], step["before"], step["after"])
        self.assertFalse(self.android.writes)
        self.android.replace_at_write = False
        self.android.version = "11"
        self.android.state = 2
        with self.assertRaises(ChangeRejected):
            firmware_cleanup.change(self.device, step["id"], step["before"], step["after"])
        self.assertFalse(self.android.writes)

    def test_factory_role_acquired_after_preflight_stops_dispatch(self):
        step = self.plan()
        shell = self.device.shell

        def changing(*args):
            result = shell(*args)
            if args == ("dumpsys", "role"):
                self.android.role_holder = True
            return result

        self.device.shell = changing
        with self.assertRaises(ChangeRejected):
            firmware_cleanup.change(self.device, step["id"], step["before"], step["after"])
        self.assertEqual(self.android.writes, [])

    def test_forward_home_failure_can_be_reversed(self):
        step = self.plan()
        self.android.fail_home = True
        with self.assertRaises(CheckupError) as caught:
            firmware_cleanup.change(self.device, step["id"], step["before"], step["after"])
        self.assertNotIsInstance(caught.exception, ChangeRejected)
        self.assertEqual(firmware_cleanup.read(self.device, step["id"]), step["after"])
        firmware_cleanup.change(self.device, step["id"], step["after"], step["before"])
        self.assertEqual(self.android.state, 0)
        self.assertEqual(self.android.writes, ["disable-user", "default-state"])
