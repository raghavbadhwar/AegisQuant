"""Exercise the journal through the public model-desk CLI without network access."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread

import pytest

from aegis.contracts import RunMode, canonical_json
from aegis.harness import model_desk as desk
from aegis.harness.desk_contracts import DeskAnswer, DeskEvidence, DeskPacket
from aegis.harness.desk_learning import approve_desk_policy, learn_desk_policy
from aegis.harness.desk_learning_demo import synthetic_split
from aegis.harness.desk_provider import DeskModelProvider, DeskModelProviderError, DeskModelResponse
from apps import model_desk as cli

_AS_OF = datetime(2025, 7, 1, 20, tzinfo=UTC)
_ANALYST = "journal-analyst"
_REVIEWER = "journal-reviewer"
_QUOTE = "Reported inventory was 120 USD."
_CONTEXT = "Eligible unquoted journal fixture context 3685."
_FUTURE = "Future-only journal fixture context 7984."
_REASON = "Independent journal reviewer verified the exact quote."
_CREDENTIAL = "dummy-private-journal-key-0641"
_ROTATED_CREDENTIAL = "rotated-dummy-private-journal-key-3705"


class _Interrupted(KeyboardInterrupt):
    pass


def _row(source_id: str, text: str, available_at: datetime = _AS_OF) -> DeskEvidence:
    return DeskEvidence(
        source_id=source_id,
        text=text,
        available_at=available_at,
        content_hash=sha256(text.encode()).hexdigest(),
    )


@pytest.fixture
def packet(tmp_path: Path) -> tuple[DeskPacket, Path]:
    evidence = DeskPacket(
        question="What was reported inventory?",
        as_of=_AS_OF,
        dataset_kind="synthetic",
        evidence=(
            _row("inventory", _QUOTE),
            _row("unquoted", _CONTEXT),
            _row("future", _FUTURE, _AS_OF + timedelta(minutes=1)),
        ),
    )
    path = tmp_path / "packet.json"
    path.write_text(canonical_json(evidence), encoding="utf-8")
    return evidence, path


@pytest.fixture
def journal(tmp_path: Path) -> Path:
    directory = tmp_path / "journal-state"
    directory.mkdir()
    return directory / "review.journal"


@pytest.fixture(autouse=True)
def _configure_models(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "AEGIS_DESK_EXPECTED_MODEL",
        "AEGIS_DESK_REVIEWER_EXPECTED_MODEL",
        "AEGIS_DESK_POLICY_RELEASE",
        "AEGIS_DESK_BASE_URL",
        "AEGIS_DESK_RESPONSE_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AEGIS_DESK_PROVIDER", "local")
    monkeypatch.setenv("AEGIS_DESK_MODEL", _ANALYST)
    monkeypatch.setenv("AEGIS_DESK_REVIEWER_MODEL", _REVIEWER)


def _mock_models(
    monkeypatch: pytest.MonkeyPatch,
    *,
    before_reply: Callable[[str], None] | None = None,
) -> list[str]:
    calls: list[str] = []

    def complete(
        self: DeskModelProvider,
        *,
        system: str,
        user: str,
        max_tokens: int = 384,
        mode: RunMode = "live_research",
    ) -> DeskModelResponse:
        assert system and max_tokens > 0 and mode == "live_research"
        assert _QUOTE in user and _FUTURE not in user
        calls.append(self.model_id)
        payload = json.loads(user)
        if before_reply is not None:
            before_reply(self.model_id)
        if self.model_id == _REVIEWER:
            assert payload["candidate"]["findings"][0]["text"] == _QUOTE
            output = {"accepted": True, "reason": _REASON}
        else:
            assert self.model_id == _ANALYST
            output = {
                "status": "answered",
                "findings": [
                    {"text": _QUOTE, "citations": [{"source_id": "inventory", "quote": _QUOTE}]},
                ],
            }
        return DeskModelResponse(
            content=canonical_json(output),
            provider=self.provider,
            requested_model=self.model_id,
            actual_model=self.expected_model,
            prompt_tokens=25,
            completion_tokens=9,
            total_tokens=34,
        )

    monkeypatch.setattr(DeskModelProvider, "complete", complete)
    return calls


def _run(packet_path: Path, output: Path, journal_path: Path | None = None) -> int:
    args = ["run", "--packet", str(packet_path), "--out", str(output)]
    if journal_path is not None:
        args.extend(["--journal", str(journal_path)])
    return cli.main(args)


def _interrupt_after_analyst(
    monkeypatch: pytest.MonkeyPatch, path: Path, output: Path, journal: Path
) -> None:
    from aegis.harness.desk_checkpoint import DeskCheckpoint

    complete = DeskCheckpoint.complete

    def stop(checkpoint: DeskCheckpoint, attempt: desk.DeskAttempt, reply: object) -> None:
        complete(checkpoint, attempt, reply)
        if attempt.role == "analyst" and reply is not None:
            raise _Interrupted

    with monkeypatch.context() as local:
        local.setattr(DeskCheckpoint, "complete", stop)
        with pytest.raises(_Interrupted):
            _run(path, output, journal)
    assert not output.exists()


def _refuse(packet_path: Path, output: Path, journal_path: Path) -> None:
    with pytest.raises(SystemExit) as refused:
        _run(packet_path, output, journal_path)
    assert refused.value.code == 2


def test_resumes_only_reviewer_then_reexports_original_receipt_after_output_failure(
    tmp_path: Path,
    packet: tuple[DeskPacket, Path],
    journal: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evidence, path = packet
    order: list[str] = []
    calls = _mock_models(monkeypatch, before_reply=order.append)
    out = tmp_path / "receipt.json"
    _interrupt_after_analyst(monkeypatch, path, out, journal)
    assert calls == [_ANALYST]

    verify = desk.verify_desk_answer
    staged: list[str] = []

    def recheck(packet: DeskPacket, answer: DeskAnswer) -> None:
        verify(packet, answer)
        order.append("verified")

    def fail_publication(path: Path, payload: str) -> None:
        staged.append(payload)
        raise OSError("Fixture output failed")

    with monkeypatch.context() as local:
        local.setattr(desk, "verify_desk_answer", recheck)
        local.setattr(cli, "_write_new", fail_publication)
        _refuse(path, out, journal)
    assert not out.exists()
    assert calls == [_ANALYST, _REVIEWER]
    assert order.index("verified") < order.index(_REVIEWER)
    assert len(staged) == 1

    assert _run(path, out, journal) == 0
    saved = out.read_text(encoding="utf-8")
    assert saved == staged[0]
    receipt = desk.DeskReceipt.model_validate_json(saved)
    desk.verify_desk_receipt(receipt, evidence)
    assert receipt.status == "reviewed"
    assert [attempt.model for attempt in receipt.attempts] == [_ANALYST, _REVIEWER]
    assert receipt.withheld_source_ids == ("future",)

    exported = tmp_path / "exported.json"
    assert _run(path, exported, journal) == 0
    assert exported.read_bytes() == out.read_bytes()
    _refuse(path, out, journal)
    assert out.read_text(encoding="utf-8") == saved
    assert calls == [_ANALYST, _REVIEWER]


def test_interruption_during_provider_call_remains_uncertain_on_reopen(
    tmp_path: Path,
    packet: tuple[DeskPacket, Path],
    journal: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def interrupt(role: str) -> None:
        assert role == _ANALYST
        raise _Interrupted

    calls = _mock_models(monkeypatch, before_reply=interrupt)
    out = tmp_path / "uncertain.json"
    with pytest.raises(_Interrupted):
        _run(packet[1], out, journal)
    assert calls == [_ANALYST] and not out.exists()

    reopened = _mock_models(monkeypatch)
    _refuse(packet[1], out, journal)
    assert not reopened and not out.exists()


def test_overlapping_cli_uses_do_not_duplicate_a_provider_call(
    tmp_path: Path,
    packet: tuple[DeskPacket, Path],
    journal: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claimed, finish = Event(), Event()

    def hold_analyst(role: str) -> None:
        if role == _ANALYST:
            claimed.set()
            assert finish.wait(timeout=3)

    calls = _mock_models(monkeypatch, before_reply=hold_analyst)
    outcomes: dict[Path, int | BaseException] = {}
    first, second = tmp_path / "first.json", tmp_path / "second.json"

    def execute(output: Path) -> None:
        try:
            outcomes[output] = _run(packet[1], output, journal)
        except SystemExit as refused:
            outcomes[output] = refused.code
        except BaseException as unexpected:
            outcomes[output] = unexpected

    owner = Thread(target=execute, args=(first,), daemon=True)
    visitor = Thread(target=execute, args=(second,), daemon=True)
    owner.start()
    try:
        assert claimed.wait(timeout=3), outcomes
        visitor.start()
        visitor.join(timeout=0.15)
    finally:
        finish.set()
    owner.join(timeout=3)
    visitor.join(timeout=3)
    assert outcomes[first] == 0
    assert outcomes[second] in (0, 2), outcomes
    assert calls == [_ANALYST, _REVIEWER]
    if outcomes[second] == 0:
        assert second.read_bytes() == first.read_bytes()
    else:
        assert not second.exists()


@pytest.mark.parametrize("change", ("packet", "analyst", "reviewer", "endpoint", "mode", "policy"))
def test_resume_rejects_binding_changes_before_provider_access(
    tmp_path: Path,
    packet: tuple[DeskPacket, Path],
    journal: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    evidence, path = packet
    calls = _mock_models(monkeypatch)
    out = tmp_path / "receipt.json"
    _interrupt_after_analyst(monkeypatch, path, out, journal)

    with monkeypatch.context() as changed:
        different = path
        if change == "packet":
            different = tmp_path / "changed-packet.json"
            different.write_text(
                canonical_json(evidence.model_copy(update={"question": "What changed?"})),
                encoding="utf-8",
            )
        elif change == "policy":
            report = learn_desk_policy(
                synthetic_split(1, "discovery", missing_citation=False),
                synthetic_split(2, "holdout", missing_citation=False),
            )
            release = tmp_path / "activated-policy.json"
            release.write_text(
                canonical_json(approve_desk_policy(report, "operator", _AS_OF)), encoding="utf-8"
            )
            changed.setenv("AEGIS_DESK_POLICY_RELEASE", str(release))
        else:
            name, value = {
                "analyst": ("AEGIS_DESK_MODEL", "changed-analyst"),
                "reviewer": ("AEGIS_DESK_REVIEWER_MODEL", "changed-reviewer"),
                "endpoint": ("AEGIS_DESK_BASE_URL", "http://127.0.0.1:18061/v1"),
                "mode": ("AEGIS_DESK_RESPONSE_MODE", "selection-v1"),
            }[change]
            changed.setenv(name, value)
        _refuse(different, out, journal)
    assert calls == [_ANALYST] and not out.exists()
    assert _run(path, out, journal) == 0
    assert calls == [_ANALYST, _REVIEWER]


def test_journal_keeps_credentials_and_raw_packet_out_and_rejects_corruption(
    tmp_path: Path,
    packet: tuple[DeskPacket, Path],
    journal: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = _mock_models(monkeypatch)
    monkeypatch.setenv("AEGIS_DESK_PROVIDER", "nvidia")
    monkeypatch.setenv("NVIDIA_API_KEY", _CREDENTIAL)
    out = tmp_path / "receipt.json"
    assert _run(packet[1], out, journal) == 0

    monkeypatch.setenv("NVIDIA_API_KEY", _ROTATED_CREDENTIAL)
    reopened = tmp_path / "rotated-key-export.json"
    assert _run(packet[1], reopened, journal) == 0
    assert calls == [_ANALYST, _REVIEWER] and reopened.read_bytes() == out.read_bytes()
    capsys.readouterr()

    files = [item for item in journal.parent.rglob("*") if item.is_file()]
    assert files
    for item in files:
        assert not (item.stat().st_mode & 0o077)
        raw = item.read_bytes()
        assert not any(
            marker.encode() in raw
            for marker in (_CREDENTIAL, _ROTATED_CREDENTIAL, _CONTEXT, _FUTURE)
        )
    marker = _REASON.encode()
    target = next((item for item in files if marker in item.read_bytes()), None)
    if target is None:
        target = journal if journal.is_file() else files[0]
        target.write_bytes(b"Invalid journal fixture contents")
    else:
        target.write_bytes(target.read_bytes().replace(marker, b"X" + marker[1:], 1))

    denied = tmp_path / "corrupt-export.json"
    _refuse(packet[1], denied, journal)
    assert calls == [_ANALYST, _REVIEWER] and not denied.exists()
    rendered = capsys.readouterr()
    assert not any(
        marker in rendered.out + rendered.err
        for marker in (_REASON, _CREDENTIAL, _ROTATED_CREDENTIAL)
    )


def test_completed_provider_failure_reexports_with_original_status_and_attempt(
    tmp_path: Path,
    packet: tuple[DeskPacket, Path],
    journal: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(role: str) -> None:
        if role == _REVIEWER:
            raise DeskModelProviderError("timeout", "Untrusted fixture provider error")

    calls = _mock_models(monkeypatch, before_reply=fail)
    failed = tmp_path / "failed.json"
    assert _run(packet[1], failed, journal) == 1
    receipt = desk.DeskReceipt.model_validate_json(failed.read_bytes())
    desk.verify_desk_receipt(receipt, packet[0])
    assert receipt.error == "provider_error"
    assert [attempt.status for attempt in receipt.attempts] == ["completed", "failed"]
    assert receipt.attempts[-1].provider_code == "timeout"
    assert calls == [_ANALYST, _REVIEWER]

    calls_after = _mock_models(monkeypatch)
    replay = tmp_path / "replayed-failure.json"
    assert _run(packet[1], replay, journal) == 1
    assert not calls_after and replay.read_bytes() == failed.read_bytes()


def test_run_without_journal_still_invokes_both_configured_roles(
    tmp_path: Path, packet: tuple[DeskPacket, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _mock_models(monkeypatch)
    out = tmp_path / "plain-receipt.json"
    assert _run(packet[1], out) == 0
    receipt = desk.DeskReceipt.model_validate_json(out.read_bytes())
    desk.verify_desk_receipt(receipt, packet[0])
    assert receipt.status == "reviewed" and calls == [_ANALYST, _REVIEWER]
