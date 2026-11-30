"""The eval-based FOD check's red/green fixture meta-tests.

Each fixtures/red/*.nix evaluates (with pinned nixpkgs, IFD off, system
pinned) to a derivation whose walk MUST produce at least one violation;
each fixtures/green/*.nix to a derivation whose walk MUST be clean. A hard
error if fixtures/red/ is empty — a guard that can't fail can't be added.

The fixture harness reuses the check's own machinery: the fixture walk is
classified with the container-context template bundle (same nixpkgs pin the
containers use) and the hand-written catalogue.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import check
import classify

REPO = check.REPO_ROOT
FIXTURES = REPO / "fod-eval-check" / "fixtures"
SYSTEM = check.PINNED_SYSTEM

# The nixpkgs pin for the fixture evals: FOD_EVAL_CHECK_NIXPKGS when set
# (in-pod), else resolved from the in-repo containers pin like the check.
# Every harness nix call respects the same store resolution as check.py
# FOD_EVAL_CHECK_STORE first, then the default store when
# usable, then an auto-created local store under $XDG_CACHE_HOME.


def _nixpkgs_path() -> str:
    override = os.environ.get("FOD_EVAL_CHECK_NIXPKGS")
    if override:
        return override
    env = dict(os.environ)
    env.setdefault("HOME", str(REPO))
    # CI default: the plain relative path ref exactly as the build workflow
    # uses it. In a talos pod the worktree is not libgit2-readable (files
    # owned by another uid), so a `./containers` flake eval fails on git
    # ownership; retry with an explicit `path:` flake ref — same lock, same
    # resulting nixpkgs outPath. CI never takes the fallback.
    refs = ["./containers#nixpkgsPath", f"path:{REPO / 'containers'}#nixpkgsPath"]
    for ref in refs:
        r = subprocess.run(
            [
                "nix",
                *_nix_store(),
                "--extra-experimental-features",
                check.FEATURES_EVAL,
                "eval",
                "--raw",
                ref,
            ],
            capture_output=True,
            text=True,
            cwd=REPO,
            env=env,
            timeout=600,
            check=False,
        )
        if r.returncode == 0:
            return r.stdout.strip().splitlines()[-1]
    raise RuntimeError(f"cannot resolve ./containers#nixpkgsPath: {r.stderr}")


_NIXPKGS: str | None = None


def _env() -> dict[str, str]:
    global _NIXPKGS
    if _NIXPKGS is None:
        _NIXPKGS = _nixpkgs_path()
    env = dict(os.environ)
    env["NIX_PATH"] = f"nixpkgs={_NIXPKGS}"
    env.setdefault("HOME", str(REPO))
    env.setdefault("XDG_CACHE_HOME", str(REPO / ".cache"))
    return env


def _walk_cache() -> pathlib.Path | None:
    cache = os.environ.get("FOD_EVAL_CHECK_WALK_CACHE")
    if not cache:
        return None
    p = pathlib.Path(cache)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _nix_store() -> list[str]:
    s = check.resolve_store(os.environ.get("FOD_EVAL_CHECK_STORE"))
    return ["--store", s] if s else []


def fixture_walk(case_nix: pathlib.Path) -> dict:
    """Instantiate a fixture expression (IFD off, system pinned) and walk it."""
    env = _env()
    cache = _walk_cache()
    cached = cache / f"{case_nix.stem}.json" if cache else None
    if cached and cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    r = subprocess.run(
        [
            "nix-instantiate",
            *_nix_store(),
            str(case_nix),
            "--system",
            SYSTEM,
            "--extra-experimental-features",
            check.FEATURES_WALK,
            "--option",
            "allow-import-from-derivation",
            "false",
        ],
        capture_output=True,
        text=True,
        cwd=case_nix.parent,
        env=env,
        timeout=1800,
        check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(
            f"fixture instantiate {case_nix.name} failed: {check._last_line(r.stderr, r.returncode)}"
        )
    drv = r.stdout.strip().splitlines()[-1]
    r = subprocess.run(
        [
            "nix",
            *_nix_store(),
            "derivation",
            "show",
            "-r",
            "--extra-experimental-features",
            check.FEATURES_WALK,
            drv,
        ],
        capture_output=True,
        text=True,
        cwd=case_nix.parent,
        env=env,
        timeout=1800,
        check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(
            f"fixture walk {case_nix.name} failed: {check._last_line(r.stderr, r.returncode)}"
        )
    walk = json.loads(r.stdout)
    if cached is not None:
        cached.write_text(json.dumps(walk), encoding="utf-8")
    return walk


_IMPORTED_CONTAINER = re.compile(r"containers/([A-Za-z0-9_-]+)/default\.nix")


def fixture_context(case_nix: pathlib.Path) -> check.Context:
    """The nixpkgs a fixture classifies against: the self-pin of the container
    it imports (as check.py does for that container), else the containers pin."""
    env = _env()
    store = check.resolve_store(os.environ.get("FOD_EVAL_CHECK_STORE"))
    m = _IMPORTED_CONTAINER.search(case_nix.read_text(encoding="utf-8"))
    if m:
        pin = check.selfpin_extract(REPO / "containers" / m.group(1) / "default.nix")
        if pin is not None:
            return check.Context(
                f"selfpin:{pin[1][:8]}",
                [
                    f'import (fetchTarball {{ url = "{pin[0]}"; sha256 = "{pin[1]}"; }}) {{}}'
                ],
                store=store,
                env=env,
                repo=REPO,
                system=SYSTEM,
            )
    return check.Context(
        "containers",
        ["import <nixpkgs> {}"],
        store=store,
        env=env,
        repo=REPO,
        system=SYSTEM,
    )


def classify_fixture(case_nix: pathlib.Path) -> list[classify.Violation]:
    """The walk of a fixture, classified with its container's nixpkgs context."""
    ctx = fixture_context(case_nix)
    catalogue = check.catalogues()
    return classify.classify_walk(fixture_walk(case_nix), ctx.templates(), catalogue)


def _cases(kind: str) -> list[pathlib.Path]:
    d = FIXTURES / kind
    return sorted(d.glob("*.nix"))


@pytest.mark.parametrize("case", _cases("red"), ids=lambda p: p.stem)
def test_red_fixture_rejected(case):
    violations = classify_fixture(case)
    assert violations, f"{case.name} was accepted — the check must reject this FOD"
    print(f"red fixture {case.stem} rejected: {violations[0].reason}")


@pytest.mark.parametrize("case", _cases("green"), ids=lambda p: p.stem)
def test_green_fixture_accepted(case):
    violations = classify_fixture(case)
    assert not violations, f"{case.name} was rejected:\n" + "\n".join(
        f"  {v.reason}" for v in violations
    )


def test_meta_red_fixtures_nonempty():
    """In the #1826 shape: a guard that can't fail can't be added."""
    assert _cases("red"), (
        "fixtures/red/ has no case — a guard that can't fail can't be added"
    )


def test_meta_green_fixtures_nonempty():
    assert _cases("green"), "fixtures/green/ has no case"


# --------------------------------------------------------------------------
# Trust-anchor unit tests: the locked-identity rules the CLI
# enforces, tested pure (no nix eval).
# --------------------------------------------------------------------------


def test_anchor_accepts_canonical_github_identity():
    assert check._canonical_identity(
        {"type": "github", "owner": "NixOS", "repo": "nixpkgs", "ref": "nixos-26.05"}
    )


def test_anchor_accepts_url_spellings():
    for url in (
        "https://github.com/NixOS/nixpkgs",
        "git+https://github.com/NixOS/nixpkgs",
        "git+https://github.com/NixOS/nixpkgs.git",
    ):
        assert check._canonical_identity({"type": "git", "url": url})


def test_anchor_rejects_foreign_identities():
    # an attacker re-pointing a template source at a fork (reviewer's shape)
    assert not check._canonical_identity(
        {"type": "github", "owner": "attacker", "repo": "nixpkgs"}
    )
    assert not check._canonical_identity(
        {"type": "github", "owner": "NixOS", "repo": "nixpkgs-fork"}
    )
    assert not check._canonical_identity(
        {"type": "git", "url": "https://gitlab.com/attacker/nixpkgs"}
    )
    assert not check._canonical_identity(None)
    assert not check._canonical_identity({})


def test_anchor_uses_the_locked_original():
    lock = {
        "nodes": {
            "root": {"inputs": {"nixpkgs": "nixpkgs"}},
            "nixpkgs": {
                "locked": {
                    "type": "github",
                    "owner": "NixOS",
                    "repo": "nixpkgs",
                    "rev": "abc",
                },
                "original": {"type": "github", "owner": "attacker", "repo": "nixpkgs"},
            },
        }
    }
    assert not check._canonical_identity(check._lock_node_identity(lock, "nixpkgs"))


def test_catalogue_is_closed():
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td)
        for pname in check.DECLARED_CATALOGUE:
            (d / f"{pname}.json").write_text("{}")
        assert check.catalogues(d) == {p: {} for p in sorted(check.DECLARED_CATALOGUE)}
        # a PR adding catalogue/evil.json fails closed
        (d / "evil.json").write_text("{}")
        with pytest.raises(RuntimeError):
            check.catalogues(d)


def test_catalogue_declared_missing_fails():
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td)
        with pytest.raises(RuntimeError):
            check.catalogues(d)


def test_selfpin_strict_pattern():
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td)
        good = d / "good"
        good.mkdir()
        nix = good / "default.nix"
        nix.write_text(
            'pkgs: import (fetchTarball { url = "https://github.com/NixOS/'
            'nixpkgs/archive/7c8764b7c7b09b34f632464276218ef9090eaa11.tar.gz"; '
            'sha256 = "0000000000000000000000000000000000000000000000000000"; }) {}'
        )
        assert check.selfpin_extract(nix) is not None
        # a foreign fetchTarball (or any non-matching one) is a red violation
        bad = d / "bad"
        bad.mkdir()
        nix2 = bad / "default.nix"
        nix2.write_text(
            'import (fetchTarball { url = "https://archive.foo.org/evil.tar.gz"; '
            'sha256 = "0000000000000000000000000000000000000000000000000000"; })'
        )
        with pytest.raises(check.SelfPinFailure):
            check.selfpin_extract(nix2)
        # no fetchTarball at all: not a self-pin, no anchor needed
        nix3 = d / "plain"
        nix3.mkdir()
        (nix3 / "default.nix").write_text("{ pkgs ? import <nixpkgs> {} }: pkgs.hello")
        assert check.selfpin_extract(nix3 / "default.nix") is None


def _write_postfetch(tmp_path, payload):
    path = tmp_path / "allowed-postfetch.json"
    path.write_text(json.dumps(payload))
    return path


def test_loader_rejects_missing_file(tmp_path):
    with pytest.raises((OSError, ValueError)):
        classify._load_allowed_postfetch(tmp_path / "absent.json")


def test_loader_rejects_extra_top_level_keys(tmp_path):
    path = _write_postfetch(tmp_path, {"texts": [], "fetchpatch": []})
    with pytest.raises(ValueError):
        classify._load_allowed_postfetch(path)


def test_loader_rejects_entry_with_extra_keys(tmp_path):
    entry = {"text": "mkdir x", "reason": "r", "extra": 1}
    path = _write_postfetch(tmp_path, {"texts": [entry]})
    with pytest.raises(ValueError):
        classify._load_allowed_postfetch(path)


def test_loader_rejects_empty_reason(tmp_path):
    path = _write_postfetch(tmp_path, {"texts": [{"text": "mkdir x", "reason": ""}]})
    with pytest.raises(ValueError):
        classify._load_allowed_postfetch(path)


def test_loader_rejects_whitespace_reason(tmp_path):
    path = _write_postfetch(tmp_path, {"texts": [{"text": "mkdir x", "reason": "   "}]})
    with pytest.raises(ValueError):
        classify._load_allowed_postfetch(path)


def test_loader_rejects_duplicate_text(tmp_path):
    path = _write_postfetch(
        tmp_path,
        {
            "texts": [
                {"text": "mkdir x", "reason": "first"},
                {"text": "mkdir x", "reason": "second"},
            ]
        },
    )
    with pytest.raises(ValueError):
        classify._load_allowed_postfetch(path)


def test_loader_rejects_non_list_texts(tmp_path):
    path = _write_postfetch(tmp_path, {"texts": {"text": "mkdir x", "reason": "r"}})
    with pytest.raises(TypeError):
        classify._load_allowed_postfetch(path)


def test_loader_accepts_valid_file(tmp_path):
    path = _write_postfetch(
        tmp_path,
        {
            "texts": [
                {"text": "mkdir x", "reason": "first"},
                {"text": "mkdir y", "reason": "second"},
            ]
        },
    )
    assert classify._load_allowed_postfetch(path) == frozenset({"mkdir x", "mkdir y"})


def test_postfetch_problem_allowlist_is_exact(monkeypatch):
    sample = 'unpackDir="$TMPDIR/unpack"\nmkdir x\n'
    monkeypatch.setattr(classify, "_ALLOWED_POSTFETCH", frozenset({sample}))
    assert classify._postfetch_problem(sample) is None
    assert classify._postfetch_problem(sample[:-1]) is not None
    assert classify._postfetch_problem(sample + "\n") is not None
    assert classify._postfetch_problem(sample.replace("x", "y")) is not None
    assert classify._postfetch_problem(sample + "bash $downloadedFile") is not None
    assert classify._postfetch_problem(None) is None
    assert classify._postfetch_problem("") is None


def test_normalize_postfetch_rewrites_only_a_safe_rename_line():
    named = 'unpackDir="$TMPDIR/unpack"\nrenamed="$TMPDIR/archive.tar.gz?sha=2.3.2"\nmv x y\n'
    other = 'unpackDir="$TMPDIR/unpack"\nrenamed="$TMPDIR/download.tar.gz"\nmv x y\n'
    assert classify._normalize_postfetch(named) == classify._normalize_postfetch(other)
    # only the rename line is rewritten; the other lines stay byte for byte
    assert classify._normalize_postfetch(named).startswith(
        'unpackDir="$TMPDIR/unpack"\n'
    )
    assert classify._normalize_postfetch(named).endswith("\nmv x y\n")
    # a rename line with a trailing command is not a rename line
    assert (
        classify._normalize_postfetch('renamed="$TMPDIR/x"; bash $downloadedFile\n')
        == 'renamed="$TMPDIR/x"; bash $downloadedFile\n'
    )


@pytest.mark.parametrize(
    "name",
    [
        "x`id`y",  # command substitution
        "a\\b",  # backslash
        "a b",  # whitespace
        "a\tb",  # tab
        'a"b',  # double quote
        "a$b",  # parameter expansion
        "a/b",  # path separator
        "a;b",  # command separator
        "a'b",  # single quote
        "..",  # parent traversal
        " x",  # leading space
        "x\r",  # trailing carriage return
        "",  # empty name
    ],
)
def test_postfetch_rename_outside_safe_set_is_unlisted(monkeypatch, name):
    trusted = 'mkdir x\nrenamed="$TMPDIR/download.tar.gz"\nmv a b\n'
    monkeypatch.setattr(
        classify,
        "_ALLOWED_POSTFETCH",
        frozenset({classify._normalize_postfetch(trusted)}),
    )
    assert classify._postfetch_problem(trusted) is None
    hostile = trusted.replace("download.tar.gz", name)
    assert classify._postfetch_problem(hostile) is not None


def test_postfetch_nul_rename_line_is_unlisted_without_allowlist_entry(monkeypatch):
    trusted = "mkdir x\nmv a b\n"
    monkeypatch.setattr(
        classify,
        "_ALLOWED_POSTFETCH",
        frozenset({classify._normalize_postfetch(trusted)}),
    )
    nul = 'mkdir x\nrenamed="$TMPDIR/\x00"\nmv a b\n'
    assert classify._postfetch_problem(nul) is not None


def test_postfetch_extra_command_beside_valid_rename_is_unlisted(monkeypatch):
    trusted = 'mkdir x\nrenamed="$TMPDIR/download.tar.gz"\nmv a b\n'
    monkeypatch.setattr(
        classify,
        "_ALLOWED_POSTFETCH",
        frozenset({classify._normalize_postfetch(trusted)}),
    )
    smuggled = trusted + "bash $downloadedFile\n"
    assert classify._postfetch_problem(smuggled) is not None


def test_loader_dedupes_on_normalised_text(tmp_path):
    path = _write_postfetch(
        tmp_path,
        {
            "texts": [
                {"text": 'renamed="$TMPDIR/a1"\nmv x y', "reason": "r"},
                {"text": 'renamed="$TMPDIR/b2"\nmv x y', "reason": "r"},
            ]
        },
    )
    with pytest.raises(ValueError):
        classify._load_allowed_postfetch(path)


def test_fetchpatch_postfetch_is_allowlisted_not_an_ivar():
    assert "postFetch" not in classify._FETCHPATCH_IVARS
    assert "fetchpatch" in classify._POSTFETCH_FAMILIES


def test_family_of_anchors_fetchpatch_on_its_prologue():
    def urls_fod(post_fetch: str) -> dict:
        return {
            "builder": "/nix/store/x-bash/bin/bash",
            "structuredAttrs": {
                "urls": ["https://e.example/p.patch"],
                "postFetch": post_fetch,
            },
        }

    assert (
        classify.family_of(urls_fod('tmpfile="$TMPDIR/patch"\nmv x y')) == "fetchpatch"
    )
    assert classify.family_of(urls_fod("echo pwned\n# $TMPDIR/patch")) == "fetchurl"


def test_unlisted_postfetch_texts_dedup_and_wrapper():
    P = classify.UNLISTED_POSTFETCH_PREFIX
    wrapped = (
        "FOD looks like fetchpatch but fails the template match: "
        + P
        + json.dumps("a\nb")
        + "; "
        + P
        + json.dumps("a\nb")
    )
    assert classify.unlisted_postfetch_texts(wrapped) == ["a\nb"]


def test_unlisted_postfetch_texts_order_and_raw_decode():
    P = classify.UNLISTED_POSTFETCH_PREFIX
    tricky = 'x; "y"\nz'
    reason = P + json.dumps("first") + "; " + P + json.dumps(tricky)
    assert classify.unlisted_postfetch_texts(reason) == ["first", tricky]


def test_family_of_reads_cargo_buildphase_from_structured_attrs():
    cargo_phase = 'runHook preBuild\nfetch-cargo-vendor-util create-vendor-staging ./Cargo.lock "$out"\n'
    sa_only = {
        "builder": "/nix/store/x-bash/bin/bash",
        "structuredAttrs": {"__structuredAttrs": True, "buildPhase": cargo_phase},
    }
    assert classify.family_of(sa_only) == "cargoDeps"
    env_only = {
        "builder": "/nix/store/x-bash/bin/bash",
        "env": {"buildPhase": cargo_phase},
    }
    assert classify.family_of(env_only) == "cargoDeps"
    no_marker = {
        "builder": "/nix/store/x-bash/bin/bash",
        "structuredAttrs": {
            "__structuredAttrs": True,
            "buildPhase": "runHook preBuild\n",
        },
    }
    assert classify.family_of(no_marker) is None


def test_family_of_reads_gomodules_markers_from_either_attr_set():
    both_sa = {
        "builder": "/nix/store/x-bash/bin/bash",
        "structuredAttrs": {"GOTOOLCHAIN": "local", "modRoot": "./"},
    }
    assert classify.family_of(both_sa) == "goModules"
    both_env = {
        "builder": "/nix/store/x-bash/bin/bash",
        "env": {"GOTOOLCHAIN": "local", "modRoot": "./"},
    }
    assert classify.family_of(both_env) == "goModules"
    # one marker alone is not the goModules shape (near-miss: the other key is missing)
    only_toolchain = {
        "builder": "/nix/store/x-bash/bin/bash",
        "structuredAttrs": {"GOTOOLCHAIN": "local"},
    }
    assert classify.family_of(only_toolchain) is None


def test_nat_of_matches_versioned_dart_source_deps():
    assert classify.nat_of("dart-source-deps") == "nat:dart-source-deps"
    assert classify.nat_of("dart-source-deps-3.12.2") == "nat:dart-source-deps"
    assert classify.nat_of("dart-source-depsx") is None


def test_unlisted_postfetch_texts_none():
    assert classify.unlisted_postfetch_texts("FOD looks like fetchurl but x") == []


# --------------------------------------------------------------------------
# Selection (--container / --ringtail / --no-ringtail), pure: no nix eval.
# --------------------------------------------------------------------------

_ALL = ["a", "b", "c"]


def test_selection_no_flags_is_everything():
    assert check.select_entries(_ALL, None, None) == (_ALL, True)


def test_selection_single_container_only():
    assert check.select_entries(_ALL, ["a"], None) == (["a"], False)


def test_selection_repeated_containers():
    assert check.select_entries(_ALL, ["a", "b"], None) == (["a", "b"], False)


def test_selection_ringtail_alone():
    assert check.select_entries(_ALL, None, True) == ([], True)


def test_selection_container_with_ringtail():
    assert check.select_entries(_ALL, ["a"], True) == (["a"], True)


def test_selection_no_ringtail_alone_is_all_containers():
    assert check.select_entries(_ALL, None, False) == (_ALL, False)


def test_selection_container_with_no_ringtail():
    assert check.select_entries(_ALL, ["b"], False) == (["b"], False)


def test_selection_does_not_mutate_input():
    idents = list(_ALL)
    out, _ = check.select_entries(idents, None, None)
    out.append("z")
    assert idents == _ALL


def _lock_with_inputs(**locked_by_name):
    nodes = {"root": {"inputs": {}}}
    for name, locked in locked_by_name.items():
        nodes["root"]["inputs"][name] = name
        nodes[name] = {"original": {"type": "github"}, "locked": locked}
    return {"nodes": nodes}


def test_identities_fallback_collapses_onto_primary():
    lock = _lock_with_inputs(
        disko={"narHash": "sha256-d"},
        nixpkgs={"narHash": "sha256-n"},
    )
    primary = "primary:x#y"
    ids = check.pkgs_source_identities(
        lock, ["disko", "nixpkgs"], used={"nixpkgs"}, primary=primary
    )
    assert ids == [primary, ids[1]]
    assert ids[1] != primary


def test_distinct_used_sources_are_not_merged():
    lock = _lock_with_inputs(
        nixpkgs={"narHash": "sha256-a", "rev": "1"},
        services={"narHash": "sha256-b", "rev": "2"},
    )
    ids = check.pkgs_source_identities(
        lock, ["nixpkgs", "services"], used={"nixpkgs", "services"}, primary="p"
    )
    assert ids[0] != ids[1]
    assert None not in ids


def test_same_locked_node_is_one_source():
    lock = _lock_with_inputs(a={"narHash": "sha256-x", "rev": "r"})
    ids = check.pkgs_source_identities(lock, ["a"], used={"a"}, primary="p")
    again = check.pkgs_source_identities(lock, ["a"], used={"a"}, primary="p")
    assert ids == again


def test_no_probe_result_means_no_merging():
    lock = _lock_with_inputs(a={"narHash": "sha256-x"})
    assert check.pkgs_source_identities(lock, ["a"], used=None, primary="p") == [None]


def test_system_distinguishes_keys():
    assert check.pkgs_source_key("id", "x86_64-linux") != check.pkgs_source_key(
        "id", "i686-linux"
    )
    assert check.pkgs_source_key("id", "x86_64-linux") == check.pkgs_source_key(
        "id", "x86_64-linux"
    )


def _drv(name: str, system: str) -> dict:
    return {"name": name, "builder": "/b", "env": {"system": system}}


def _fake_context(monkeypatch, exprs, idents, extend_multilib=False):
    calls: list[str] = []

    def fake_source(self, expr):
        calls.append(expr)
        return {"fetchurl": _drv(f"src-{expr}", "x86_64-linux")}

    monkeypatch.setattr(check.Context, "_evaluate_source", fake_source)
    ctx = check.Context(
        "t",
        exprs,
        store=None,
        env={},
        repo=pathlib.Path("."),
        system=None,
        extend_multilib=extend_multilib,
        pkgs_identities=idents,
    )
    return ctx, calls


def test_context_instantiates_each_source_once(monkeypatch):
    exprs = ["P", "A", "FALLBACK", "B", "FALLBACK2"]
    idents = ["primary", "A-id", "primary", "B-id", "primary"]
    ctx, calls = _fake_context(monkeypatch, exprs, idents)
    ctx.templates()
    assert sorted(calls) == ["A", "B", "P"]


def test_context_multilib_variants_keyed_by_system(monkeypatch):
    exprs = ["P", "A"]
    idents = ["primary", "A-id"]
    ctx, calls = _fake_context(monkeypatch, exprs, idents, extend_multilib=True)
    ctx.templates()
    assert len(calls) == 4
    native = [c for c in calls if "pkgsi686Linux" not in c]
    assert sorted(native) == ["A", "P"]


def test_context_none_identity_never_merged(monkeypatch):
    exprs = ["P", "P", "P"]
    ctx, calls = _fake_context(monkeypatch, exprs, [None, None, None])
    ctx.templates()
    assert calls == ["P", "P", "P"]


def test_context_worker_failure_propagates(monkeypatch):
    def failing_source(self, expr):
        if expr == "B":
            raise RuntimeError("eval failed")
        return {"fetchurl": _drv(f"src-{expr}", "x86_64-linux")}

    monkeypatch.setattr(check.Context, "_evaluate_source", failing_source)
    ctx = check.Context(
        "t",
        ["P", "B"],
        store=None,
        env={},
        repo=pathlib.Path("."),
        system=None,
        pkgs_identities=["primary", "B-id"],
    )
    with pytest.raises(RuntimeError, match="eval failed"):
        ctx.templates()
