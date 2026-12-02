"""Campaign control tests use a stub child; subprocess cancellation uses a real timer."""

import json
import os
import sys
import threading
import time
from pathlib import Path

import campaign
import pytest
from factory_engine import WaitingForWorker
from isolation import _limited_run

BASE_DIR = Path(campaign.__file__).parent
STUB = """
import argparse,hashlib,json,sqlite3,time,sys
from pathlib import Path
args=argparse.ArgumentParser()
for k in ('state','plan','exchange'): args.add_argument('--'+k,type=Path)
p,_=args.parse_known_args()
plan=json.loads(p.plan.read_text()); name=plan['ticket']
def out(obj,code=0):
    print(json.dumps(obj));sys.exit(code)
times=p.state/'times'
start=time.monotonic()
if name.startswith('wait') and not (p.exchange/'pending'/'1.json').exists():
    (p.exchange/'pending').mkdir(parents=True,exist_ok=True)
    (p.exchange/'pending'/'1.request.json').write_text('ready')
    out({'status':'blocked','waiting':{'pending':'reply needed'}},2)
if name.startswith('stall'):
    marker=Path(__import__('os').environ['AQ_FACTORY_STOP_FILE'])
    while not marker.exists(): time.sleep(.03)
    out({'status':'blocked','paused':True},2)
destination=p.state/'artifacts'/'handoff'/'1'
destination.mkdir(parents=True,exist_ok=True)
candidate=destination/'candidate.patch'
if not candidate.exists():
    time.sleep(.3)
    candidate.write_text('review me '+name)
    times.write_text(json.dumps([start,time.monotonic()]))
h=lambda b:hashlib.sha256(b).hexdigest()
receipt={'status':'ready_for_human_review','base':plan['base'],'candidate_sha256':h(name.encode()),'patch_sha256':h(candidate.read_bytes())}
r=destination/'result.json';r.write_text(json.dumps(receipt))
with sqlite3.connect(p.state/'run.db') as db:
    db.execute('CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,status,attempts,result_sha256)')
    db.execute('INSERT OR REPLACE INTO tasks VALUES(?,?,?,?)',('handoff','passed',1,h(r.read_bytes())))
if name.startswith('corrupt'): candidate.write_text('changed')
out({'status':'passed','attempts':{'handoff':1}})
"""


def planfile(root, name):
    root.mkdir(parents=True, exist_ok=True)
    data = json.loads((BASE_DIR / "starter.plan.json").read_text())
    data["ticket"] = name
    data["reads"] = [{"path": "aegis/common.py", "start": 1, "end": 2}]
    data["sources"] = "sources.json"
    data["contract"] = "contract.md"
    (root / "sources.json").write_text("[]")
    (root / "contract.md").write_text("Test specification.")
    for task in data["tasks"]:
        if task["role"] == "build":
            task["owns"] = ["aegis/" + name + ".py"]
        if task["role"] == "test":
            task["owns"] = ["tests/" + name + ".py"]
    path = root / (name + ".json")
    path.write_text(json.dumps(data))
    return path


def conf(tmp, names, *extra):
    state = tmp / "campaign"
    repo = tmp / "repo"
    repo.mkdir(exist_ok=True)
    paths = [planfile(tmp / "plans", n) for n in names]
    stub = tmp / "child.py"
    stub.write_text(STUB)
    args = campaign.parser().parse_args(
        [
            "--repo",
            str(repo),
            "--state",
            str(state),
            "--plans",
            *[str(p) for p in paths],
            "--max-tickets",
            "2",
            "--jobs",
            "3",
            *extra,
        ]
    )
    return args, stub, paths


def test_parallelism_verified_queue_and_manifest_resume(tmp_path):
    args, stub, paths = conf(tmp_path, ["ticketA", "ticketB", "ticketC"])
    result = campaign.execute(args, child_script=stub)
    assert result["worker_slots"] == 6 and len(result["review_queue"]) == 3
    assert result["status"] == "ready_for_human_review"
    times = [
        json.loads((args.state / "tickets" / name / "times").read_text())
        for name in ("ticketA", "ticketB", "ticketC")
    ]
    assert max(t[0] for t in times[:2]) < min(t[1] for t in times[:2])
    assert times[2][0] >= min(t[1] for t in times[:2])
    first = Path(result["review_queue"][0]["patch"]).stat().st_mtime_ns
    assert campaign.execute(args, child_script=stub) == result
    assert Path(result["review_queue"][0]["patch"]).stat().st_mtime_ns == first
    (paths[0].parent / "contract.md").write_text("Changed")
    with pytest.raises(ValueError, match="manifest changed"):
        campaign.execute(args, child_script=stub)


def test_conflicting_files_inputs_and_cross_ticket_dependencies_reject_prelaunch(
    tmp_path,
):
    args, stub, (_a, b) = conf(tmp_path, ["first", "second"])
    original = json.loads(b.read_text())
    for mode in ("write", "read", "depends", "base"):
        data = json.loads(json.dumps(original))
        if mode == "write":
            data["tasks"][1]["owns"] = ["aegis/first.py"]
        if mode == "read":
            data["reads"][0]["path"] = "aegis/first.py"
        if mode == "depends":
            data["depends_on_tickets"] = ["first"]
        if mode == "base":
            data["base"] = "f" * 40
        b.write_text(json.dumps(data))
        with pytest.raises(ValueError):
            campaign.execute(args, child_script=stub)
        assert not args.state.exists()


def test_watch_releases_waiter_and_rejects_tampered_patch(tmp_path):
    args, stub, _paths = conf(
        tmp_path, ["waitA", "corruptB"], "--watch", "--deadline", "5"
    )
    folder = args.state / "exchange" / "waitA" / "pending"

    def respond():
        deadline = time.monotonic() + 4
        while not (folder / "1.request.json").exists() and time.monotonic() < deadline:
            time.sleep(0.025)
        (folder / "1.json").write_text("answer")

    t = threading.Thread(target=respond)
    t.start()
    try:
        out = campaign.execute(args, child_script=stub)
    finally:
        t.join(timeout=4)
    assert out["status"] == "failed"
    assert out["tickets"]["waitA"]["status"] == "ready_for_human_review"
    assert "failed verification" in out["tickets"]["corruptB"]["diagnostic"]
    assert len(out["review_queue"]) == 1


def test_deadline_and_stop_file_preserve_child_directory(tmp_path):
    args, stub, _paths = conf(tmp_path, ["stallA"], "--deadline", "1")
    started = time.monotonic()
    result = campaign.execute(args, child_script=stub)
    assert result["status"] == "deadline" and time.monotonic() - started < 4
    assert not (args.state / "tickets" / "stallA" / "STOP").exists()
    (args.state / "STOP").touch()
    result = campaign.execute(args, child_script=stub)
    assert result["status"] == "paused"
    assert result["tickets"]["stallA"]["status"] == "pending"


def test_verifier_runs_or_times_out_and_cleans_up():
    ok = _limited_run([sys.executable, "-c", "print('done')"], 3)
    assert ok["exit_code"] == 0 and "done" in ok["output_tail"]
    called = []
    with pytest.raises(TimeoutError, match="verification exceeded"):
        _limited_run(
            [sys.executable, "-c", "import time; time.sleep(8)"],
            0,
            cleanup=lambda: called.append(True),
        )
    assert called == [True]


def test_verifier_campaign_cancellation_kills_active_group_and_runs_cleanup(
    tmp_path, monkeypatch
):
    marker = tmp_path / "STOP"
    pid = tmp_path / "pid"
    monkeypatch.setenv("AQ_FACTORY_STOP_FILE", str(marker))

    def cancel():
        until = time.monotonic() + 4
        while not pid.exists() and time.monotonic() < until:
            time.sleep(0.025)
        marker.touch()

    t = threading.Thread(target=cancel)
    t.start()
    cleaned = []
    try:
        with pytest.raises(WaitingForWorker, match="campaign"):
            _limited_run(
                [
                    sys.executable,
                    "-c",
                    "import os,sys,time,pathlib; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(8)",
                    str(pid),
                ],
                5,
                cleanup=lambda: cleaned.append(True),
            )
    finally:
        t.join(timeout=4)
    assert cleaned == [True]
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)
