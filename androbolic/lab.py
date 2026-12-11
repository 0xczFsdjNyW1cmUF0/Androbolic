"""Rehearse the full maintenance batch without contacting Android."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from . import optimization_lab
from . import privacy_lab
from . import quarantine
from .adb_tools import CheckupError, TransportError
from .batch_journal import BatchJournal, ChangeRejected, _equal


_PRIVACY_REQUESTS = [
    {"kind": "oem-disable", "package": "com.example.promotions"},
    {"kind": "vendor-ads", "setting": "recommendations", "enabled": False},
    {"kind": "private-dns", "hostname": "new.example.test"},
]
_OPTIMIZATION_REQUESTS = [
    {"kind": "art", "package": "org.example.reader", "filter": "speed-profile"},
    {"kind": "freezer", "enabled": True},
    {"kind": "swappiness", "value": 30},
    {"kind": "io-scheduler", "device": "sda", "scheduler": "mq-deadline"},
]
_BUILD = "fixture/build"
_ORIGINAL = {
    "oem-disable:com.example.promotions": {
        "build": _BUILD, "enabled": 0, "system": True, "roles": [], "protected": False,
    },
    "vendor-ads:recommendations": {"build": _BUILD, "enabled": True},
    "private-dns": {"mode": "hostname", "hostname": "old.example.test"},
    "art:org.example.reader": {"filter": "verify", "artifacts": {"vdex": "a" * 64, "profile": "b" * 64}},
    "freezer": {"global_setting": "device_default", "device_config": False},
    "swappiness": 60,
    "io-scheduler:sda": {"scheduler": "none", "available": ["none", "mq-deadline"]},
}
SCENARIOS = ("complete", "reject", "disconnect")


class FixtureDevice:
    identity = _BUILD

    def __init__(self, scenario):
        self.state = deepcopy(_ORIGINAL)
        self.scenario = scenario
        self.trace = []

    def read(self, key):
        return deepcopy(self.state[key])

    def change(self, key, expected, target):
        if not _equal(self.state[key], expected):
            raise ChangeRejected("The simulated state changed independently.")
        is_forward = not _equal(target, _ORIGINAL[key])
        if self.scenario == "reject" and key == "freezer" and is_forward:
            raise ChangeRejected("The simulated device rejected the freezer change.")
        self.state[key] = deepcopy(target)
        self.trace.append((key, is_forward))
        if self.scenario == "disconnect" and key == "freezer" and is_forward:
            raise TransportError("The simulated connection closed after the write.")


def run(scenario="complete"):
    if scenario not in SCENARIOS:
        raise CheckupError("Choose a supported lab scenario.")
    device = FixtureDevice(scenario)
    privacy = privacy_lab.plan(34, _PRIVACY_REQUESTS, {
        "build": _BUILD, "oem-disable": ["com.example.promotions"],
        "vendor-ads": ["recommendations"], "private-dns": True,
    }, device.read)
    optimization = optimization_lab.plan(34, _OPTIMIZATION_REQUESTS,
                                         {entry["kind"]: True for entry in _OPTIMIZATION_REQUESTS}, device.read)
    steps = privacy + optimization
    with TemporaryDirectory(prefix="androbolic-batch-") as directory:
        journal_path = Path(directory) / "batch.sqlite3"
        journal = BatchJournal(journal_path, device)
        plan = journal.plan(steps)
        applied = journal.apply(steps, plan["plan_id"])
        # A fresh controller reloads the durable receipt after an interruption.
        journal = BatchJournal(journal_path, device)
        unconfirmed = None
        if scenario == "disconnect":
            unconfirmed = journal.rollback(applied["receipt"])["status"]
        if journal.active():
            restored = journal.rollback(applied["receipt"], confirm_uncertain=scenario == "disconnect")
        else:
            restored = applied
    final_matches = _equal(device.state, _ORIGINAL)
    if not final_matches or restored["status"] != "restored":
        raise CheckupError("The lab did not restore its original state.")
    return {
        "synthetic": True, "device_writes": False, "scenario": scenario, "planned": plan["steps"],
        "apply": applied["status"], "rollback": restored["status"], "original_state_matches": final_matches,
        "apply_order": [key for key, forward in device.trace if forward],
        "rollback_order": [key for key, forward in device.trace if not forward],
        "recovery_before_confirmation": unconfirmed, "quarantine": quarantine.demo(),
    }
