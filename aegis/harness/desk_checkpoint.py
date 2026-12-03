"""Private, durable checkpoints for one configured desk run."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, BinaryIO, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_contracts import DeskPacket, Digest
from aegis.harness.model_desk import DeskAttempt, DeskReceipt, Role, verify_desk_receipt

_MAX_RECORDS = 6
_MAX_RECORD_BYTES = 256 * 1024
_MAX_FILE_BYTES = 512 * 1024
_SCHEMA = "aegis-desk-checkpoint-v1"
_ROLES: tuple[Role, ...] = ("analyst", "reviewer")
_INVALID = "Desk journal state failed integrity validation."

RecordKind = Literal["binding", "claim", "outcome", "final"]


class DeskCheckpointError(RuntimeError):
    """A safe failure with no request, model output or configuration detail."""


class _CheckModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class _Binding(_CheckModel):
    schema_version: Literal["aegis-desk-checkpoint-v1"]
    fingerprint: Digest


class _Claim(_CheckModel):
    role: Role
    input_hash: Digest


class DeskStageOutcome(_CheckModel):
    attempt: DeskAttempt
    reply: Annotated[str, Field(min_length=1, max_length=128_000)] | None

    @model_validator(mode="after")
    def valid_outcome(self) -> DeskStageOutcome:
        if (
            self.attempt.transport_audit is not None
            or ((self.attempt.status == "completed") != (self.reply is not None))
            or self.attempt.error not in (None, "provider_error", "invalid_model_output")
        ):
            raise ValueError(_INVALID)
        return self


class _Record(_CheckModel):
    kind: RecordKind
    previous_hash: Digest | None
    payload: dict[str, object]
    record_hash: Digest


class DeskCheckpoint:
    """An append-only journal. One owner holds the same inode until output publication."""

    def __init__(self, file: BinaryIO, packet: DeskPacket) -> None:
        self._file = file
        self._packet = packet
        self._binding: _Binding | None = None
        self._pending: _Claim | None = None
        self._outcome: dict[Role, DeskStageOutcome] = {}
        self._final: DeskReceipt | None = None
        self._head: Digest | None = None
        self._records = 0
        self._size = 0
        self._is_sensitive: Callable[[str], bool] | None = None
        self._pins: dict[Role, tuple[object, object, object]] = {}

    @classmethod
    @contextmanager
    def open(cls, path: Path, packet: DeskPacket) -> Iterator[DeskCheckpoint]:
        try:
            import fcntl
        except ImportError:
            raise DeskCheckpointError(
                "Desk journals require local advisory file locking."
            ) from None
        try:
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError:
            raise DeskCheckpointError("Desk journal must be a private regular file.") from None
        with os.fdopen(fd, "r+b") as file:
            details = os.fstat(fd)
            if (
                not stat.S_ISREG(details.st_mode)
                or details.st_uid != os.geteuid()
                or details.st_mode & 0o077
                or details.st_nlink != 1
            ):
                raise DeskCheckpointError("Desk journal must be a private regular file.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise DeskCheckpointError("Another process is using this desk journal.") from None
            except OSError:
                raise DeskCheckpointError("Desk journal could not be locked.") from None
            if details.st_size == 0:
                # A first model claim is durable only if the directory entry also survives.
                directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            journal = cls(file, packet)
            journal._read()
            if journal._pending is not None:
                raise DeskCheckpointError(
                    "A previous model stage is uncertain; it will not be reissued."
                )
            yield journal

    def _read(self) -> None:
        payload = self._file.read(_MAX_FILE_BYTES + 1)
        if not payload:
            return
        if len(payload) > _MAX_FILE_BYTES or not payload.endswith(b"\n"):
            raise DeskCheckpointError(_INVALID)
        records = payload[:-1].split(b"\n")
        if len(records) > _MAX_RECORDS:
            raise DeskCheckpointError(_INVALID)
        try:
            for line in records:
                if len(line) >= _MAX_RECORD_BYTES:
                    raise ValueError(_INVALID)
                row = _Record.model_validate_json(line)
                if (
                    line != canonical_json(row).encode()
                    or row.previous_hash != self._head
                    or row.record_hash != canonical_sha256(row.model_dump(exclude={"record_hash"}))
                ):
                    raise ValueError(_INVALID)
                self._apply(row.kind, row.payload)
                self._head = row.record_hash
            self._records, self._size = len(records), len(payload)
        except (ValueError, RecursionError):
            raise DeskCheckpointError(_INVALID) from None

    def _apply(self, kind: RecordKind, payload: dict[str, object]) -> None:
        if self._final is not None:
            raise ValueError(_INVALID)
        if kind == "binding":
            if self._binding is not None:
                raise ValueError(_INVALID)
            self._binding = _Binding.model_validate(payload)
        elif self._binding is None:
            raise ValueError(_INVALID)
        elif kind == "claim":
            claim = _Claim.model_validate(payload)
            resumed = len(self._outcome)
            if (
                self._pending is not None
                or resumed >= len(_ROLES)
                or claim.role != _ROLES[resumed]
                or (resumed and self._outcome["analyst"].attempt.status != "completed")
            ):
                raise ValueError(_INVALID)
            self._pending = claim
        elif kind == "outcome":
            result = DeskStageOutcome.model_validate(payload)
            attempt = result.attempt
            if self._pending != _Claim(role=attempt.role, input_hash=attempt.input_hash):
                raise ValueError(_INVALID)
            self._outcome[attempt.role] = result
            self._pending = None
        else:
            final = DeskReceipt.model_validate_json(canonical_json(payload))
            if self._pending is not None or final.attempts != self._attempts():
                raise ValueError(_INVALID)
            verify_desk_receipt(final, self._packet)
            self._final = final

    def _attempts(self) -> tuple[DeskAttempt, ...]:
        return tuple(item.attempt for item in self._outcome.values())

    def _append(self, kind: RecordKind, payload: dict[str, object]) -> None:
        fields = {"kind": kind, "previous_hash": self._head, "payload": payload}
        # Check the data before deriving a persisted digest from it.
        self.check_sensitive(canonical_json(fields))
        digest = canonical_sha256(fields)
        data = (canonical_json(fields | {"record_hash": digest}) + "\n").encode()
        if (
            len(data) > _MAX_RECORD_BYTES
            or self._size + len(data) > _MAX_FILE_BYTES
            or self._records >= _MAX_RECORDS
        ):
            raise DeskCheckpointError("Desk journal exceeded its record budget.")
        try:
            self._apply(kind, payload)
            self._file.write(data)
            self._file.flush()
            os.fsync(self._file.fileno())
        except (OSError, ValueError, RecursionError):
            raise DeskCheckpointError(
                "Desk journal could not record a valid durable checkpoint."
            ) from None
        self._head = digest
        self._records += 1
        self._size += len(data)

    def check_sensitive(self, value: str) -> None:
        if self._is_sensitive is not None and self._is_sensitive(value):
            raise DeskCheckpointError("Desk journal cannot record credential-bearing material.")

    def bind(self, identity: dict[str, object], is_sensitive: Callable[[str], bool]) -> None:
        self._is_sensitive = is_sensitive
        self.check_sensitive(canonical_json(identity))
        self.check_sensitive(canonical_json(self._packet))
        for role in _ROLES:
            provider = identity.get(role)
            if not isinstance(provider, dict):
                raise DeskCheckpointError(_INVALID)
            self._pins[role] = (
                provider.get("provider"),
                provider.get("model"),
                provider.get("expected_model"),
            )
        fingerprint = canonical_sha256(identity)
        if self._binding is None:
            self._append("binding", {"schema_version": _SCHEMA, "fingerprint": fingerprint})
        elif fingerprint != self._binding.fingerprint:
            raise DeskCheckpointError("Desk journal binding does not match this run.")
        for attempt in self._attempts():
            self._check_attempt_identity(attempt)

    def claim(self, role: Role, input_hash: Digest) -> DeskStageOutcome | None:
        recorded = self._outcome.get(role)
        if recorded is not None:
            if recorded.attempt.input_hash != input_hash:
                raise DeskCheckpointError("Desk journal does not match this model stage.")
            return recorded
        if self._final is not None:
            raise DeskCheckpointError(_INVALID)
        self._append("claim", {"role": role, "input_hash": input_hash})
        return None

    def complete(self, attempt: DeskAttempt, reply: str | None) -> None:
        self._check_attempt_identity(attempt)
        try:
            result = DeskStageOutcome(attempt=attempt, reply=reply)
        except ValidationError:
            raise DeskCheckpointError(_INVALID) from None
        previous = self._outcome.get(attempt.role)
        if previous is None:
            self._append("outcome", result.model_dump())
        elif previous != result:
            raise DeskCheckpointError(_INVALID)

    def _check_attempt_identity(self, attempt: DeskAttempt) -> None:
        recorded = (attempt.provider, attempt.requested_model, attempt.model)
        if attempt.error == "provider_error":
            if recorded != (None, None, None) or attempt.response_hash is not None:
                raise DeskCheckpointError(_INVALID)
        elif attempt.response_hash is None or recorded != self._pins.get(attempt.role):
            raise DeskCheckpointError(_INVALID)

    def finish(self, receipt: DeskReceipt) -> DeskReceipt:
        if self._binding is None:
            raise DeskCheckpointError(
                "Desk journal requires a valid provider and policy configuration."
            )
        if self._pending is not None or receipt.attempts != self._attempts():
            raise DeskCheckpointError(_INVALID)
        if self._final is None:
            self._append("final", receipt.model_dump())
            return receipt
        transient = {"created_at", "receipt_hash"}
        if self._final.model_dump(exclude=transient) != receipt.model_dump(exclude=transient):
            raise DeskCheckpointError(_INVALID)
        return self._final
