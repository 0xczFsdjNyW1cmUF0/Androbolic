"""Durable ordered application and recovery of a bounded set of changes."""

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from uuid import uuid4

from .adb_tools import CheckupError


class ChangeRejected(CheckupError):
    """The backend can prove it made no write."""


def _encoded(value):
    def verify(item, depth):
        if depth > 12:
            raise CheckupError("The batch state is nested too deeply.")
        if type(item) is list:
            for entry in item:
                verify(entry, depth + 1)
        elif type(item) is dict:
            for key, entry in item.items():
                if type(key) is not str:
                    raise CheckupError("Batch state object keys must be strings.")
                verify(entry, depth + 1)
        elif type(item) not in (int, float, str, bool, type(None)):
            raise CheckupError("Batch states must use lossless JSON types.")

    verify(value, 0)
    try:
        return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    except ValueError as error:
        raise CheckupError("Invalid numeric value in the batch state.") from error


def _equal(left, right):
    return _encoded(left) == _encoded(right)


@contextmanager
def recovery_probe(db):
    """Rehearse durable record handling inside the caller's locked transaction, then discard it."""
    if not db.in_transaction or db.execute("PRAGMA synchronous").fetchone()[0] < 2:
        raise CheckupError("A protected recovery transaction is required.")
    if db.execute("PRAGMA journal_mode").fetchone()[0].lower() in ("off", "memory"):
        raise CheckupError("A persistent SQLite journal is required for recovery.")
    db.execute("SAVEPOINT recovery_probe")
    try:
        yield
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK TO recovery_probe")
            db.execute("RELEASE recovery_probe")
    if not db.in_transaction:
        raise CheckupError("The recovery transaction was interrupted.")


def readiness(*, home=False):
    result = {"original_readable": True, "journal_roundtrip": True,
              "rollback_verified": False, "device_writes": False}
    if home:
        result["home_resolved"] = True
    return result


def invalidate_approval(db, identity):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='group_approval'").fetchone():
        db.execute("DELETE FROM group_approval WHERE target=?", (_encoded(identity),))


def active_on(db, identity):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'").fetchone():
        return None
    return db.execute("SELECT receipt, status, steps FROM runs WHERE target=? AND status <> 'restored'",
                      (_encoded(identity),)).fetchone()


class BatchJournal:
    """A backend pins read(id) and change(id, expected, target) to its identity."""

    def __init__(self, path, backend, *, scope=None, exclusive=None, on_start=None):
        self.path = path
        self.backend = backend
        self.binding = _encoded(backend.identity)
        self.scope = scope
        self.exclusive = exclusive
        self.on_start = on_start

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, isolation_level=None)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("CREATE TABLE IF NOT EXISTS runs (receipt TEXT PRIMARY KEY, target TEXT NOT NULL, "
                       "status TEXT NOT NULL, owner TEXT NOT NULL, steps TEXT NOT NULL)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_active_run ON runs(target) WHERE status <> 'restored'")
            if self.scope is not None:
                db.execute("CREATE TABLE IF NOT EXISTS group_approval (target TEXT PRIMARY KEY, digest TEXT NOT NULL, "
                           "token TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS group_measurements (receipt TEXT PRIMARY KEY, "
                       "baseline TEXT NOT NULL, checks TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0)")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.rollback()
                raise
            else:
                db.commit()
        finally:
            db.close()

    def _target(self):
        if _encoded(self.backend.identity) != self.binding:
            raise CheckupError("The batch target changed.")
        return self.binding

    def _current(self, db):
        self._target()
        return active_on(db, self.backend.identity)

    @staticmethod
    def _result(receipt, status, steps, blocked=None):
        result = {"receipt": receipt, "status": status, "steps": [
            {"id": step["id"], "status": step["status"],
             **({"reason": step["reason"]} if "reason" in step else {})} for step in steps
        ]}
        if blocked is not None:
            result["blocked_step"] = blocked
        return result

    def active(self):
        with self._transaction() as db:
            row = self._current(db)
        return self._result(row[0], row[1], json.loads(row[2])) if row else None

    def recovery_steps(self, receipt):
        with self._transaction() as db:
            row = self._current(db)
        if row is None or row[0] != receipt:
            raise CheckupError("No matching active batch for this target.")
        return json.loads(row[2])

    def archive(self, receipt, verify_stale):
        with self._transaction() as db:
            row = self._current(db)
            if row is None or row[0] != receipt:
                raise CheckupError("No matching active batch for this target.")
            steps = json.loads(row[2])
            reason = verify_stale(steps)
            if reason not in ("build_changed", "stale_steps"):
                raise CheckupError("Finish rollback and verify the stale steps before archiving this group.")
            db.execute("CREATE TABLE IF NOT EXISTS archived_groups (receipt TEXT PRIMARY KEY, target TEXT NOT NULL, "
                       "status TEXT NOT NULL, steps TEXT NOT NULL, reason TEXT NOT NULL)")
            db.execute("INSERT INTO archived_groups VALUES (?, ?, ?, ?, ?)",
                       (receipt, self._target(), row[1], row[2], reason))
            db.execute("DELETE FROM group_measurements WHERE receipt=?", (receipt,))
            db.execute("DELETE FROM runs WHERE receipt=?", (receipt,))
        return {**self._result(receipt, "archived", steps), "reason": reason, "device_writes": False}

    def _plan(self, steps):
        if not isinstance(steps, list) or not 1 <= len(steps) <= 16:
            raise CheckupError("A batch needs one to sixteen actions.")
        ids = set()
        for step in steps:
            if not isinstance(step, dict) or set(step) != {"id", "before", "after"}:
                raise CheckupError("Invalid batch action.")
            key = step["id"]
            if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,120}", key) or key in ids:
                raise CheckupError("Use one action per target in a batch.")
            if _equal(step["before"], step["after"]):
                raise CheckupError("A batch action must change its target.")
            ids.add(key)
        payload = _encoded([self._target(), self.scope, steps]).encode()
        if len(payload) > 65536:
            raise CheckupError("The batch plan exceeds the supported size.")
        return hashlib.sha256(payload).hexdigest()

    def plan(self, steps, *, measurement=None):
        plan_id = self._plan(steps)
        with self._transaction() as db:
            if self._current(db):
                raise CheckupError("Finish the active batch before planning another.")
            if self.exclusive:
                self.exclusive(db)
            self._verify_initial(steps)
            self._probe(db, steps, measurement)
            if self.scope is not None:
                token = uuid4().hex
                db.execute("INSERT INTO group_approval VALUES (?, ?, ?) ON CONFLICT(target) DO UPDATE "
                           "SET digest=excluded.digest, token=excluded.token", (self._target(), plan_id, token))
                plan_id = token
        return {"plan_id": plan_id, "steps": [step["id"] for step in steps], "recovery_check": readiness()}

    def _insert_run(self, db, steps, receipt, owner, measurement):
        saved = [{**step, "status": "ready"} for step in steps]
        db.execute("INSERT INTO runs VALUES (?, ?, 'applying', ?, ?)",
                   (receipt, self._target(), owner, _encoded(saved)))
        if self.on_start:
            self.on_start(db, self.backend.identity, receipt)
        if not _equal(self._owned(db, receipt, owner), saved):
            raise CheckupError("Cannot read back the proposed batch.")
        if measurement is not None:
            baseline, checks = measurement
            db.execute("INSERT INTO group_measurements (receipt, baseline, checks) VALUES (?, ?, ?)",
                       (receipt, baseline, _encoded(checks)))
            self._check_measurement(db, receipt, measurement, 0)
        return saved

    @staticmethod
    def _check_measurement(db, receipt, measurement, verified):
        if verified:
            db.execute("UPDATE group_measurements SET verified=1 WHERE receipt=?", (receipt,))
        row = db.execute("SELECT baseline, checks, verified FROM group_measurements WHERE receipt=?",
                         (receipt,)).fetchone()
        if row != (measurement[0], _encoded(measurement[1]), verified):
            raise CheckupError("Cannot verify the protected measurement record.")

    def _claim(self, db, receipt, owner, steps):
        changed = db.execute("UPDATE runs SET owner=?, status='pending' WHERE receipt=?", (owner, receipt))
        row = self._current(db)
        if (changed.rowcount != 1 or not row or row[:2] != (receipt, "pending")
                or not _equal(self._owned(db, receipt, owner), steps)):
            raise CheckupError("The journal did not confirm batch recovery ownership.")

    def _probe(self, db, steps, measurement):
        receipt, owner = uuid4().hex, uuid4().hex
        with recovery_probe(db):
            self._insert_run(db, steps, receipt, owner, measurement)
            applied = [{**step, "status": "applied"} for step in steps]
            self._save(db, receipt, "applied", applied)
            if measurement is not None:
                self._check_measurement(db, receipt, measurement, 1)
            self._claim(db, receipt, uuid4().hex, applied)
            self._save(db, receipt, "restored", [{**step, "status": "restored"} for step in steps])

    def _verify_initial(self, steps):
        if not all(_equal(self.backend.read(step["id"]), step["before"]) for step in steps):
            raise CheckupError("The initial state changed. Prepare a new batch.")

    def _owned(self, db, receipt, owner):
        row = db.execute("SELECT target, owner, steps FROM runs WHERE receipt=? AND status <> 'restored'",
                         (receipt,)).fetchone()
        if row is None or row[:2] != (self._target(), owner):
            raise CheckupError("Batch ownership or target changed. Inspect the active recovery record.")
        return json.loads(row[2])

    @staticmethod
    def _save(db, receipt, status, steps):
        encoded = _encoded(steps)
        written = db.execute("UPDATE runs SET status=?, steps=? WHERE receipt=?", (status, encoded, receipt))
        if (written.rowcount != 1
                or db.execute("SELECT status, steps FROM runs WHERE receipt=?", (receipt,)).fetchone()
                != (status, encoded)):
            raise CheckupError("The batch journal did not confirm the requested state.")

    def apply(self, steps, approval, *, measurement=None):
        plan_id = self._plan(steps)
        if self.scope is None and plan_id != approval:
            raise CheckupError("The batch does not match the approved plan.")
        receipt, owner = uuid4().hex, uuid4().hex
        with self._transaction() as db:
            if self._current(db):
                raise CheckupError("Finish the active batch before starting another.")
            if self.exclusive:
                self.exclusive(db)
            if self.scope is not None:
                consumed = db.execute("DELETE FROM group_approval WHERE target=? AND digest=? AND token=?",
                                      (self._target(), plan_id, approval))
                if consumed.rowcount != 1:
                    raise CheckupError("The group changed or the latest approval has already been used.")
            self._verify_initial(steps)
            if self._plan(steps) != plan_id:
                raise CheckupError("The batch target changed.")
            self._probe(db, steps, measurement)
            self._insert_run(db, steps, receipt, owner, measurement)
        for index in range(len(steps)):
            with self._transaction() as db:
                saved = self._owned(db, receipt, owner)
                step = saved[index]
                step["status"] = "uncertain"
                self._save(db, receipt, "applying", saved)
            rejected = False
            with self._transaction() as db:
                saved = self._owned(db, receipt, owner)
                step = saved[index]
                try:
                    self._change(step, reverse=False)
                except ChangeRejected:
                    step["status"] = "skipped"
                    self._save(db, receipt, "pending", saved)
                    rejected = True
                except (CheckupError, OSError, KeyboardInterrupt):
                    self._save(db, receipt, "pending", saved)
                    return self._result(receipt, "pending", saved, step["id"])
                else:
                    step["status"] = "applied"
                    self._save(db, receipt, "applying", saved)
            if rejected:
                return self.rollback(receipt)
        with self._transaction() as db:
            saved = self._owned(db, receipt, owner)
            blocked = self._first_drift(saved, "applied", "after")
            status = "pending" if blocked else "applied"
            self._save(db, receipt, status, saved)
            if measurement is not None and status == "applied":
                self._check_measurement(db, receipt, measurement, 1)
        return self._result(receipt, status, saved, blocked["id"] if blocked else None)

    def measurement_checkpoint(self, receipt, phase, baseline, prepare, *, legacy_checks=None):
        with self._transaction() as db:
            row = db.execute(
                "SELECT runs.status, runs.steps, group_measurements.baseline, "
                "group_measurements.checks, group_measurements.verified "
                "FROM runs LEFT JOIN group_measurements USING (receipt) WHERE runs.target=? AND runs.receipt=?",
                (self._target(), receipt),
            ).fetchone()
            if row is None:
                raise CheckupError("No matching group receipt with recorded protections for this device.")
            status, raw_steps, recorded_baseline, raw_checks, verified = row
            # A recovery check proves only the state now. A timed measurement also
            # requires a bound baseline and a previously verified full application.
            if phase != "recheck" and (not recorded_baseline or recorded_baseline != baseline):
                raise CheckupError("The group receipt belongs to a different baseline.")
            expected = "applied" if phase == "after" else "restored"
            if status != expected or (phase != "recheck" and not verified) or (expected == "restored" and self._current(db)):
                raise CheckupError(f"The group cannot be verified as {expected}.")
            if expected == "restored":
                latest = db.execute("SELECT receipt FROM runs WHERE target=? ORDER BY rowid DESC LIMIT 1",
                                    (self._target(),)).fetchone()
                if latest != (receipt,):
                    raise CheckupError("A newer group was started after this rollback.")
            if self.exclusive:
                self.exclusive(db)
            steps = json.loads(raw_steps)
            if raw_checks is None:
                if phase != "recheck" or legacy_checks is None or recorded_baseline is not None or verified is not None:
                    raise CheckupError("The original group protections are unavailable.")
                checks = legacy_checks(steps)
            else:
                checks = json.loads(raw_checks)
            prepare(db, steps, checks)
            if self._first_drift(steps, None, "after" if phase == "after" else "before"):
                raise CheckupError("The build or device state no longer matches the group receipt.")
        return receipt, checks["functions"]

    def _change(self, step, *, reverse):
        expected, target = (step["after"], step["before"]) if reverse else (step["before"], step["after"])
        self._target()
        self.backend.change(step["id"], expected, target)
        try:
            self._target()
            if not _equal(self.backend.read(step["id"]), target):
                raise CheckupError("The new state did not match the plan.")
        except ChangeRejected as error:
            raise CheckupError("The new state could not be verified.") from error

    def _first_drift(self, steps, status, value):
        for step in steps:
            if status is not None and step["status"] != status:
                continue
            try:
                if _equal(self.backend.read(step["id"]), step[value]):
                    continue
            except (CheckupError, OSError, KeyboardInterrupt):
                pass
            return step
        return None

    def rollback(self, receipt, *, confirm_uncertain=False):
        owner = uuid4().hex
        with self._transaction() as db:
            row = self._current(db)
            if row is None or row[0] != receipt:
                raise CheckupError("No matching active batch for this target.")
            previous = json.loads(row[2])
            self._claim(db, receipt, owner, previous)
            count = len(previous)
        for index in reversed(range(count)):
            with self._transaction() as db:
                steps = self._owned(db, receipt, owner)
                step = steps[index]
                previous_status = step.get("prior_status", step["status"])
                unwritten = previous_status in ("ready", "skipped", "restored")
                if unwritten:
                    # An untouched target may be offline. Check it after reversing
                    # the steps we actually wrote, never as a prerequisite to undo.
                    continue
                try:
                    reader = getattr(self.backend, "read_for_recovery", self.backend.read)
                    current = reader(step["id"])
                    if current is None and hasattr(self.backend, "stale_reason"):
                        reason = self.backend.stale_reason(step)
                        if reason:
                            step.update(status="stale", reason=reason, prior_status=previous_status)
                            self._save(db, receipt, "pending", steps)
                            continue
                except (CheckupError, OSError, KeyboardInterrupt):
                    return self._result(receipt, "pending", steps, step["id"])
                plan = step["before"].get("plan", {}) if isinstance(step["before"], dict) else {}
                legacy = "package" in plan and "installation" not in plan
                if (step["status"] == "stale" or legacy) and not confirm_uncertain and not _equal(current, step["before"]):
                    return self._result(receipt, "pending", steps, step["id"])
                step.pop("prior_status", None)
                step.pop("reason", None)
                if _equal(current, step["before"]):
                    step["status"] = "restored"
                    self._save(db, receipt, "pending", steps)
                    continue
                if (not _equal(current, step["after"])
                        or previous_status in ("uncertain", "reverting") and not confirm_uncertain):
                    return self._result(receipt, "pending", steps, step["id"])
                step["status"] = "reverting"
                self._save(db, receipt, "pending", steps)
            with self._transaction() as db:
                steps = self._owned(db, receipt, owner)
                step = steps[index]
                try:
                    self._change(step, reverse=True)
                except ChangeRejected:
                    step["status"] = previous_status
                    self._save(db, receipt, "pending", steps)
                    return self._result(receipt, "pending", steps, step["id"])
                except (CheckupError, OSError, KeyboardInterrupt):
                    return self._result(receipt, "pending", steps, step["id"])
                step["status"] = "restored"
                self._save(db, receipt, "pending", steps)
        with self._transaction() as db:
            steps = self._owned(db, receipt, owner)
            if hasattr(self.backend, "stale_reason"):
                for step in steps:
                    prior = step.get("prior_status", step["status"])
                    if prior not in ("ready", "skipped", "restored"):
                        continue
                    try:
                        current = self.backend.read_for_recovery(step["id"])
                        if _equal(current, step["before"]):
                            step.update(status=prior)
                            step.pop("prior_status", None)
                            step.pop("reason", None)
                        elif current is None:
                            reason = self.backend.stale_reason(step)
                            if reason:
                                step.update(status="stale", reason=reason, prior_status=prior)
                    except (CheckupError, OSError, KeyboardInterrupt):
                        self._save(db, receipt, "pending", steps)
                        return self._result(receipt, "pending", steps, step["id"])
            blocked = next((step for step in steps if step["status"] == "stale"), None)
            if not blocked:
                blocked = self._first_drift(steps, None, "before")
            if blocked:
                if blocked["status"] == "restored":
                    blocked["status"] = "reverting"
                self._save(db, receipt, "pending", steps)
                return self._result(receipt, "pending", steps, blocked["id"])
            self._save(db, receipt, "restored", steps)
        return self._result(receipt, "restored", steps)
