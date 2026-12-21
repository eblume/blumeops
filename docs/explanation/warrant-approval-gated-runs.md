---
title: "Warrant: Approval-Gated Privileged Runs"
modified: 2026-10-15
last-reviewed: 2026-10-14
tags:
  - explanation
  - ai
  - security
  - proposal
---

# Warrant: Approval-Gated Privileged Runs

> **The broker is now [[horkos]]** (2026-08-20): the Warrant *service* was
> renamed Horkos (Ὅρκος, the oath daimon) and extracted to its own repo,
> `eblume/horkos`, with auto-release on merge. The *program* documented here,
> the minted **warrant** artifact, and `warrant-policy.yaml` keep their names
> — a warrant is still what Horkos mints — while the dispatch identity has
> renamed to `horkos-forge`
> (step 1 of blumeops#1039). Historical
> prose below says "Warrant" where it meant the service; read it as Horkos.

> **Status: BUILT AND RUNNING** (2026-08-04). Proposed 2026-08-01, accepted
> after review (PR #455), and delivered across phases 0-4 in the days that
> followed. Agents now request privileged actions with
> `mise run request-run`; Erich approves in [[horkos]]; `horkos-forge`
> dispatches. First self-dispatched run: 713 (`argocd-deploy` on ntfy,
> 2026-08-03). This doc remains the program's north star and its record of
> *why*; per-phase state is below.
>
> | Phase | State |
> |-------|-------|
> | 0 — fences, settings | done (squash-merge off, sshTests applied; forge MFA turned out to predate the phase — see Phase 0 item 3) |
> | 1 — request loop, argocd-deploy | done and proven |
> | 2 — priv runner, audit sweep, vault tier | runner + `verify-runs` + `blumeops-ci` done; **item migration** outstanding ([[blumeops-ci-item-migration]]) |
> | 3 — agent identity, Warrant broker | done; Warrant at v0.3.2, armed |
> | 4 — policy-as-code | `warrant-policy.yaml` enforced at request *and* dispatch; the [[auto-apply]] class is live for host-config apply |

## The problem

The agent-isolation program ([[agent-workspaces]], [[agent-containerization]],
[[principals]]) has landed a working fence: agents author blumeops
changes from a pod with its own `tag:talos` identity, push to a fork, and open
PRs; the bot is read-only on canonical, so it cannot dispatch CI or reach the
deploy-credentialed Actions secrets; the blumeops 1Password vault is
unreachable by construction.

That fence is correct — and it makes every deploy a **human-shaped bottleneck**
with no request channel. Today the loop is: agent opens PR → agent *tells Erich
in chat* → Erich finds gilbert → reviews → merges → dispatches builds → syncs
apps → resets revisions. The agent can neither run a privileged verification
step ("build this container", "sync this app from my branch") nor formally
request one. Work stalls in ways that are invisible unless a session happens to
mention them, and Erich is losing track of the in-flight pieces.

**Goal:** agents make as much progress as possible without human intervention,
against two *firm* boundary classes:

- **(A) Ask-first actions** — things an agent may cause to happen, but only
  after an explicit, authenticated human approval bound to the exact change.
  This class is bigger than it first looks: deploys, container builds, and
  infrastructure applies like `tailnet-up` or `provision-*` all belong here —
  "human approves, agent-demanded machinery executes" is the target shape.
- **(B) Never-agent actions** — credentials and control surfaces no agent path
  may reach at all, with or without approval, because no execution context
  should ever hold them: blumeops-vault *browse* access from the harness,
  Forgejo admin/settings, the approval-granting credentials themselves
  (invariant 4), NAS/backup keys. Class B is about *credentials*, not
  scary-sounding operations — an operation sits in class B only until a
  reviewed script exists to express it as a class-A run. The A/B line itself
  is policy, not architecture; Phase 4 turns it into a reviewed artifact.

The mechanism must put secrets in the **execution context only** (a specific
CI run of a specific script at a specific commit), never in the agent harness.

## Invariants (the load-bearing rules)

Every phase below preserves all six. A change that breaks one is wrong even if
it is convenient.

1. **Harness access stops at the `agents` vault.** "Holds" is broad: a secret
   sitting in plain text in a transcript counts, and so does anything `op` can
   read with the session's service credentials. Note the `agents` vault
   already contains *some* operational secrets (service API tokens curated in
   deliberately, one by one) — so the invariant is not "no operational
   secrets", it is that **the blumeops-tier vaults stay unreachable**: no
   approval flow ever widens what the harness's `op` can read, and no
   blumeops/`blumeops-ci` secret ever lands in a session — approval unlocks an
   *execution context*, not the agent.
2. **Execution binds to an immutable SHA.** Approvals name a full 40-char
   commit, never a branch (branches move after review — TOCTOU). The
   full-40-hex patterns on binding inputs in `warrant-policy.yaml` are the
   precedent (the `build-container` short-SHA guard that originally set
   this is retired with the merge-triggered container flow). *Corollary:
   canonical must stop squash-merging* — squash rewrites every approved SHA into a new
   commit, so nothing a human approved ever lands on `main` as itself, forcing
   perpetual follow-up-PR churn. Switch the repo to merge-commit (or
   fast-forward) merges; this also dissolves the squash-merge container-tag
   orphaning in [[agent-change-process]] §Build artifacts.
3. **Privileged workflows are a structurally separate class.** Three markers,
   all required, so privilege never blends into ordinary CI:
   - **`workflow_dispatch`-only triggers** — nothing event-driven can start
     one; the one documented exemption is the `class: auto` host-config
     actions ([[auto-apply]]): a push to main with a `paths:` filter, bound to
     the merge commit of a merged PR by the gate;
   - **`runs-on: priv` / `runs-on: indri-priv`** — dedicated privileged
     runner labels that *only* privileged workflows use and PR-check CI
     never touches: `priv` (ringtail's ringtail-priv-runner — a dedicated
     runner host, per Phase 2) and `indri-priv` (indri's host-mode runner,
     which also advertises `indri` for the non-warrant jobs). The label
     split lands with the first privileged workflow, even while it
     temporarily points at the same physical runner;
   - **definitions run from `main` only** — the approved SHA is a *payload
     input* (what to check out / build / sync); the executing definition is
     main's, already reviewed. Agents change privileged workflow definitions
     only via ordinary merged PRs.

   This keeps "the thing reviewed" and "the thing executed" honest without the
   reviewer re-auditing workflow files per request, and never mixes privileged
   and unprivileged jobs in one workflow file or behind one label (a physical
   runner may advertise both, as indri's does, while the dispatch-only
   trigger and the no-PR-execution split keep the classes apart).
4. **Approval is multi-factor human auth no agent can satisfy.** Whatever
   grants an approval (Forgejo login, Authentik session) must require a
   credential no agent can reach *plus* a second factor. No token an agent
   can read may approve anything — otherwise a prompt-injected agent
   approves itself. *Current factor (decided 2026-08-03): 1Password-managed
   TOTP via Authentik's MFA stage — which gates **both** approval surfaces,
   Warrant and the forge dispatch button alike, since the forge's own login
   is Authentik SSO ([[federated-login]]). Accepted with eyes open that both
   factors then live in the 1Password basket. The upgrade path to
   hardware-backed factors is preserved structurally: Warrant gates
   decisions on an Authentik flow slug, so adding a WebAuthn/hardware-key
   stage is authentik configuration, never Warrant code (see §Hardware-backed
   approval).* A CI-failure talos cycle can end in a `request-run`, which
   stays gated: the cycle's output is an approval request a human must
   MFA-approve, never a dispatch.
5. **Every privileged run leaves an audit trail** — who approved, what SHA,
   which secrets were exposed, what happened — somewhere agents can *append* to
   but not rewrite (Forgejo run history + heph log).
6. **Nothing automated may gain merge rights on canonical main.** `main` is
   the approval surface for the `class: auto` actions ([[auto-apply]]): a push
   to main with a `paths:` filter auto-applies host config, so an automated
   identity that can merge can approve. Branch protection — no push or merge
   for any bot or CI identity — is what keeps the class safe. The eblume PATs
   held in the `blumeops-ci` vault are the accepted exception; their trust
   tier is main's own ([[auto-apply]] §Honest scoping of main-write).

## What already exists (the underappreciated primitive)

The read-only-bot fence has a flip side that is easy to miss: **because
`workflow_dispatch` is write-gated, a human dispatching a workflow in the forge
UI already *is* an approval gate.** And a multi-factor one: the forge sits
behind [[authentik]] SSO with TOTP enforced, so that button satisfies
invariant 4 with nothing new built. Canonical CI already holds privileged
Actions secrets — the deploy-credentialed ones are now job-time `op read`s
of `blumeops-ci` items behind `BLUMEOPS_CI_OP_TOKEN`, with
`FORGE_REPO_WRITE_TOKEN` the other repo-wide secret
([[blumeops-ci-item-migration]]) — that agents provably cannot reach
(fence verified from in-pod 2026-07-31), and the runner executes them on human
dispatch. `mise run request-run deploy-fly.yaml <full-sha> -i revision=<full-sha> --why "…"` is
exactly this shape. (The container flow that used to be the example is
merge-triggered now — see [[build-container-image]].)

Two clarifications on that secret surface. Those named Actions secrets are the
**only** blumeops-vault material CI can see — the rest of the vault never
leaves 1Password. And *widening* that set is itself a human-gated ceremony:
Actions secrets are provisioned by the values half of `mise run forge-reconcile`,
run from gilbert with biometric `op`. That clumsiness is load-bearing, not incidental — the
provisioning friction *is* the class-B gate on new CI credentials, and nothing
in this design removes it; Warrant only streamlines the per-run
request/approve loop in front of already-provisioned secrets.

So the foundation is **not missing — it is unfinished**. What's missing:

| Gap | Consequence today |
|-----|-------------------|
| No request channel | Agents ask in chat; requests evaporate when sessions end |
| No notification | Erich discovers pending work by logging in |
| No mobile-friendly approve | Approvals wait for a gilbert session |
| Actions secrets are repo-wide | Any dispatched workflow can read *all* secrets — no per-action scoping (Forgejo v15 has no environments/required-reviewers; verify each upgrade) |
| Runner blast radius | CI runs host-mode as `erichblume` on indri — a compromised run is an owner-account compromise |
| Vault is all-or-nothing | 1Password scoping is per-vault; "CI needs the argocd token" currently implies a token that can read *every* operational secret |
| No audit beyond forge | Run history exists but nothing ties request → approval → outcome → heph |

## The design, in phases

Each phase is independently valuable and independently stoppable. Phases 1–2
use only deployed services (Forgejo, ntfy, 1Password, ArgoCD). Phase 3 builds
the one new service. Phase 4 is the autonomy dividend.

### Phase 0 — Housekeeping: clear the decks

1. Dispose of the three open PRs — **mostly done during review**, see
   [§Open PR dispositions](#open-pr-dispositions).
2. **Disable squash-merge on canonical** (forge repo settings; invariant 2's
   corollary) before the first approval-gated run, or approved SHAs never
   land on `main` as themselves.
3. **2FA on the approval surface — satisfied on arrival.** The forge *is*
   behind [[authentik]] SSO, and has been since 2026-02-20 (PR #228), five
   months before this doc was written. Authentik enforces TOTP MFA on its
   default authentication flow, so the dispatch button — Phase 1's entire
   approval gate — was already multi-factor; the break-glass local login
   carries Forgejo's own TOTP on top of that, so there is no password-only
   route to a dispatch. See [[federated-login]] §MFA.

   No Phase 0 action was required. What remains is not a gap but an upgrade:
   both approval surfaces rest on a single 1Password-managed TOTP, and that
   "all eggs in one basket" concern — TOTP secrets living beside the
   passwords they second-factor — is real and is addressed head-on in
   [§Hardware-backed approval](#hardware-backed-approval-analysis-before-phase-3).

Phase 0 mints no credentials.

### Phase 1 — Request loop MVP (“dispatch-as-approval”), no new services

The smallest thing that closes the loop end-to-end:

1. **`mise run request-run <workflow> <full-sha> [-- key=val …]`** (agent-side,
   works with agents-vault creds only). It:
   - validates the SHA is the head of an open PR (or a commit on one),
   - **enforces the SHA binding**: every warrant-class action in
     `warrant-policy.yaml` carries `binds_sha: <input>`, naming the dispatch
     input that must receive the approved commit. A request whose bound SHA
     does not reach that input is refused rather than filed — see
     [§The binding was decorative](#the-binding-was-decorative) below,
   - posts a structured **PR comment**: requested workflow, full SHA, dispatch
     inputs ready to copy, why, a diff link, and a link to the Warrant queue
     entry itself (a bare `#N` in `--why` is wrapped in a code span, because
     Forgejo otherwise autolinks it to a PR of this repo),
   - flags loudly if the diff touches `.forgejo/workflows/**` (per invariant 3
     those changes only take effect after merge — the reviewer should know),
   - **files a heph task** (`Approve: <workflow> @ <sha7> (PR #N)`, project
     Blumeops, attention orange) whose body carries the same links and
     inputs. **heph is the system of record for pending approvals** — the
     information plane, never executive (heph holds no credentials and can
     trigger nothing; invariant 4 untouched). The audit step (Phase 2) closes
     the task when the run lands, so an unactioned request is a visible
     orange task, not a lost chat message.
   - optionally pushes a phone notification — see
     [§Notification channel](#notification-channel-ntfy-vs-heph) below.
2. **Approval = the human dispatches** the named workflow from the forge UI
   (phone browser works — forge is behind the fly proxy) or via
   `mise run approve-run` on gilbert, passing the full SHA as the payload
   input. The auth factor is the Authentik SSO login — session plus TOTP —
   that fronts the forge ([[federated-login]]). Known friction,
   Phase-1-temporary: the dispatch form means copy-pasting the SHA/inputs by
   hand. The request comment and heph task both carry a **direct link to the
   workflow's dispatch page** plus a single copy-paste block; during
   implementation, check whether Forgejo can prefill dispatch inputs from URL
   query params (if yes, the link becomes one-click-then-confirm). Removing
   this form entirely — a true approve button — is Warrant's headline UX win
   and the main reason Phase 3 exists.
3. **New privileged workflows** (definitions on `main`, `workflow_dispatch`
   only, payload-SHA inputs), in rough order of value:
   - `argocd-deploy.yaml` — `argocd app set <app> --revision <sha> && sync`
     (+ a `--revision main` reset mode). Uses the existing `ARGOCD_AUTH_TOKEN`.
     **This is the big unlock**: the “deploy from branch” step becomes
     agent-requestable instead of gilbert-only.
   - `services-check.yaml` — post-deploy verification an agent can *request*
     (or a human can chain after a deploy), pending #439's HTTP-leg rework.
     Interim by design: service verification's destiny is **Grafana** (the
     agent-health / `auth.jwt` read path, heph `01KXREAB…`); the CI wrapper
     is the stopgap that makes it requestable today.
   - **`provision-indri.yaml` / `provision-ringtail.yaml`** — the high-value
     targets, promoted from "later, maybe" to **first Phase-2 deliverables**
     (provision-ringtail never became a workflow — #1527 retired the play
     instead; see the supersession note in Phase 2). provision-indri has landed (eblume/blumeops#1220): the vault/priv-runner
     gate that sat on it never applied to the generation flip — the
     zero-prompt `--tags rebuild` path reads no vault, and the host-mode
     indri runner (host-mode `op` works; the play runs over a local
     ansible connection, since SSH-to-self is not the runner's path - sshd
     is on, but only erichblume's key is authorized (eblume/blumeops#1484 PR 3)
     and a connect to the node's own tailnet IP is delivered by the
     local kernel, never reaching tailscaled's SSH server) is the
     documented, accepted runner story for the box — so the warrant applies
     a bound SHA's nix-darwin generation and the full ansible provision
     (roles, `op read`) stays a human window. provision-ringtail stayed open:
     it needed a runner that could drive `nixos-rebuild` on
     ringtail — likely the ringtail-side priv runner itself, and it had to
     survive the network-restart hang (heph `01KTKW8VD3…`) — until #1527
     retired the play outright. The ringtail
     side decomposed instead: `ringtail-rebuild.yaml` landed first, a narrow
     rebuild-only warrant on the priv runner with exactly one root path: a
     polkit rule letting `horkos-runner` *start* the root template unit
     `ringtail-apply@<sha>.service` (which runs `/etc/ringtail-apply/apply`).
     Not sudo — the runner runs with `NoNewPrivileges=yes`, so no setuid path
     works from a job. The full ansible play stayed `deny` until #1527
     retired it. The runner is a
     static system user, not a systemd `DynamicUser`: polkitd sees a
     DynamicUser only as its bare uid, so a rule keyed on the name never
     matches (blumeops#1254), and the nix builder shares the module's
     `gitea-runner` name.
   - `ringtail-rebuild.yaml` — the ringtail-facing half of provision-ringtail,
     decomposed out to land first and since grown into the full config-apply
     path for ringtail (its parent play is retired, #1527; on-host secrets
     are seeded separately by `seed-secrets`): apply a bound blumeops
     SHA to ringtail by starting the root `ringtail-apply@<sha>` unit from
     the priv runner (polkit-gated). A nixpkgs-update
     apply still goes red: the switch restarts the priv runner unit, which
     kills the job — but the `ringtail-apply@` wrapper survives the switch
     (`restartIfChanged = false`), so a red run on a nixpkgs update is
     expected; check `nixos-rebuild list-generations`, the `/etc/nixos`
     profile link mtime, and `/var/log/ringtail-apply/<sha>.log` before
     re-dispatching.
4. **A third vault tier** *(the only new credential)*. The two existing
   vaults have clear meanings; the gap between them is exactly where
   privileged execution contexts live:

   | Vault | Meaning | Who reads it |
   |-------|---------|--------------|
   | `agents` | what a session needs to be a useful agent — including some deliberately-curated operational API tokens (invariant 1's nuance) | the harness, always |
   | **`blumeops-ci`** *(new)* | what privileged **execution contexts** read at runtime: argocd token, fly token, zot key, k3s SA kubeconfig (`k3s-run-script`) | approved CI runs only, via a **read-only** SA token stored as one new Actions secret (`BLUMEOPS_CI_OP_TOKEN`) |
   | `blumeops` | the whole keys to the kingdom: break-glass admin, every ansible pre_task secret, backup/NAS keys | humans with biometric `op`, **forever** (class B) |

   Why a middle layer at all: CI-runtime items are too hot for `agents`
   (invariant 1), but a CI-readable service account on `blumeops` would hand
   *every* ansible secret to any approved run — 1Password scoping is
   all-or-nothing per vault, so the blast-radius cut needs its own vault.
   The harness gets **no** grant on `blumeops-ci`; the op-shim fence extends
   unchanged. Migrate the static Actions secrets into `blumeops-ci` items over
   time so rotation is one `op item edit`, not a re-provision (subsumes heph
   `01KT5Q9HDJ…` zot-key cycling).
5. **Pilot:** PR #440 (mealie/miniflux). Merge, then run its container build +
   argocd sync through the request→notify→dispatch loop as the acceptance test.

What Phase 1 does *not* fix: repo-wide secret visibility (every dispatched
workflow can still read all Actions secrets — bounded by invariant 3 and the
`blumeops-ci` split), and the runner blast radius. Those are Phase 2.

#### Notification channel: ntfy vs heph

[[ntfy]] is deployed and reaches the phone, but deepening it deserves eyes
open rather than default momentum:

- **What ntfy can do well here:** `X-Click` deep-links a notification straight
  to the PR/dispatch page, and `X-Actions` supports up to three tap buttons
  per message — so "Review diff" / "Open dispatch page" buttons are cheap.
  True *approve/deny* buttons need an endpoint to receive the tap; that
  endpoint is Warrant's API, so before Phase 3 buttons can only deep-link.
- **The costs:** iOS delivery rides the upstream `ntfy.sh` relay, and NVR
  detection volume already sits near the free tier — approvals traffic risks
  the paid tier and deepens a dependency that isn't loved. The topic ACL
  story also needs hardening before approval traffic uses it (topics are
  currently open-on-tailnet; lock `ops-approvals` so only agents publish).
- **The push-free fallback is genuinely fine:** the heph task *is* the
  request record, and pending approvals are just an attention-orange query
  away in the heph PWA / TUI / CLI. No push, no ntfy dependency, nothing
  lost but latency.

**Decision:** Phase 1 is **heph-first** — the task is mandatory, ntfy is an
optional flag (`--notify`) that can be turned off or ripped out without
touching the flow. The deeper ambition threaded through Erich's review —
**heph as the information plane for all of this** (PRs, CI runs, approvals
mirrored as heph nodes; heph informs, never executes) — is adopted as a
design north star and lands with Warrant, whose queue is the natural thing
to mirror into heph wholesale.

### Phase 2 — Scope and blast radius

- **Vault tiering — superseded for the provision path (2026-10-13).**
  The plan to move per-role secrets into `blumeops-ci` so
  `provision-ringtail` could be narrowed is superseded by the seed-file
  pattern ([[seed-secrets]],
  [eblume/blumeops#1524](https://forge.ops.eblu.me/eblume/blumeops/issues/1524)):
  no provision secret moves into `blumeops-ci`. The blumeops vault stays
  human-only, and the nix apply path reads no vault — secrets are
  host-resident files the nix config references by path, seated by the
  human-run `seed-secrets` task (ringtail's on-host seeding `pre_tasks`
  are retired; the play's only remaining vault reads were the two 1Password
  Connect fetches, consumed in-cluster — the open follow-on that the #1527
  series completed when it retired the play outright, the Connect bootstrap
  moving to the ArgoCD runbook). The decomposed rebuild paths are the proof
  a role needs no item
  copy: vault-free, they are auto-applied on merge (`class: auto`,
  [[auto-apply]]); indri's full play stays non-requestable on its vault
  reads — a human window — not on a missing tier.
- **Dedicated privileged runner.** Move privileged workflows off
  `erichblume@indri` host-mode onto a purpose-built runner (NixOS container or
  VM, own uid, own `tag:ci` tailnet identity, egress-allowlisted like the
  agent pod) so a hostile job compromises a sandbox, not the forge owner's
  account. The `nix-container-builder` runner on ringtail is the precedent.
  Label split: `runs-on: priv` for secret-bearing jobs; keep `indri` for the
  rest (interacts with PR #439's label rename).
- **Audit plumbing.** A shared post-run step: append run metadata (workflow,
  SHA, dispatcher, outcome) as a `heph log` entry on a standing
  "Privileged runs" heph task, via the hub on indri:8787. Also a weekly ntfy
  digest of runs + pending requests, so nothing silently rots.
  Auto-class runs audit differently by design — they mint no warrant rows, so
  their periodic digest reads forge run history ([[auto-apply]]).
- **Drift verification for the dispatch identity** (done). `horkos-forge` is
  minted by a human on gilbert precisely so that granting a persistent
  privileged identity stays a ceremony — but a ceremony's *result* can be
  undone in the forge UI in five seconds, and none of it is version-controlled
  here, so no diff would ever show it. `forge-reconcile --check` asserts the
  facts that bound the blast radius (exactly write on the flagged set and
  nowhere else, not a site admin, not on `main`'s whitelist) and runs weekly,
  as the single forge drift check. Read-only by
  construction: creating the credential and checking it are opposite kinds of
  operation and should not share a credential, let alone a job.

### Phase 3 — The Warrant broker (the go-big destination)

A small self-hosted approval service — **`warrant`** — deployed like every
other k8s app (`argocd/manifests/warrant/`, locally-built Nix image,
`warrant.ops.eblu.me` behind [[caddy]], SSO via [[authentik]]). FastAPI +
SQLite (Litestream/PVC), a few hundred lines, boring on purpose.

```
agent (pod, agents-vault creds)                       Erich (phone/laptop)
  │  POST /requests {action, sha, inputs, why}            │
  ▼                                                       ▼
warrant.ops.eblu.me  ──heph task + push──▶  Authentik login + passkey step-up
  │   queue: request → show diff link, action,            │
  │   secret scopes, agent's dry-run output    ◀──approve/deny──┘
  │
  │ on approve: mint a WARRANT = single-use, ≤1h-TTL signed record
  │             {action, sha, inputs, secret-scope, approver, expiry}
  ▼
dispatches the Forgejo workflow (broker-held PAT agents never see),
passing the warrant id; the job's secret step exchanges warrant-id →
exactly the named secret leases (broker-held op SA tokens), single-use
```

Why a broker instead of stopping at Phase 1:

- **Per-request secret scoping.** The job gets the secrets *its warrant names*,
  not the repo-wide set — the thing Forgejo cannot express.
- **Real approval UX.** One queue, mobile passkey approve, request context
  (diff, class, dry-run output) in one screen — instead of forge-UI dispatch
  forms with hand-copied SHAs.
- **Approvals beyond CI.** The same flow can gate "add credential X to the
  agents vault", "run `tailnet-up`", "argocd sync app Y" — any action a script
  can express, uniformly audited.
- **Auditability.** Append-only decision log (who/what/when/outcome), mirrored
  to heph, queryable.

Agent-side auth to the broker: the Authentik service-account groundwork in
heph `01KXREABVH2FZAWKP4R0RN30S8` (client-credentials JWT) — that task becomes
a Phase-3 prerequisite instead of a Grafana-only nicety.

#### Hardware-backed approval (deferred 2026-08-03 — capability preserved)

> **Status:** deferred by decision, not analysis — no hardware key on hand.
> v0.2 ships with the Authentik session + TOTP step-up. The requirement
> below stands as the upgrade path; everything in it becomes an
> authentik-flow configuration change when a YubiKey arrives, because
> Warrant's decision endpoint requires a *flow slug*, not a factor type.
> The spike task (heph `01KZ0G21KZ…`) stays open, dormant.

The requirement, stated precisely: proof that *human Erich* approved the
action, via a physical device that is pocket-portable and works across an
iPhone, a macOS laptop, and a Linux (NixOS/Wayland) desktop.

**Where today's setup falls short:** Authentik TOTP with the seed stored in
1Password is MFA in form, but both factors collapse into the 1Password
basket — a compromised 1Password session (the exact thing an agent-adjacent
attacker would chase) holds the password *and* mints the TOTP. Acceptable
interim, wrong end state for the credential that approves privileged runs.

**Recommended candidate: a hardware FIDO2 key** (e.g. YubiKey 5C NFC —
USB-C covers macOS and the Linux desktop, NFC covers the iPhone; WebAuthn is
native in all three platforms' browsers, and NixOS needs only the udev/
libfido2 bits, declarable in this repo). Authentik's WebAuthn stage can
require **user verification** (PIN/touch) and restrict **authenticator
attestation**, so the approval flow accepts *only* the hardware key — a
device-bound, non-exportable, phishing-resistant credential that lives
entirely outside 1Password. A second enrolled key in a drawer is the
break-glass. Platform passkeys (Face ID / Secure Enclave) can serve as a
convenience tier for lower action classes if wanted — but 1Password-*synced*
passkeys specifically re-centralize into the basket and are excluded from
approval flows.

Deliverable: a research/spike task (file on acceptance of this doc)
validating the Authentik stage configuration and the three-platform tap-to-
approve UX before Warrant's flows are built. Per-class strictness — hardware
key for `provision-*`, platform passkey for a docs build — then becomes an
Authentik flow-policy choice, which is Phase 4 policy material, not new
infrastructure.

The broker is **new attack surface** and must itself pass the fence review: it
holds dispatch + secret-lease credentials, so it is a class-B system — agents
author its code via PR like everything else, never operate it. Tailnet-only
first; public exposure via the fly proxy only if phone-off-tailnet approvals
turn out to matter (Tailscale on the phone probably makes this moot).

### Phase 4 — Policy-as-code and graduated autonomy

Once warrants exist, the approval *policy* moves into the repo as reviewed
data: `warrant-policy.yaml` mapping action classes to outcomes — `auto`,
`warrant`, `deny`. Auto actions are **event-triggered**, not approved: a push
to main with a `paths:` filter, and the merge commit *is* the approval — no
warrant is minted, and the post-hoc audit is a periodic digest of forge run
history, not warrant rows ([[auto-apply]]). The class's first candidate, a
read-only exploration action ([[agent-interactive-access]]), did not ship
first: the class landed for host-config apply instead — `ringtail-rebuild`,
`provision-indri`, and `build-container` (#1525). This is the payoff: the
boundary between "agent may do" and "agent may request" becomes a diffable,
PR-reviewed artifact instead of tribal knowledge — effectively the control
plane of a "blumeops v2" without rewriting blumeops.

## Alternatives considered and rejected

- **Full blumeops v2 rewrite.** The fences just landed and verify clean
  (2026-07-31 in-pod check). A rewrite re-opens every one of them for months
  for zero new capability. v2 emerges incrementally as the warrant control
  plane instead.
- **Separate hardware-FIDO job-runner server.** What's rejected is the
  *separate server*, not hardware auth — the hardware requirement is real and
  taken up in §Hardware-backed approval. Authentik already provides the
  WebAuthn machinery; a second bespoke auth system would just be a second
  thing to fence.
- **Approval loads blumeops vault into the harness.** Violates invariant 1
  outright. Execution-context-only is the whole design.
- **Forgejo-native fork-PR run approval** (the "Approve run" button). Reviewed
  and rejected as the primary gate: it approves *running a workflow*, not a
  specific privileged action; secrets exposure on fork-PR events is
  version-dependent; and it evaporates the request/audit/scoping layers. Keep
  PR-check CI on that path; keep privileged runs on dispatch/warrant.
- **GitHub environments + required reviewers.** The right primitive, but
  Forgejo v15 doesn't have it. Re-check at each Forgejo upgrade; if it lands,
  Phase 2 shrinks and Phase 3's scoping half shrinks with it.

## Open PR dispositions

Actioned by Erich during this doc's review (2026-08-02); recorded here as
history plus the follow-ups they leave behind:

- **#439 (honest `indri` runner label + services-check indri leg)** —
  **merged**. Follow-up: confirm no workflow added since it branched (e.g.
  Agent Repo Access) still says `runs-on: k8s`, then drop the compat label at
  the next provision. Phase 2's `priv` label builds on this rename.
- **#440 (mealie v3.20.1 / miniflux 2.3.2)** — still **open**; merge as-is
  (it carries its own breaking-change review), then use its container build +
  argocd sync as the **Phase 1 pilot run**.
- **#441 (remove `tag:homelab → tag:homelab` SSH accept)** — **closed without
  merging**, as proposed, two reasons. (1) It would have broken backups:
  borgmatic's k8s SQLite dumps run `ssh:eblume@ringtail` from indri
  (formerly `ansible/roles/borgmatic/defaults/main.yml`, retired in eblume/blumeops#2353) — homelab→homelab SSH is
  load-bearing; the PR's consumer analysis only checked SSH *to indri*.
  (2) Its motivating hole is properly closed: the agent no longer carries
  `tag:homelab` after the pod cutover (#445–#448), and
  [[agent-containerization]] §"Why we can't just fix the ACL" already
  retracts the patch. Residual follow-up (satisfied by #1478): assert in
  `policy.hujson`'s ACL tests that `tag:talos` has no SSH anywhere.

## The binding was decorative

Invariant 3 splits a privileged run in two: the *definition* comes from `main`,
and the approved SHA is a **payload input** — what to check out, build, or sync.
Warrant froze that SHA into every record. Nothing made it reach the run.

The two halves lived in different fields and never met. `request-run` sends
`{action, sha, inputs}`; the workflow read only `inputs`. `build-container.yaml`
declared `ref` as *optional*, defaulting to the dispatch ref, because a human
dispatching from the UI reasonably means "current HEAD". So a request could
name one commit and dispatch another, and did:

> Warrant #22 bound `bcb2b55` (agent-ws 0.15.0). The request passed
> `-i container=agent-ws` and no `ref`. Run 742 checked out `1cb0a614` — main's
> tip — rebuilt the v0.14.0 image that already existed, and reported **success**.
> `verify-runs` then closed the tracking task, and closed superseded #21's task
> from the same run for good measure. Two requests bound to two different
> commits, both marked satisfied by one build of a third.

Every signal was green. The operator error was real, but the system offered no
resistance at any point on the path, which is the part worth fixing.

The repair names the join in the reviewed artifact rather than in code:
`binds_sha: <input>` in `warrant-policy.yaml` says *this* input carries the
approved commit. `request-run` refuses a request that omits it, that passes a
different SHA, or that passes a mutable ref like `main` — a value the workflows
accept and the policy pattern still admits, but which resolves at dispatch time
and so is exactly the moving target an approval exists to pin down. A
warrant-class action with no `binds_sha` at all is refused too, so the hole
cannot reopen by omission when the next privileged workflow lands.

**Since the merge-triggered container flow (eblume/horkos#17 step 5),**
`build-container` is no longer a warrant workflow at all: a push to main
builds the changed containers and pushes them, container PRs get the build as
a check, and there is no `ref` input to bind. The lesson — and the
`binds_sha` mechanism — lives on in the surviving warrant actions.

`verify-runs` audits the same property after the fact, and it compares the
**record against itself** — the bound `sha` versus the `inputs` actually
dispatched — never the run's `head_sha`. A dispatched run's `head_sha` is
main's tip at dispatch time, not the payload; comparing against it would fail
every honest approval filed before main moved on. That distinction is the whole
substance of the run-attribution fix in PR #523, and it is easy to lose, because
"compare the run's SHA to the approved SHA" is the obvious wrong answer.

One more run-less shape is settled rather than reported: a request `voided`
because its bound PR closed unmerged, or because its workflow left
`warrant-policy.yaml`, is terminal — its reason to exist went away — so the
sweep closes the tracking task with the void reason
([eblume/horkos#35](https://forge.eblu.me/eblume/horkos/issues/35)) instead
of leaving it open as "never dispatched".

The general shape, which recurs: **a value is not a constraint until something
refuses on it.** Warrant recorded the SHA faithfully from day one, displayed it
in the UI, and put it in the PR comment. It still bound nothing.

## Verify during implementation (assumptions to prove, not facts)

- ntfy topic auth: lock `ops-approvals` before trusting it for approvals
  traffic (server currently treats topics as open); confirm whether approvals
  volume plus NVR volume crosses the `ntfy.sh` relay's free tier.
- 1Password: a service account can be granted **read-only** on a single vault
  (believed yes); minting is a gilbert/biometric step.
- Forgejo v15.0.3: exact `workflow_dispatch` semantics for "definition ref vs
  payload ref" (invariant 3 assumes definition-from-dispatched-ref; the
  Phase-1 workflows must therefore only be *reachable* on `main` — confirm a
  branch on the fork can't shadow them, which read-only-on-canonical should
  already guarantee).
- Forgejo dispatch-page URL: can inputs be prefilled via query params? (Turns
  the Phase-1 approval link into one-click-then-confirm.)
- Forgejo repo settings: disable squash-merge without disrupting the existing
  release workflows' push-to-main behavior (the `MAIN_PUSH_TOKEN` main push,
  now retired by the release-PR model).
- Authentik: client-credentials for the agent SA (heph `01KXREAB…`), and the
  WebAuthn stage's user-verification + attestation-restriction options for
  the hardware-key flow.

## One-off scripts (eblume/horkos#6)

The largest-blast-radius class of action — *run this arbitrary script* — gets
its own warrant class rather than an exception to the model: `run-script.yaml`.

The artifact being approved is the script itself. It travels in the request
inputs as the `(script, script_sha256)` pair; Horkos binds the pair at filing
time (the hash must match the body — a 422 otherwise) and freezes both in the
warrant, so what the approver reads on the confirm page is exactly what the
executor will run. The executor workflow re-verifies the hash before running,
as defense in depth: a body/hash mismatch mid-flight is a hard abort, not a
silent divergence.

The executor reports the full run back into Horkos (durable, on the warrant
detail page): exit code, complete stdout and stderr, start/finish epochs, and
the blumeops checkout SHA it actually ran. One run record per warrant; the
report authenticates with the dispatch token as Bearer. The report finds its
warrant by the forge run number Horkos stamps on dispatch.

The blumeops-ci vault carries `horkos-dispatch` (field `token`), a mirror of
`op://blumeops/horkos-forge-token/token` (the horkos-forge PAT). That is
per the one-CI-trust-tier decision above: the tier already includes push to
blumeops main via eblume-scoped PATs (`FORGE_REPO_WRITE_TOKEN` passes
main's push whitelist), so the token adds no new tier — and it
lets CI do the one thing its jobs must do, prove the run to Horkos.

The vault also carries `k3s-run-script` (field `kubeconfig`): a bound,
12-month-expiring token for the `run-script` ServiceAccount in the `horkos`
namespace, with a loopback-only server URL. That is the only non-root k3s
credential, written for — and used only from — warrant-approved
one-off scripts (orphan PV/PVC teardowns). The RBAC lives beside its consumer in the horkos
app dir (`argocd/manifests/horkos/rbac.yaml`) so the capability and its
boundary are reviewed together; the grant is `get`/`list`/`delete` on
`persistentvolumes` plus `get`/`list` on `persistentvolumeclaims` — no
secrets at any scope — and the `https://127.0.0.1:6443` server makes a
kubeconfig that leaks into a run log useless as-is from any other
device. The same identity also holds a second, namespaced grant — the
`run-script-talos-rollout` Role in `argocd/manifests/talos/rbac.yaml`
(`get`/`list`/`patch`/`watch` on the single `talos` Deployment) — covering the
`forge-bot-pat-rotate` rollout of the talos pod.

One credential has to exist in two vaults because its two readers sit on
opposite sides of a fence: 1Password Connect (external-secrets, feeding the
pod) is provisioned `--vaults blumeops`, and the CI service account can read
only `blumeops-ci`. Neither can be widened without handing one side the
other's whole vault. So the mirror is written by `mise run
horkos-forge-provision` — the same ceremony that mints the PAT — on every run,
not just on `--rotate`, which makes that task the drift check as well. A
hand-copied mirror survives exactly until the first rotation, and it fails as
a 401 in a release job that points nowhere near the vault.

The same PAT was also, until eblume/talos#55 and eblume/horkos#9, a
`RELEASE_FORGE_TOKEN` Actions secret in both of those repos — a third and
fourth copy, each rotating independently. Their release workflows now read the
mirror at job time; the leftover Actions-secret copies are deleted by the
values half of `mise run forge-reconcile` on its next human run.

## Deploying horkos

`horkos` is an **automated-sync** ArgoCD application ([[argocd#Sync Policy]])
since 2026-09-04. Merging its `horkos-release-pin` PR — the stable pin PR the
horkos release workflow opens and updates in place on every merge to horkos
`main` (a legacy `horkos-release-vX.Y.Z` PR can still be open until horkos
absorbs it) — is the deploy.
There is no step after it.

**It was manual before, and that was a mistake worth recording.** The
original reasoning was that the approval gate for privileged runs must not
redeploy itself from a merge alone, so deploying it took two human acts:
merge the pin PR, then `argocd app sync horkos` from gilbert. Three things
argued against that in practice:

- **The second act guarded nothing.** The pin PR review and merge is the same
  gate every workload app relies on, `talos` included — an image only reaches
  the manifest through a reviewed merge. Anyone able to run the sync could
  already have merged the PR.
- **It created a deadlock.** The documented way to sync a manual app is `mise
  run request-run argocd-deploy.yaml …`, which horkos must *dispatch*. When
  the merged change was the one that repaired dispatch, that route could not
  run: the request filed, a human approved it, and `consume_and_dispatch`
  failed for the same reason it was already failing. Encountered for real on
  2026-08-26, when the CoreDNS rewrite broke horkos's in-cluster HTTPS calls
  to the forge (eblume/blumeops#708) and every approval became a silent
  no-op — including any that would have deployed the fix. The escape hatch
  was a gilbert sync. With auto-sync the repairing merge deploys itself and
  the deadlock never forms.
- **It relied on memory.** The only reminder to sync lived in the pin PR body,
  which is read once and merged past. v0.5.12 sat undeployed on 2026-09-04
  with the cluster on v0.5.11 and only an `ArgoCDAppOutOfSync` alert to say
  so; the three pins before it were synced only because an agent happened to
  verify its own deploy.

The one concern auto-sync does not address is a pin PR that deploys something
*wrong* — but a manual sync never addressed that either; review does. Nor can
the old warrant app's auto-sync/`argocd-deploy` race recur (heph
`01KZBPDB2WH9QK`): with auto-sync nobody dispatches `argocd-deploy` for horkos
at all.

`argocd app sync horkos` from a host with the CLI (gilbert or ringtail)
still works and is still harmless — it is the same thing the controller does
on its own — but nothing depends on it any more.

## Related

- [[agent-containerization]] — the isolation substrate this builds on
- [[principals]] — the principal inventory; the talos bot's read-only fence is the gate
- [[agent-workspaces]] — isolation model and history
- [[security-model]] — vault and tailnet posture
- [[agent-interactive-access]] — approved sessions vs read-only exploration,
  analysed and deferred (2026-09-18)
- heph: `01KXBNMYGHGDVSR5VTRWYXDRGN` (containerization), `01KXREABVH…`
  (Authentik SA), `01KY57XB…` (SSH fence break), `01KT5Q9HDJ…` (CI zot key
  cycling — subsumed by `blumeops-ci` vault rotation)
