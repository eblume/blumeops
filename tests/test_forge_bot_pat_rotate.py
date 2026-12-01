"""forge-bot-pat-rotate: which bot-user tokens the rotation touches.

The bot user also holds credentials minted for other purposes (their own
owners, storage, lifecycle). The rotation must neither hand those over
(nor does it — they are not the vault's incumbent) nor revoke them (that
would break their consumers). The failure mode this pins is the one that
took down the first shakedown: the pre-mint "exactly one unprefixed
incumbent" check counted an external token and refused to run (eblume/
blumeops#1656, run 9754).
"""

import importlib.machinery
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load():
    """mise tasks are extensionless, so spec_from_file_location can't infer a
    loader — name one. Importing is safe: typer.run() is under __main__."""
    loader = importlib.machinery.SourceFileLoader(
        "forge_bot_pat_rotate", str(ROOT / "mise-tasks" / "forge-bot-pat-rotate")
    )
    spec = importlib.util.spec_from_loader("forge_bot_pat_rotate", loader)
    if spec is None:
        raise RuntimeError("could not build an import spec")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


fbr = _load()


def test_retained_external_tokens():
    # The set is a decision, not a default — pin it so a rename or scope
    # change is a visible, reviewed edit.
    assert fbr.RETAINED_EXTERNAL_TOKENS == frozenset({"horkos-forge-read"})


def _tok(i, name, last_eight="x"):
    return {"id": i, "name": name, "token_last_eight": last_eight}


# --- external-token recognition --------------------------------------------


def test_horkos_forge_read_is_external():
    assert fbr.is_external_token("horkos-forge-read")
    assert not fbr.is_external_token("forge-bot-pat-2026")
    assert not fbr.is_external_token("talos-2026-10")


# --- the pre-mint predecessor set (the shakedown failure mode) --------------


def test_incumbent_plus_external_is_a_single_predecessor():
    """The first run sees the vault's incumbent and the horkos read token:
    that must count as ONE predecessor (the incumbent), not two — this is
    exactly the case that made run 9754 die before minting."""
    existing = [
        _tok(24, "talos-2026-10", "abc12345"),  # the vault's incumbent
        _tok(20, "horkos-forge-read"),  # external, retained
    ]
    assert [t["id"] for t in fbr.unprefixed_predecessors(existing)] == [24]
    assert [t["id"] for t in fbr.external_tokens(existing)] == [20]


def test_two_real_unprefixed_tokens_yield_two_predecessors():
    """Two unprefixed tokens that are NOT the known external one means
    something unknown is holding tokens — the guard (len > 1) must die."""
    existing = [
        _tok(24, "talos-2026-10"),
        _tok(25, "some-other-token"),
    ]
    assert len(fbr.unprefixed_predecessors(existing)) == 2


# --- the revoke set ----------------------------------------------------------


def test_revocation_targets_exclude_new_and_external():
    """Every live token is a revocation target EXCEPT the new one and the
    retained external credential — the prefixed predecessors and the
    unprefixed incumbent are all superseded by this run."""
    existing = [
        _tok(30, "forge-bot-pat-111"),  # a previous rotation's token
        _tok(31, "forge-bot-pat-222"),  # the new one
        _tok(24, "talos-2026-10"),  # the incumbent predecessor
        _tok(20, "horkos-forge-read"),  # external, retained
    ]
    targets = {t["id"] for t in fbr.revocation_targets(existing, 31)}
    assert targets == {24, 30}  # the new one and the external are left


def test_revocation_targets_no_regression_without_external():
    """The original case: only prefixed tokens and one incumbent — behavior
    unchanged (revokes the old prefixed one and the incumbent, keeps the new)."""
    existing = [
        _tok(1, "forge-bot-pat-old"),
        _tok(2, "forge-bot-pat-new"),  # the new one
        _tok(3, "incumbent"),
    ]
    targets = {t["id"] for t in fbr.revocation_targets(existing, 2)}
    assert targets == {1, 3}


# --- the next-due record (read by the cron age check, no `op`) ------------


def test_due_record_body_is_the_format_the_cron_matches():
    # The cron age check matches this prefix on the umbrella issue; a drift
    # in either side silently breaks the check, so pin the literal text.
    assert fbr.due_record_body("2027-01-20") == "talos PAT next rotation due 2027-01-20"
    assert fbr.DUE_RECORD_ISSUE == 1656


class _Resp:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body
        self.text = ""

    def json(self):
        return self._body


def test_failed_due_record_post_warns_and_does_not_exit(monkeypatch):
    # The vault already holds the new PAT when the record is posted: a failed
    # post must warn (return False), never die() before the roll and revoke.
    monkeypatch.setattr(fbr.httpx, "post", lambda *a, **k: _Resp(500))
    assert fbr.post_due_record("pat", "2027-01-20") is False
    assert "NOT posted" in fbr.record_note(False, "2027-01-20")
    assert fbr.record_note(True, "2027-01-20") == ""


def test_transport_error_on_due_record_post_warns_and_does_not_exit(monkeypatch):
    def boom(*a, **k):
        raise fbr.httpx.ConnectError("refused")

    monkeypatch.setattr(fbr.httpx, "post", boom)
    assert fbr.post_due_record("pat", "2027-01-20") is False


def test_ceremony_continues_to_roll_and_revoke_when_record_post_fails(monkeypatch):
    # The approved plan: a failed record post is a loud warning, then the
    # roll and the predecessor revoke still run.
    current = "pat-old-12345678"
    new = "pat-new-87654321"
    # list_tokens is called three times: pre-mint, post-mint ownership, post-revoke.
    listings = iter(
        [
            [_tok(1, "forge-bot-pat-1", current[-8:])],
            [
                _tok(1, "forge-bot-pat-1", current[-8:]),
                _tok(2, "forge-bot-pat-2", new[-8:]),
            ],
            [_tok(2, "forge-bot-pat-2", new[-8:])],
        ]
    )
    rolled: list[bool] = []
    revoked: list[int] = []

    monkeypatch.setattr(fbr, "op_read", lambda ref: current)
    monkeypatch.setattr(fbr, "op_read_ci", lambda ref: "password")
    monkeypatch.setattr(fbr, "verify_pat", lambda pat, label: None)
    monkeypatch.setattr(fbr, "list_tokens", lambda password: next(listings))
    monkeypatch.setattr(fbr, "mint", lambda password, name: (new, 2))
    monkeypatch.setattr(fbr, "op_set_fields", lambda *a, **k: None)
    monkeypatch.setattr(fbr, "roll_talos", lambda ci: rolled.append(ci))
    monkeypatch.setattr(fbr, "revoke", lambda password, tid: revoked.append(tid))
    monkeypatch.setattr(fbr.httpx, "post", lambda *a, **k: _Resp(500))
    monkeypatch.setattr(fbr.httpx, "get", lambda *a, **k: _Resp(401))

    fbr.main(ci=True, dry_run=False, skip_roll=False, days=90)

    assert len(rolled) == 1
    assert revoked == [1]
