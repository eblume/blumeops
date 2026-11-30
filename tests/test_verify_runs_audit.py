"""verify-runs must not close an approval that a run didn't honour.

The audit compares the warrant record against *itself* — the bound `sha` versus
the `inputs` actually dispatched. It deliberately does NOT compare the run's
`head_sha`: a dispatched run's head_sha is main's tip at dispatch time, not the
payload, so that comparison would fail every honest approval filed before main
moved on. That was the bug PR #523 fixed by recording attribution instead of
inferring it, and `match_run` still carries the warning.

test_the_bug_case is the regression that matters: warrant #22, bound to
bcb2b55, dispatched with no `ref` at all, built main, and reported success.
"""

import importlib.machinery
import importlib.util
import json
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
BINDINGS = {"deploy-fly.yaml": "revision", "argocd-deploy.yaml": "revision"}
SHA = "bcb2b55" + "0" * 33
MAIN_TIP = "1cb0a61" + "0" * 33


def _load(name: str):
    loader = importlib.machinery.SourceFileLoader(
        name.replace("-", "_"), str(ROOT / "mise-tasks" / name)
    )
    spec = importlib.util.spec_from_loader(name.replace("-", "_"), loader)
    if spec is None:
        raise RuntimeError("could not build an import spec")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


verify_runs = _load("verify-runs")
request_run = _load("request-run")


@pytest.fixture(autouse=True)
def _direct_path(monkeypatch):
    """These audits exercise the direct (heph + forge token) path; a pod shell
    exporting TALOS_BROKER_* would otherwise send main() down the broker skip."""
    monkeypatch.delenv("TALOS_BROKER_URL", raising=False)
    monkeypatch.delenv("TALOS_BROKER_TOKEN", raising=False)


def rec(action: str, sha: str, inputs: dict) -> dict:
    """A row as GET /api/requests returns it — `inputs` is the raw JSON text
    of the DB column, not a decoded dict."""
    return {"action": action, "sha": sha, "inputs": json.dumps(inputs)}


def test_the_bug_case_missing_binding_input():
    """warrant #22 / run 742: no `ref`, so CI checked out main and succeeded.
    build-container is retired; the same hole is exercised on deploy-fly's
    revision binding — missing the bound input means it ran against main, not
    the bound SHA."""
    why = verify_runs.binding_mismatch(rec("deploy-fly.yaml", SHA, {}), BINDINGS)
    assert why is not None
    assert "no 'revision' input" in why


def test_matching_binding_is_clean():
    assert (
        verify_runs.binding_mismatch(
            rec(
                "argocd-deploy.yaml",
                SHA,
                {"app": "grafana-ringtail", "revision": SHA},
            ),
            BINDINGS,
        )
        is None
    )


def test_declared_revision_record_is_clean():
    """`revision=declared` binds the approval to the blumeops commit that
    declares the revision, not a payload: nothing in the record to compare,
    and the workflow's run-time guard is the check this audit cannot see."""
    assert (
        verify_runs.binding_mismatch(
            rec(
                "argocd-deploy.yaml",
                SHA,
                {"app": "external-secrets-crds-ringtail", "revision": "declared"},
            ),
            BINDINGS,
        )
        is None
    )


def test_declared_on_an_action_that_does_not_admit_it_is_reported():
    why = verify_runs.binding_mismatch(
        rec("deploy-fly.yaml", SHA, {"revision": "declared"}), BINDINGS
    )
    assert why is not None


def test_declared_action_set_matches_the_policy():
    """DECLARED_REVISION_ACTIONS must be exactly the actions whose binding
    input's policy pattern admits the sentinel — the drift the constant's
    comment warns about, caught here instead of at audit time."""
    policy = yaml.safe_load((ROOT / "warrant-policy.yaml").read_text())["actions"]
    admits = set()
    for name, entry in policy.items():
        binding = (entry or {}).get("binds_sha")
        if not binding:
            continue
        pattern = ((entry or {}).get("inputs") or {}).get(binding, {}).get("pattern")
        if pattern and re.fullmatch(pattern, "declared"):
            admits.add(name)
    assert verify_runs.DECLARED_REVISION_ACTIONS == admits


def test_wrong_sha_in_binding_input():
    why = verify_runs.binding_mismatch(
        rec("deploy-fly.yaml", SHA, {"revision": MAIN_TIP}), BINDINGS
    )
    assert why is not None and "bcb2b55" in why


def test_head_sha_is_never_consulted():
    """The record alone decides. A run whose head_sha differs from the bound
    SHA is normal — main moves on between filing and dispatch."""
    clean = rec("deploy-fly.yaml", SHA, {"revision": SHA})
    clean["head_sha"] = MAIN_TIP  # what the forge would report for the run
    assert verify_runs.binding_mismatch(clean, BINDINGS) is None


def test_action_with_no_declared_binding_is_clean():
    assert (
        verify_runs.binding_mismatch(rec("some-unpoliced.yaml", SHA, {}), BINDINGS)
        is None
    )


@pytest.mark.parametrize(
    "wrec",
    [
        {"action": "deploy-fly.yaml", "sha": SHA, "inputs": "not json"},
        {"action": "deploy-fly.yaml", "sha": SHA},  # no inputs at all
    ],
)
def test_unreadable_records_are_reported_not_waved_through(wrec):
    """A row the audit cannot parse must not close its task. Closing something
    you failed to check is the failure mode this whole sweep exists to avoid —
    and it must report rather than raise, so one bad row cannot block the
    other tasks behind an exception."""
    why = verify_runs.binding_mismatch(wrec, BINDINGS)
    assert why is not None and "cannot be verified" in why


def test_empty_policy_disables_the_audit():
    """An unreadable warrant-policy degrades to no audit, never to a false
    mismatch on every task."""
    assert verify_runs.binding_mismatch(rec("deploy-fly.yaml", SHA, {}), {}) is None


# --- run attribution: warrant record vs. forge-side inference ---------------
#
# attribution() decides how an open Approve task maps to a forge run. The
# warrant record is authoritative when it exists; inference (match_run) is the
# exclusive fallback for approvals with NO warrant record. The regression that
# matters is eblume/horkos#12: request #54 was approved but never dispatched
# (warrant consumed=0, run_number=null), yet the sweep guessed run 1754 — a
# run that belonged to a different request — and reported it as a failure.
#
# run_number=null is not itself "never dispatched", though: horkos records
# four run-less shapes, and the sweep must tell them apart — status
# "dispatched" (the dispatch ran, the forge answered 204 without naming the
# run: dispatched-norun), status "dispatch_failed" (the dispatch attempt
# failed: the warrant note carries the reason), status "voided" (the
# request's reason to exist went away — settled, closes with void_reason),
# and every other status (approved/denied/superseded: never dispatched,
# with the warrant note's "not dispatched: {reason}" surfaced when horkos
# recorded one, eblume/horkos#13).

FILED_AT_MS = 1_799_107_200_000  # 2027-01-05T00:00:00Z; match_run divides by 1000


def task_row(
    workflow: str = "deploy-fly.yaml",
    sha: str = SHA,
    pr: str = "707",
    created_at: int = FILED_AT_MS,
) -> dict:
    return {
        "workflow": workflow,
        "sha7": sha[:7],
        "pr": pr,
        "created_at": created_at,
    }


def run_row(
    run_number: int,
    workflow: str = "deploy-fly.yaml",
    head_sha: str = SHA,
    started: str = "2027-01-05T00:30:00+00:00",
) -> dict:
    """A workflow_dispatch run the heuristic would consider: same workflow,
    matching head_sha prefix, started after the request was filed."""
    return {
        "run_number": run_number,
        "workflow_id": workflow,
        "event": "workflow_dispatch",
        "head_sha": head_sha,
        "run_started_at": started,
    }


# --- title matching: the sweep's gate --------------------------------------
#
# request-run files one tracking task per request via `tracking_task_title`; TITLE_RE
# is the gate that makes a task visible to the sweep at all, so it must accept both
# shapes and carry the repo onto the matched task. The accepted titles below are not
# copies — they are produced by calling tracking_task_title itself, so the test pins
# the join between the producer and the gate. The reject list stays hand-written on
# purpose: those are the shapes the producer would never emit.

REQUEST_SHA = "a168059" + "0" * 33


@pytest.mark.parametrize(
    ("title", "groups"),
    [
        (
            request_run.tracking_task_title("run-script.yaml", REQUEST_SHA, 1234),
            {
                "workflow": "run-script.yaml",
                "sha7": "a168059",
                "pr": "1234",
                "pr_repo": None,
            },
        ),
        (
            request_run.tracking_task_title(
                "run-script.yaml", REQUEST_SHA, 1234, "eblume/horkos"
            ),
            {
                "workflow": "run-script.yaml",
                "sha7": "a168059",
                "pr": "1234",
                "pr_repo": "eblume/horkos",
            },
        ),
    ],
)
def test_title_re_matches_blumeops_and_cross_repo_titles(title, groups):
    m = verify_runs.TITLE_RE.match(title)
    assert m is not None
    assert m.groupdict() == groups


@pytest.mark.parametrize(
    "title",
    [
        "x Approve: run-script.yaml @ a168059 (PR #1234)",  # leading garbage: ^ anchor
        "Approve: run-script.yaml @ a168059 (PR #1234) trailing garbage",
        "Approve: run-script.yaml @ a168059 (PR #1234 (eblume-horkos))",  # not owner/name
        "Approve: run-script.yaml @ a168059 (PR #1234 (eblume/horkos)))",  # double parens
        "Approve: run-script.yaml @ a168059 ((PR #1234 (eblume/horkos)))",  # doubled open
        "Approve: run-script.yaml @ a168059 (PR #1234 (eblume/horkos) extra)",
    ],
)
def test_title_re_rejects_near_misses(title):
    assert verify_runs.TITLE_RE.match(title) is None


class _FakeListProc:
    def __init__(self, stdout):
        self.stdout = stdout
        self.stderr = ""
        self.returncode = 0


def test_open_approve_tasks_carries_repo_onto_matched_tasks(monkeypatch):
    """The gate end to end: cross-repo titles enter the sweep with pr_repo on
    the task, blumeops ones with it None, and near-misses never enter."""
    rows = [
        {
            "state": "outstanding",
            "tombstoned": False,
            "title": "Approve: run-script.yaml @ a168059 (PR #1234)",
        },
        {
            "state": "outstanding",
            "tombstoned": False,
            "title": "Approve: run-script.yaml @ a168059 (PR #1234 (eblume/horkos))",
        },
        {
            "state": "outstanding",
            "tombstoned": False,
            "title": "Approve: run-script.yaml @ a168059 (PR #1234) noise",
        },
    ]
    monkeypatch.setattr(
        verify_runs, "heph", lambda *args: _FakeListProc(json.dumps(rows))
    )

    tasks = verify_runs.open_approve_tasks()

    assert [t["pr_repo"] for t in tasks] == [None, "eblume/horkos"]
    assert [t["pr"] for t in tasks] == ["1234", "1234"]


class _TitleRecorder:
    def __init__(self):
        self.messages = []

    def print(self, *objects, **kwargs):
        self.messages.append(" ".join(str(o) for o in objects))


def _title_sweep(monkeypatch, task, runs=()):
    """One task through main(): no warrant record and no matching run, so it
    reports pending — only the console label is under test."""
    monkeypatch.setattr(verify_runs, "open_approve_tasks", lambda: [task])
    monkeypatch.setattr(verify_runs, "forge_token", lambda: "token")
    monkeypatch.setattr(verify_runs, "recent_runs", lambda client, tasks: list(runs))
    monkeypatch.setattr(verify_runs, "sha_policy", lambda client: {})
    monkeypatch.setattr(verify_runs, "warrant_requests", dict)
    monkeypatch.setattr(verify_runs, "warrant_id_for", lambda *args: None)
    recorder = _TitleRecorder()
    monkeypatch.setattr(verify_runs, "console", recorder)

    verify_runs.main(dry_run=True)
    return recorder


def test_main_labels_cross_repo_task_with_its_repo(monkeypatch):
    """A tracking task for a non-blumeops PR is labelled with its repo, so the
    PR number stays unambiguous to a human reading the sweep output."""
    task = task_row()
    task["node_id"] = "n-xrepo"
    task["pr_repo"] = "eblume/horkos"
    recorder = _title_sweep(monkeypatch, task)

    assert any("(PR #707 (eblume/horkos))" in m for m in recorder.messages)


def test_main_labels_blumeops_task_unchanged(monkeypatch):
    task = task_row()
    task["node_id"] = "n-blumeops"
    task["pr_repo"] = None
    recorder = _title_sweep(monkeypatch, task)

    assert any("(PR #707)" in m for m in recorder.messages)
    assert not any("(PR #707 (" in m for m in recorder.messages)


def test_recorded_run_number_wins_over_any_heuristic():
    """The recorded link beats inference: a newer matching run must not steal
    the approval, whatever the heuristic would have picked."""
    task = task_row()
    wrec = {"status": "approved", "run_number": 1754}
    runs = [
        run_row(1800, started="2027-02-01T00:00:00+00:00"),  # newer: inference bait
        run_row(1754),
    ]
    run, via, state = verify_runs.attribution(task, 54, wrec, runs)
    assert state == "recorded"
    assert via == "recorded: warrant #54"
    assert run is not None and run["run_number"] == 1754


def test_recorded_run_outside_window_is_pending():
    """The record names a run the sweep cannot see (older than the recent-run
    window): stay pending, and never substitute a guessed run."""
    task = task_row()
    wrec = {"status": "approved", "run_number": 2}
    run, _, state = verify_runs.attribution(task, 54, wrec, [run_row(1754)])
    assert state == "recorded"
    assert run is None


def test_pending_warrant_awaits_decision_without_inference():
    """An undecided request is pending even though the heuristic could have
    matched a run — inference must not race the human's decision."""
    task = task_row()
    wrec = {"status": "pending", "run_number": None}
    run, via, state = verify_runs.attribution(task, 54, wrec, [run_row(1754)])
    assert state == "pending"
    assert run is None and via is None


def test_approved_without_run_number_is_never_dispatched():
    """The eblume/horkos#12 regression: an approved warrant with no run number
    was never dispatched — the sweep must refuse the inference (which would
    have guessed run 1754 here, exactly the misattribution audited) and report
    'never dispatched' instead."""
    task = task_row()
    wrec = {"status": "approved", "run_number": None}  # consumed=0, never dispatched
    runs = [run_row(1754)]
    run, via, state = verify_runs.attribution(task, 54, wrec, runs)
    assert state == "never"
    assert run is None and via is None
    # prove the guess was real: the heuristic WOULD have produced run 1754
    assert verify_runs.match_run(task, runs)["run_number"] == 1754


def test_denied_without_run_number_is_never_dispatched_too():
    """Denials close the request and never dispatch; the same refusal applies —
    a denied request must not close against some unrelated run either."""
    task = task_row()
    wrec = {"status": "denied", "run_number": None}
    run, _, state = verify_runs.attribution(task, 54, wrec, [run_row(1754)])
    assert state == "never"
    assert run is None


def test_dispatched_without_run_number_is_dispatched_norun():
    """Status 'dispatched' with no run_number is NOT 'never dispatched': the
    dispatch ran and the forge answered 204 without naming the run (a
    pre-return_run_info forge / deaf forge). Labelling that 'never' inverts
    the truth. Inference stays refused even though a matching run exists — a
    human links or re-dispatches."""
    task = task_row()
    wrec = {"status": "dispatched", "run_number": None}
    runs = [run_row(1754)]
    run, via, state = verify_runs.attribution(task, 54, wrec, runs)
    assert state == "dispatched-norun"
    assert run is None and via is None
    # prove the guess was real: the heuristic WOULD have produced run 1754
    assert verify_runs.match_run(task, runs)["run_number"] == 1754


def test_dispatch_failed_is_reported_not_attributed():
    """A failed dispatch attempt is terminal — the request must not close
    against some later run, and the sweep must say the attempt failed."""
    task = task_row()
    wrec = {"status": "dispatch_failed", "run_number": None}
    run, via, state = verify_runs.attribution(task, 54, wrec, [run_row(1754)])
    assert state == "dispatch_failed"
    assert run is None and via is None


def test_never_dispatched_surfaces_noop_reason_from_note():
    """horkos appends ' | not dispatched: {reason}' to the warrant note on
    every pre-dispatch no-op (eblume/horkos#13) — that reason is exactly the
    information this audit exists to surface."""
    task = task_row()
    wrec = {
        "status": "approved",
        "run_number": None,
        "note": "Approved — go | not dispatched: no forge dispatch token configured",
    }
    run, _, state = verify_runs.attribution(task, 54, wrec, [run_row(1754)])
    assert state == "never"
    assert run is None
    assert (
        verify_runs.not_dispatched_reason(wrec["note"])
        == "no forge dispatch token configured"
    )


def test_never_dispatched_without_reason_stays_plain():
    """A run-less approved warrant whose note records no no-op (pre-#13)
    still reports 'never' — with no reason to surface."""
    task = task_row()
    wrec = {"status": "approved", "run_number": None, "note": ""}
    run, _, state = verify_runs.attribution(task, 54, wrec, [run_row(1754)])
    assert state == "never"
    assert run is None
    assert verify_runs.not_dispatched_reason(wrec["note"]) is None


@pytest.mark.parametrize("reason", ["pr-closed", "policy-retired", None])
def test_voided_without_run_number_is_voided(reason):
    """A voided request is settled, not 'never dispatched' — its reason to
    exist went away, so nothing was (or ever will be) dispatched, and
    nothing should be inferred either. The void reason travels on the
    record (eblume/horkos#35)."""
    task = task_row()
    wrec = {
        "status": "voided",
        "run_number": None,
        "void_reason": reason,
        "note": None,
    }
    runs = [run_row(1754)]
    run, via, state = verify_runs.attribution(task, 54, wrec, runs)
    assert state == "voided"
    assert run is None and via is None
    # prove the guess was real: the heuristic WOULD have produced run 1754
    assert verify_runs.match_run(task, runs)["run_number"] == 1754


@pytest.mark.parametrize(
    ("note", "reason"),
    [
        (" | not dispatched: warrant expired", "warrant expired"),
        (
            "approved by erich | not dispatched: no forge dispatch token configured",
            "no forge dispatch token configured",
        ),
        (
            " | not dispatched: disk quota | not dispatched: warrant expired",
            "warrant expired",
        ),
        (" | dispatch FAILED: 500: boom", None),  # the other family, not a no-op
        ("", None),
        (None, None),
    ],
)
def test_not_dispatched_reason_extraction(note, reason):
    assert verify_runs.not_dispatched_reason(note) == reason


@pytest.mark.parametrize(
    ("note", "detail"),
    [
        (
            "approved by erich | dispatch FAILED: 500: Internal Server Error",
            "500: Internal Server Error",
        ),
        (
            " | dispatch FAILED: ConnectError: connection refused",
            "ConnectError: connection refused",
        ),
        (" | not dispatched: dispatch disarmed", None),  # the other family
        ("", None),
        (None, None),
    ],
)
def test_dispatch_failed_detail_extraction(note, detail):
    assert verify_runs.dispatch_failed_detail(note) == detail


def test_no_warrant_record_still_uses_inference():
    """Pre-stamp tasks and warrant outages have no record at all — the
    forge-side heuristic stays, marked as inferred. Unchanged behavior."""
    task = task_row()
    run, via, state = verify_runs.attribution(task, None, None, [run_row(1754)])
    assert state == "inferred"
    assert via == "inferred: newest dispatch after filing"
    assert run is not None and run["run_number"] == 1754


def test_no_warrant_record_and_nothing_matching_is_pending():
    task = task_row(workflow="run-script.yaml", sha=SHA)
    run, via, state = verify_runs.attribution(
        task, None, None, [run_row(1, workflow="deploy-fly.yaml")]
    )
    assert state == "inferred"
    assert run is None
    assert via == "inferred: newest dispatch after filing"


# --- the horkos fetch window and the stamped-but-missing warning -----------
#
# The two changes that close the silent-attribution hole (eblume/horkos#12's
# failure mode recurring quietly): warrant_requests must ask for the API cap
# (500, not 100), and a task whose context stamps a warrant id the (successful)
# fetch did not return must warn instead of sliding into "inferred" as if it
# had never been recorded. Behavior is unchanged — inference still runs — but
# the reversion is visible.


class _FakeProc:
    stdout = "app-pw\n"


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeOpsClient:
    """Records what warrant_requests() asks of horkos."""

    def __init__(self, requests_payload):
        self._requests_payload = requests_payload
        self.get_kwargs = {}

    def post(self, url, **kwargs):
        return _FakeResponse({"access_token": "tok"})

    def get(self, url, **kwargs):
        self.get_kwargs = kwargs
        return _FakeResponse(self._requests_payload)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_warrant_requests_asks_for_the_full_horkos_window(monkeypatch):
    """warrant_requests requests limit=500 — the API cap — not 100. A stamp
    older than the old 100-window silently vanished from the fetch, and its
    task was then inferred as if the approval had never been recorded (#12's
    failure mode recurring)."""
    monkeypatch.delenv("TALOS_BROKER_URL", raising=False)
    monkeypatch.delenv("TALOS_BROKER_TOKEN", raising=False)
    client = _FakeOpsClient([{"id": 1, "status": "approved"}])
    monkeypatch.setattr(verify_runs.subprocess, "run", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(verify_runs, "_ops_client", lambda: client)

    records = verify_runs.warrant_requests()

    assert records == {1: {"id": 1, "status": "approved"}}
    assert client.get_kwargs["params"] == {"limit": 500}


class _Recorder:
    def __init__(self):
        self.messages = []

    def print(self, *objects, **kwargs):
        self.messages.append(" ".join(str(o) for o in objects))


def test_stamped_warrant_missing_from_fetch_warns_but_still_infers(monkeypatch):
    """The fetch of the 500 newest horkos requests succeeded but returned no
    record for this task's stamped warrant id (an old warrant, or one the API
    pruned): the sweep must warn — a genuinely approved task is being
    attributed by the guesswork the record was supposed to replace — while
    inference still runs (attribution is unchanged)."""
    task = task_row()
    task["node_id"] = "n71"
    monkeypatch.setattr(verify_runs, "open_approve_tasks", lambda: [task])
    monkeypatch.setattr(verify_runs, "forge_token", lambda: "token")
    monkeypatch.setattr(
        verify_runs,
        "recent_runs",
        lambda client, tasks: [{**run_row(1754), "status": "success"}],
    )
    monkeypatch.setattr(verify_runs, "sha_policy", lambda client: {})
    monkeypatch.setattr(verify_runs, "warrant_requests", dict)
    monkeypatch.setattr(verify_runs, "warrant_id_for", lambda node_id: 54)
    recorder = _Recorder()
    monkeypatch.setattr(verify_runs, "console", recorder)

    verify_runs.main(dry_run=True)

    warnings = [m for m in recorder.messages if "not among the" in m]
    assert len(warnings) == 1
    assert "warrant #54" in warnings[0]
    assert "500 newest horkos requests" in warnings[0]
    # behavior kept: the heuristic still matched run 1754 and closed the task
    assert any("closed" in m and "1754" in m for m in recorder.messages)


class _HephRecorder:
    """Stands in for the module's heph() so the voided close path's
    log+done calls are observable."""

    def __init__(self):
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)


@pytest.mark.parametrize(
    ("reason", "displayed"),
    [
        ("pr-closed", "pr-closed"),
        ("policy-retired", "policy-retired"),
        (None, "unknown"),
    ],
)
def test_voided_warrant_closes_task_with_the_void_reason(
    monkeypatch, reason, displayed
):
    """A voided request is a settled outcome, not a 'never dispatched' no-op:
    the sweep must log the void reason and close the tracking task — an
    approval whose request was voided has nothing left to wait for
    (eblume/horkos#35). A row missing its reason degrades to 'unknown'."""
    task = task_row()
    task["node_id"] = "n91"
    monkeypatch.setattr(verify_runs, "open_approve_tasks", lambda: [task])
    monkeypatch.setattr(verify_runs, "forge_token", lambda: "token")
    monkeypatch.setattr(verify_runs, "recent_runs", lambda client, tasks: [])
    monkeypatch.setattr(verify_runs, "sha_policy", lambda client: {})
    monkeypatch.setattr(
        verify_runs,
        "warrant_requests",
        lambda: {54: {"status": "voided", "void_reason": reason}},
    )
    monkeypatch.setattr(verify_runs, "warrant_id_for", lambda node_id: 54)
    console_recorder = _Recorder()
    monkeypatch.setattr(verify_runs, "console", console_recorder)
    heph_recorder = _HephRecorder()
    monkeypatch.setattr(verify_runs, "heph", heph_recorder)

    verify_runs.main(dry_run=False)

    logs = [c for c in heph_recorder.calls if c[0] == "log"]
    dones = [c for c in heph_recorder.calls if c[0] == "done"]
    assert len(logs) == 1 and len(dones) == 1
    assert f"voided ({displayed})" in logs[0][2]
    assert dones[0] == ("done", "n91")
    # printed as voided-and-closed, never as never-dispatched-and-open
    assert any(
        "voided" in m and "task closed by verify-runs" in m
        for m in console_recorder.messages
    )
    assert any("1 voided" in m and "(closed)" in m for m in console_recorder.messages)
    assert not any("never dispatched" in m for m in console_recorder.messages)


# --- settled_outcome: horkos decides from the record, not the forge --------
#
# horkos settles every request to a terminal `settled_outcome` — success /
# failure / cancelled from the forge's run webhooks, denied / voided /
# dispatch_failed in-process — and serializes it on the record. The sweep must
# prefer that outcome over the forge run's status: the record is
# self-sufficient (it carries the run number and URL), so a settled request
# closes even when the run has aged out of the recent-run window, and a
# contradictory run row cannot reopen or misclassify it. Records without a
# settled_outcome take the existing status paths, unchanged (the voided and
# never-dispatched tests above cover them).


def _settled_warrant(
    outcome: str,
    run_number=None,
    run_url=None,
    status="approved",
    **extra,
) -> dict:
    wrec = {
        "status": status,
        "settled_outcome": outcome,
        "run_number": run_number,
        "run_url": run_url,
    }
    wrec.update(extra)
    return wrec


def _run_settled_sweep(
    monkeypatch, node_id, wrec, runs=(), bindings=None, dry_run=False
) -> tuple[_HephRecorder, _Recorder]:
    task = task_row()
    task["node_id"] = node_id
    monkeypatch.setattr(verify_runs, "open_approve_tasks", lambda: [task])
    monkeypatch.setattr(verify_runs, "forge_token", lambda: "token")
    monkeypatch.setattr(verify_runs, "recent_runs", lambda client, tasks: runs)
    monkeypatch.setattr(verify_runs, "sha_policy", lambda client: bindings or {})
    monkeypatch.setattr(verify_runs, "warrant_requests", lambda: {54: wrec})
    monkeypatch.setattr(verify_runs, "warrant_id_for", lambda node_id: 54)
    heph_recorder = _HephRecorder()
    monkeypatch.setattr(verify_runs, "heph", heph_recorder)
    console_recorder = _Recorder()
    monkeypatch.setattr(verify_runs, "console", console_recorder)
    verify_runs.main(dry_run=dry_run)
    return heph_recorder, console_recorder


def _log_done(heph_recorder: _HephRecorder) -> tuple[list, list]:
    return (
        [c for c in heph_recorder.calls if c[0] == "log"],
        [c for c in heph_recorder.calls if c[0] == "done"],
    )


def test_settled_success_closes_from_record_without_forge_row(monkeypatch):
    """Success settled by horkos closes even when the run has aged out of the
    forge's recent-run window: the record itself carries run number and URL,
    so the close must work from the record alone and never depend on finding
    the forge row (run 1800 is present; the recorded 1754 deliberately is
    not). The AUDIT log names the run number and URL and says it was settled
    by horkos."""
    wrec = _settled_warrant(
        "success",
        run_number=1754,
        run_url="https://forge.ops.eblu.me/eblume/blumeops/actions/runs/1754",
    )
    heph_recorder, console_recorder = _run_settled_sweep(
        monkeypatch,
        "n101",
        wrec,
        runs=[{**run_row(1800), "status": "success"}],
    )

    logs, dones = _log_done(heph_recorder)
    assert len(logs) == 1 and len(dones) == 1
    assert "1754" in logs[0][2]
    assert "actions/runs/1754" in logs[0][2]
    assert "succeeded" in logs[0][2]
    assert "settled by horkos" in logs[0][2]
    assert dones[0] == ("done", "n101")
    assert any(
        "closed" in m and "1754" in m and "settled by horkos" in m
        for m in console_recorder.messages
    )


def test_settled_success_wins_over_contradicting_forge_status(monkeypatch):
    """The record's settled outcome is authoritative even when the forge run
    row is present and still reports in_progress — horkos has already seen
    the terminal webhook, so the sweep must not re-derive the outcome from
    the run's status."""
    wrec = _settled_warrant(
        "success",
        run_number=1754,
        run_url="https://forge.ops.eblu.me/eblume/blumeops/actions/runs/1754",
    )
    heph_recorder, _ = _run_settled_sweep(
        monkeypatch,
        "n102",
        wrec,
        runs=[{**run_row(1754), "status": "in_progress"}],
    )

    logs, dones = _log_done(heph_recorder)
    assert len(logs) == 1 and len(dones) == 1
    assert "succeeded" in logs[0][2]
    assert "in_progress" not in logs[0][2]
    assert dones[0] == ("done", "n102")


@pytest.mark.parametrize("outcome", ["failure", "cancelled"])
def test_settled_run_failure_logs_and_leaves_open(monkeypatch, outcome):
    """A failed or cancelled run still needs a human decision: log the
    settlement (run number + URL from the record) and leave the task open."""
    wrec = _settled_warrant(
        outcome,
        run_number=1754,
        run_url="https://forge.ops.eblu.me/eblume/blumeops/actions/runs/1754",
    )
    heph_recorder, console_recorder = _run_settled_sweep(monkeypatch, "n103", wrec)

    logs, dones = _log_done(heph_recorder)
    assert len(logs) == 1 and len(dones) == 0
    assert "1754" in logs[0][2]
    assert "actions/runs/1754" in logs[0][2]
    assert outcome in logs[0][2]
    assert "Left open" in logs[0][2]
    assert any(
        "failed" in m and outcome in m and "task left open" in m
        for m in console_recorder.messages
    )


def test_settled_denied_closes_with_no_run(monkeypatch):
    """denied is terminal: the request can never produce a run, so the record
    carries no run number or URL — the close must degrade gracefully ("no
    run") and not crash."""
    wrec = _settled_warrant("denied", status="denied")
    heph_recorder, console_recorder = _run_settled_sweep(monkeypatch, "n105", wrec)

    logs, dones = _log_done(heph_recorder)
    assert len(logs) == 1 and len(dones) == 1
    assert "warrant request #54" in logs[0][2]
    assert "denied" in logs[0][2]
    assert "nothing was dispatched" in logs[0][2]
    assert dones[0] == ("done", "n105")
    assert any(
        "denied" in m and "task closed by verify-runs" in m
        for m in console_recorder.messages
    )


def test_settled_voided_closes_once_with_reason(monkeypatch):
    """A voided record that carries settled_outcome is closed by the settled
    branch — exactly once, with the void reason, and never double-handled by
    the status-voided path (which remains the backstop for voided records
    without a settled_outcome, covered by the test above)."""
    wrec = _settled_warrant(
        "voided", status="voided", void_reason="pr-closed", note=None
    )
    heph_recorder, console_recorder = _run_settled_sweep(monkeypatch, "n106", wrec)

    logs, dones = _log_done(heph_recorder)
    assert len(logs) == 1 and len(dones) == 1
    assert "voided (pr-closed)" in logs[0][2]
    assert "nothing was dispatched" in logs[0][2]
    assert any(
        "voided" in m and "task closed by verify-runs" in m
        for m in console_recorder.messages
    )
    assert not any("never dispatched" in m for m in console_recorder.messages)


def test_settled_dispatch_failed_closes(monkeypatch):
    """dispatch_failed settled in-process is terminal — nothing was dispatched
    and nothing ever will be — so the task closes. (The old open
    "dispatch FAILED" report remains for records without a settled_outcome,
    where the reason lives on the warrant note.)"""
    wrec = _settled_warrant("dispatch_failed", status="dispatch_failed")
    heph_recorder, console_recorder = _run_settled_sweep(monkeypatch, "n107", wrec)

    logs, dones = _log_done(heph_recorder)
    assert len(logs) == 1 and len(dones) == 1
    assert "dispatch_failed" in logs[0][2]
    assert "nothing was dispatched" in logs[0][2]
    assert any(
        "dispatch_failed" in m and "task closed by verify-runs" in m
        for m in console_recorder.messages
    )


def test_settled_success_with_binding_mismatch_stays_open(monkeypatch):
    """A settled success that built the wrong commit must not close its
    approval: the SHA-binding audit applies to settled records exactly as on
    the forge-status path (warrant #22's failure class) — AUDIT FAILURE
    logged, task left open, counted as a mismatch."""
    wrec = _settled_warrant(
        "success",
        run_number=1754,
        run_url="https://forge.ops.eblu.me/eblume/blumeops/actions/runs/1754",
        action="deploy-fly.yaml",
        sha=SHA,
        inputs=json.dumps({"revision": MAIN_TIP}),
    )
    heph_recorder, console_recorder = _run_settled_sweep(
        monkeypatch, "n108", wrec, bindings=BINDINGS
    )

    logs, dones = _log_done(heph_recorder)
    assert len(dones) == 0
    assert len(logs) == 1
    assert "AUDIT FAILURE" in logs[0][2]
    assert "settled by horkos" in logs[0][2]
    assert "left open" in logs[0][2]
    assert any(
        "MISMATCH" in m and "task left open" in m for m in console_recorder.messages
    )
    assert not any(m.startswith("[green]closed") for m in console_recorder.messages)


def test_settled_branch_dry_run_writes_nothing(monkeypatch):
    """--dry-run must not log or close on the settled paths either: the
    outcome is still reported on the console, but heph is never touched."""
    wrec = _settled_warrant(
        "success",
        run_number=1754,
        run_url="https://forge.ops.eblu.me/eblume/blumeops/actions/runs/1754",
    )
    heph_recorder, console_recorder = _run_settled_sweep(
        monkeypatch, "n109", wrec, dry_run=True
    )

    assert heph_recorder.calls == []
    assert any(
        "closed" in m and "settled by horkos" in m for m in console_recorder.messages
    )


def test_settled_outcome_null_flows_through_existing_paths(monkeypatch):
    """Horkos serializes unsettled requests with settled_outcome: null (key
    present, value null) — the sweep must treat that as unsettled and take
    the existing status-based paths, not the settled ones."""
    wrec = {
        "status": "pending",
        "settled_outcome": None,
        "run_number": None,
        "run_url": None,
    }
    heph_recorder, console_recorder = _run_settled_sweep(monkeypatch, "n110", wrec)

    _, dones = _log_done(heph_recorder)
    assert len(dones) == 0
    assert not any("settled by horkos" in m for m in console_recorder.messages)
    assert any("pending" in m for m in console_recorder.messages)


def test_unrecognized_settled_outcome_falls_back(monkeypatch):
    """A settled_outcome value the sweep does not recognize (a future horkos
    value or schema drift) is not ours to decide: warn, then fall through to
    the run-status paths so the task stays visible to a human — never a
    silent close."""
    wrec = _settled_warrant("exploded", status="approved", run_number=None)
    heph_recorder, console_recorder = _run_settled_sweep(monkeypatch, "n111", wrec)

    _, dones = _log_done(heph_recorder)
    assert len(dones) == 0
    assert any(
        "unrecognized" in m and "exploded" in m for m in console_recorder.messages
    )


# --- self-filed requests (requester "horkos", no heph task) -----------------

NOW = 1_800_000_000.0


def self_rec(rid: int, **kw) -> dict:
    row = {
        "id": rid,
        "requester": "horkos",
        "action": "ringtail-rebuild.yaml",
        "sha": SHA,
        "inputs": json.dumps({"revision": SHA}),
        "status": "dispatched",
        "created_at": NOW,
        "origin_issue": "eblume/blumeops#1400",
    }
    return {**row, **kw}


RINGTAIL_BINDINGS = {"ringtail-rebuild.yaml": "revision"}


def test_self_filed_filters_requester_and_window():
    """Only horkos-filed records inside the window are reported; agent-filed
    records are the task sweep's, and old ones age out."""
    warrants = {
        1: self_rec(1),
        2: self_rec(2, requester="talos-ringtail"),
        3: self_rec(3, created_at=NOW - 30 * 86400),
        4: self_rec(4, created_at=NOW - 86400),
    }
    got = verify_runs.self_filed_requests(warrants, NOW - 14 * 86400)
    assert [r["id"] for r in got] == [1, 4]


def test_self_filed_success_verified():
    bucket, detail = verify_runs.audit_self_filed(
        self_rec(1, settled_outcome="success", run_number=77), RINGTAIL_BINDINGS
    )
    assert (bucket, detail) == ("ok", "run 77 succeeded")


def test_self_filed_success_with_wrong_binding_is_a_mismatch():
    """A green run that did not carry the bound SHA is reported, not ok —
    the same audit the task sweep applies."""
    bucket, detail = verify_runs.audit_self_filed(
        self_rec(1, settled_outcome="success", run_number=77, inputs=json.dumps({})),
        RINGTAIL_BINDINGS,
    )
    assert bucket == "mismatch"
    assert "no 'revision' input" in detail


@pytest.mark.parametrize(
    ("kw", "bucket"),
    [
        ({"settled_outcome": "failure", "run_number": 9}, "failed"),
        ({"settled_outcome": "cancelled", "run_number": 9}, "failed"),
        ({"settled_outcome": "denied", "status": "denied"}, "closed"),
        ({"settled_outcome": "voided", "void_reason": "PR closed"}, "closed"),
        ({"status": "pending"}, "pending"),
        ({"status": "superseded", "superseded_by": 5}, "closed"),
        ({"status": "dispatched", "run_number": 9}, "pending"),
    ],
)
def test_self_filed_buckets(kw, bucket):
    assert (
        verify_runs.audit_self_filed(self_rec(1, **kw), RINGTAIL_BINDINGS)[0] == bucket
    )


def test_main_reports_self_filed_with_no_open_tasks(monkeypatch):
    """No Approve tasks no longer short-circuits: the queue pass still runs,
    and never touches heph for a self-filed record."""
    monkeypatch.setattr(verify_runs, "open_approve_tasks", list)
    monkeypatch.setattr(verify_runs, "forge_token", lambda: "token")
    monkeypatch.setattr(verify_runs, "sha_policy", lambda client: RINGTAIL_BINDINGS)
    monkeypatch.setattr(
        verify_runs,
        "warrant_requests",
        lambda: {7: self_rec(7, created_at=verify_runs.time.time(), status="pending")},
    )

    def no_heph(*args):
        raise AssertionError(f"heph called for a self-filed record: {args}")

    monkeypatch.setattr(verify_runs, "heph", no_heph)
    recorder = _TitleRecorder()
    monkeypatch.setattr(verify_runs, "console", recorder)

    verify_runs.main(dry_run=False)

    assert any(
        "#7 ringtail-rebuild.yaml" in m and "awaits decision" in m
        for m in recorder.messages
    )
    assert any("eblume/blumeops#1400" in m for m in recorder.messages)


def test_main_clean_queue_skips_forge_token(monkeypatch):
    """No open tasks and no self-filed records in the window: nothing to
    audit, so the forge token is never fetched."""
    monkeypatch.setattr(verify_runs, "open_approve_tasks", list)
    monkeypatch.setattr(
        verify_runs, "warrant_requests", lambda: {3: self_rec(3, created_at=0)}
    )

    def no_token():
        raise AssertionError("forge token fetched for a clean queue")

    monkeypatch.setattr(verify_runs, "forge_token", no_token)
    recorder = _TitleRecorder()
    monkeypatch.setattr(verify_runs, "console", recorder)

    verify_runs.main(dry_run=True)

    assert any("queue is clean" in m for m in recorder.messages)
