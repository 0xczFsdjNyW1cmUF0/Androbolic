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


def active_on(db, identity):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'").fetchone():
        return None
    return db.execute("SELECT receipt, status, steps FROM runs WHERE target=? AND status <> 'restored'",
                      (_encoded(identity),)).fetchone()


class BatchJournal:
    """A backend pins read(id) and change(id, expected, target) to its identity."""

    def __init__(self, path, backend, *, scope=None, exclusive=None):
        self.path = path
        self.backend = backend
        self.binding = _encoded(backend.identity)
        self.scope = scope
        self.exclusive = exclusive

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
            {"id": step["id"], "status": step["status"]} for step in steps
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
            if not verify_stale(steps):
                raise CheckupError("Only a group from a verified older firmware can be archived.")
            db.execute("CREATE TABLE IF NOT EXISTS archived_groups (receipt TEXT PRIMARY KEY, target TEXT NOT NULL, "
                       "status TEXT NOT NULL, steps TEXT NOT NULL, reason TEXT NOT NULL)")
            db.execute("INSERT INTO archived_groups VALUES (?, ?, ?, ?, 'build_changed')",
                       (receipt, self._target(), row[1], row[2]))
            db.execute("DELETE FROM runs WHERE receipt=?", (receipt,))
        return {**self._result(receipt, "archived", steps), "reason": "build_changed"}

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

    def plan(self, steps):
        plan_id = self._plan(steps)
        with self._transaction() as db:
            if self._current(db):
                raise CheckupError("Finish the active batch before planning another.")
            if self.exclusive:
                self.exclusive(db)
            self._verify_initial(steps)
            if self.scope is not None:
                token = uuid4().hex
                db.execute("INSERT INTO group_approval VALUES (?, ?, ?) ON CONFLICT(target) DO UPDATE "
                           "SET digest=excluded.digest, token=excluded.token", (self._target(), plan_id, token))
                plan_id = token
        return {"plan_id": plan_id, "steps": [step["id"] for step in steps]}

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
        db.execute("UPDATE runs SET status=?, steps=? WHERE receipt=?", (status, _encoded(steps), receipt))

    def apply(self, steps, approval):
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
            saved = [{**step, "status": "ready"} for step in steps]
            db.execute("INSERT INTO runs VALUES (?, ?, 'applying', ?, ?)",
                       (receipt, self._target(), owner, _encoded(saved)))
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
        return self._result(receipt, status, saved, blocked["id"] if blocked else None)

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
            db.execute("UPDATE runs SET owner=?, status='pending' WHERE receipt=?", (owner, receipt))
            count = len(json.loads(row[2]))
        for index in reversed(range(count)):
            with self._transaction() as db:
                steps = self._owned(db, receipt, owner)
                step = steps[index]
                previous_status = step["status"]
                if previous_status in ("ready", "skipped", "restored"):
                    continue
                try:
                    current = self.backend.read(step["id"])
                except (CheckupError, OSError, KeyboardInterrupt):
                    return self._result(receipt, "pending", steps, step["id"])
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
            blocked = self._first_drift(steps, None, "before")
            if blocked:
                if blocked["status"] == "restored":
                    blocked["status"] = "reverting"
                self._save(db, receipt, "pending", steps)
                return self._result(receipt, "pending", steps, blocked["id"])
            self._save(db, receipt, "restored", steps)
        return self._result(receipt, "restored", steps)
