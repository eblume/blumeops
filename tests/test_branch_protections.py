"""Every branch protection keeps the stale-approval guarantee.

Talos answers a PR ask (`pr_review`, `pr_ci_approval`) on Forgejo, not in
talos. A PR can be linked to two Issues; when one Issue's session pushes, the
head moves for both and the other Issue's ask is superseded. What stops an
approval of the old head from merging the new code is Forgejo's rule:
`required_approvals >= 1` and `dismiss_stale_approvals: true` (with
`ignore_stale_approvals: false`, so a push does not carry an approval forward).
mise-tasks/forge-reconcile applies these fields; this test asserts they stay set
in forge/branch-protections.json. Live drift is not checked here.

An exception is a (repo, rule_name, field) entry in EXCEPTIONS below, with a
reason. It is empty today: no rule is allowed to weaken the guarantee.
"""

import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROTECTIONS = ROOT / "forge" / "branch-protections.json"
TALOS_ISSUE = "https://forge.ops.eblu.me/eblume/talos/issues/738"

# (repo, rule_name, field) -> reasoned exception.
EXCEPTIONS: dict[tuple[str, str, str], str] = {}

REQUIRED = {
    "dismiss_stale_approvals": True,
    "ignore_stale_approvals": False,
}


def _violations(rules):
    """Return one message per rule field that breaks the guarantee."""
    out = []
    for rule in rules:
        repo, name = rule["repo"], rule["rule_name"]
        problems = []
        for field, want in REQUIRED.items():
            if (repo, name, field) in EXCEPTIONS:
                continue
            if rule.get(field) is not want:
                problems.append(f"{field} must be {want!r}, is {rule.get(field)!r}")
        if (repo, name, "required_approvals") not in EXCEPTIONS:
            approvals = rule.get("required_approvals")
            if type(approvals) is not int or approvals < 1:
                problems.append(f"required_approvals must be >= 1, is {approvals!r}")
        for problem in problems:
            out.append(
                f"branch protection {repo}/{name}: {problem}. Talos's cross-Issue "
                "answer guarantee for PR asks (pr_review, pr_ci_approval) depends on "
                f"these fields; see {TALOS_ISSUE}. Fix the rule in "
                "forge/branch-protections.json, or add a reasoned EXCEPTIONS entry "
                "in tests/test_branch_protections.py."
            )
    return out


def _load_rules(path=PROTECTIONS):
    return json.loads(path.read_text())["rules"]


def test_rules_file_is_nonempty():
    assert _load_rules(), "forge/branch-protections.json declares no rules"


@pytest.mark.parametrize(
    "rule",
    _load_rules(),
    ids=lambda r: f"{r['repo']}/{r['rule_name']}",
)
def test_rule_keeps_stale_approval_guarantee(rule):
    messages = _violations([rule])
    assert not messages, "\n".join(messages)


@pytest.mark.parametrize(
    "field, value",
    [
        ("dismiss_stale_approvals", False),
        ("ignore_stale_approvals", True),
        ("required_approvals", 0),
    ],
)
def test_weakened_copy_is_refused(tmp_path, field, value):
    data = json.loads(PROTECTIONS.read_text())
    data["rules"][0][field] = value
    copy_path = tmp_path / "branch-protections.json"
    copy_path.write_text(json.dumps(data))
    messages = _violations(_load_rules(copy_path))
    rule = data["rules"][0]
    assert len(messages) == 1
    assert f"{rule['repo']}/{rule['rule_name']}" in messages[0]
    assert field in messages[0]
    assert TALOS_ISSUE in messages[0]


def test_exception_entries_name_a_real_rule_and_carry_a_reason():
    rules = {(r["repo"], r["rule_name"]) for r in _load_rules()}
    for key, reason in EXCEPTIONS.items():
        repo, name, field = key
        assert (repo, name) in rules, f"exception {key} names no declared rule"
        assert field in REQUIRED or field == "required_approvals", key
        assert reason.strip(), f"exception {key} has no reason"
