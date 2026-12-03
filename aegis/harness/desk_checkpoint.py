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
from aegis.harness.desk_contracts import (
    DeskAnswer,
    DeskPacket,
    DeskReview,
    Digest,
    verify_desk_answer,
)
from aegis.harness.desk_selection import (
    Alias,
    SelectionCatalog,
    build_selection_catalog,
    parse_selection,
    parse_selection_review,
)
from aegis.harness.model_desk import (
    DeskAttempt,
    DeskReceipt,
    ResponseMode,
    Role,
    _invocation_input,
    _no_evidence,
    _verify_attempt_output_budget,
    failed_desk_receipt,
    verify_desk_receipt,
)

_MAX_RECORDS = 6
_MAX_RECORD_BYTES = 256 * 1024
MAX_CHECKPOINT_BYTES = 512 * 1024
_SCHEMA = "aegis-desk-checkpoint-v1"
_ROLES: tuple[Role, ...] = ("analyst", "reviewer")
_INVALID = "Desk journal state failed integrity validation."

RecordKind = Literal["reservation", "binding", "claim", "outcome", "final"]


class DeskCheckpointError(RuntimeError):
    """A safe failure with no request, model output or configuration detail."""


class _CheckModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class _Binding(_CheckModel):
    schema_version: Literal["aegis-desk-checkpoint-v1"]
    fingerprint: Digest


class _TerminalBinding(_Binding):
    response_mode: ResponseMode
    policy_release_hash: Digest | None


class _Reservation(_CheckModel):
    association: Digest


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


class _TerminalReplay:
    """Check the transcript using the frozen packet, without model access."""

    def __init__(self, packet: DeskPacket, binding: _TerminalBinding) -> None:
        self._packet = packet
        self._binding = binding
        self._payload: dict[str, object] | None = None
        self._catalog: SelectionCatalog | None = None
        self._aliases: tuple[Alias, ...] | None = None
        self._proposal: DeskAnswer | None = None
        self._review: DeskReview | None = None

    def _analyst_payload(self) -> dict[str, object]:
        eligible = self._packet.eligible()
        if not eligible:
            raise ValueError(_INVALID)
        if self._binding.response_mode != "full-quote":
            self._catalog = build_selection_catalog(self._packet)
            return self._catalog.payload(self._packet)
        return {
            "question": self._packet.question,
            "as_of": self._packet.as_of.isoformat(),
            "evidence": [
                {
                    "source_id": item.source_id,
                    "available_at": item.available_at.isoformat(),
                    "text": item.text,
                }
                for item in eligible
            ],
        }

    def check_claim(self, claim: _Claim) -> None:
        if claim.role == "analyst":
            self._payload = payload = self._analyst_payload()
        else:
            if (
                self._payload is None
                or self._proposal is None
                or self._proposal.status != "answered"
            ):
                raise ValueError(_INVALID)
            if self._catalog is not None:
                payload = self._payload | {"selected": self._aliases}
            else:
                payload = self._payload | {"candidate": self._proposal.model_dump(mode="json")}
        *_, expected = _invocation_input(claim.role, payload, self._binding.response_mode)
        if claim.input_hash != expected:
            raise ValueError(_INVALID)

    def check_outcome(self, outcome: DeskStageOutcome) -> None:
        _verify_attempt_output_budget(outcome.attempt, self._binding.response_mode)
        reply = outcome.reply
        if reply is None:
            return
        if outcome.attempt.role == "analyst":
            if self._catalog is None:
                self._proposal = DeskAnswer.model_validate_json(reply)
                normalized = canonical_json(self._proposal)
            else:
                self._aliases = parse_selection(reply)
                self._proposal = self._catalog.expand(self._aliases)
                normalized = canonical_json({"select": self._aliases})
            verify_desk_answer(self._packet, self._proposal)
        elif self._catalog is None:
            self._review = DeskReview.model_validate_json(reply)
            normalized = canonical_json(self._review)
        else:
            self._review = parse_selection_review(reply)
            normalized = canonical_json({"accept": self._review.accepted})
        if normalized != reply:
            raise ValueError(_INVALID)

    def check_final(self, receipt: DeskReceipt) -> None:
        selection = receipt.selection
        compact = self._binding.response_mode != "full-quote"
        application = receipt.policy_application
        if (
            compact != (selection is not None)
            or (
                selection is not None
                and (
                    selection.protocol != self._binding.response_mode
                    or selection.selected_aliases != self._aliases
                )
            )
            or receipt.review != self._review
        ):
            raise ValueError(_INVALID)
        if not receipt.attempts:
            # Standard receipt verification independently reproduces a compact catalog failure.
            if self._packet.eligible():
                if not compact or receipt.error != "selection_evidence":
                    raise ValueError(_INVALID)
            elif (
                receipt.status != "abstained"
                or receipt.answer != _no_evidence(self._packet, self._binding.response_mode).answer
            ):
                raise ValueError(_INVALID)
        elif receipt.attempts[-1].status == "failed":
            if self._review is not None or application is not None:
                raise ValueError(_INVALID)
        elif self._review is None:
            if (
                self._proposal is None
                or self._proposal.status != "abstained"
                or receipt.answer != self._proposal
            ):
                raise ValueError(_INVALID)
        elif not self._review.accepted:
            if receipt.answer != DeskAnswer(status="abstained", reason=self._review.reason):
                raise ValueError(_INVALID)
        elif self._binding.policy_release_hash is None:
            if application is not None or receipt.answer != self._proposal:
                raise ValueError(_INVALID)
        elif (
            application is None
            or application.release_hash != self._binding.policy_release_hash
            or application.reviewed_proposal != self._proposal
        ):
            raise ValueError(_INVALID)


class _Record(_CheckModel):
    kind: RecordKind
    previous_hash: Digest | None
    payload: dict[str, object]
    record_hash: Digest


@contextmanager
def _locked_file(path: Path, *, create: int = 0, read_only: bool = False) -> Iterator[BinaryIO]:
    try:
        import fcntl
    except ImportError:
        raise DeskCheckpointError("Desk journals require local advisory file locking.") from None
    try:
        access = os.O_RDONLY if read_only else os.O_RDWR
        fd = os.open(path, create | access | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except FileExistsError:
        # Only an exclusive reservation attempts to create a new entry.
        if create & os.O_EXCL:
            raise
        raise DeskCheckpointError("Desk journal must be a private regular file.") from None
    except OSError:
        raise DeskCheckpointError("Desk journal must be a private regular file.") from None
    with os.fdopen(fd, "rb" if read_only else "r+b") as file:
        details = os.fstat(fd)
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid != os.geteuid()
            or details.st_mode & 0o077
            or details.st_nlink != 1
        ):
            raise DeskCheckpointError("Desk journal must be a private regular file.")
        try:
            lock = fcntl.LOCK_SH if read_only else fcntl.LOCK_EX
            fcntl.flock(fd, lock | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeskCheckpointError("Another process is using this desk journal.") from None
        except OSError:
            raise DeskCheckpointError("Desk journal could not be locked.") from None
        if create and details.st_size == 0:
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        yield file


class DeskCheckpoint:
    """An append-only journal. One owner holds the same inode until output publication."""

    def __init__(
        self, file: BinaryIO, packet: DeskPacket, association: Digest | None = None
    ) -> None:
        self._file = file
        self._packet = packet
        self._association = association
        self._reserved = False
        self._max_records = _MAX_RECORDS + int(association is not None)
        self._binding: _Binding | None = None
        self._terminal_replay: _TerminalReplay | None = None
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
    def open(
        cls, path: Path, packet: DeskPacket, *, association: Digest | None = None
    ) -> Iterator[DeskCheckpoint]:
        # A terminal journal must already exist under its indexed operation.
        with _locked_file(path, create=os.O_CREAT if association is None else 0) as file:
            journal = cls(file, packet, association)
            journal._read()
            if journal._pending is not None:
                raise DeskCheckpointError(
                    "A previous model stage is uncertain; it will not be reissued."
                )
            yield journal

    @classmethod
    def reserve(cls, path: Path, packet: DeskPacket, *, association: Digest) -> None:
        """Reserve an unindexed operation while its database write lock is held."""
        try:
            with _locked_file(path, create=os.O_CREAT | os.O_EXCL) as file:
                cls(file, packet, association)._append("reservation", {"association": association})
        except FileExistsError:
            # A process may have died between the journal fsync and database commit.
            with _locked_file(path) as file:
                journal = cls(file, packet, association)
                journal._read()
                if journal._records != 1:
                    raise DeskCheckpointError(_INVALID) from None

    @classmethod
    def inspect(cls, path: Path, packet: DeskPacket, *, association: Digest) -> DeskReceipt | None:
        """Verify an existing terminal journal offline, including a valid uncertain tail."""
        with _locked_file(path, read_only=True) as file:
            journal = cls(file, packet, association)
            journal._read()
            return journal.final_receipt

    @property
    def final_receipt(self) -> DeskReceipt | None:
        return self._final

    def _read(self) -> None:
        payload = self._file.read(MAX_CHECKPOINT_BYTES + 1)
        if not payload:
            if self._association is not None:
                raise DeskCheckpointError(_INVALID)
            return
        if len(payload) > MAX_CHECKPOINT_BYTES or not payload.endswith(b"\n"):
            raise DeskCheckpointError(_INVALID)
        records = payload[:-1].split(b"\n")
        if len(records) > self._max_records:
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
        if kind == "reservation":
            reservation = _Reservation.model_validate(payload)
            if self._head is not None or reservation.association != self._association:
                raise ValueError(_INVALID)
            self._reserved = True
        elif self._association is not None and not self._reserved:
            raise ValueError(_INVALID)
        elif kind == "binding":
            if self._binding is not None:
                raise ValueError(_INVALID)
            if self._reserved:
                terminal_binding = _TerminalBinding.model_validate(payload)
                self._binding = terminal_binding
                self._terminal_replay = _TerminalReplay(self._packet, terminal_binding)
            else:
                self._binding = _Binding.model_validate(payload)
        elif kind == "final":
            final = DeskReceipt.model_validate_json(canonical_json(payload))
            if (
                self._pending is not None
                or final.attempts != self._attempts()
                or (self._binding is None and not self._unbound_terminal_failure(final))
            ):
                raise ValueError(_INVALID)
            verify_desk_receipt(final, self._packet)
            if self._terminal_replay is not None:
                self._terminal_replay.check_final(final)
            self._final = final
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
            if self._terminal_replay is not None:
                self._terminal_replay.check_claim(claim)
            self._pending = claim
        elif kind == "outcome":
            result = DeskStageOutcome.model_validate(payload)
            attempt = result.attempt
            if self._pending != _Claim(role=attempt.role, input_hash=attempt.input_hash):
                raise ValueError(_INVALID)
            if self._terminal_replay is not None:
                self._terminal_replay.check_outcome(result)
            self._outcome[attempt.role] = result
            self._pending = None

    def _unbound_terminal_failure(self, receipt: DeskReceipt) -> bool:
        if not self._reserved:
            return False
        match receipt.error:
            case "response_configuration" if receipt.selection is not None:
                return False
            case (
                "provider_configuration"
                | "policy_configuration"
                | "response_configuration" as error
            ):
                return (
                    receipt.answer
                    == failed_desk_receipt(self._packet, error, selection=receipt.selection).answer
                )
            case _:
                return False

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
            or self._size + len(data) > MAX_CHECKPOINT_BYTES
            or self._records >= self._max_records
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
        data: dict[str, object] = {
            "schema_version": _SCHEMA,
            "fingerprint": canonical_sha256(identity),
        }
        if self._reserved:
            data.update(
                response_mode=identity.get("response_mode"),
                policy_release_hash=identity.get("policy"),
            )
        if self._binding is None:
            self._append("binding", data)
        elif data != self._binding.model_dump():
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
        if self._binding is None and not self._unbound_terminal_failure(receipt):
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
