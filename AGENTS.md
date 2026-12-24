# AGENTS.md

Guidance for AI agents working in this repository. See also [[ai-assistance-guide]].

## Overview

blumeops is Erich Blume's GitOps repository for personal infrastructure, orchestrated via tailnet `tail8d86e.ts.net`.

**CRITICAL: Public mirror at forge.eblu.me/eblume/blumeops (forge is canonical) - never commit secrets!**

**Shell:** The user's interactive shell may differ from the current harness
shell, but the user's preferred shell is fish. Configuration is managed by
chezmoi.

** Environment:** The session runs either interactively on a host or as a
talos pod session — two labeled cases below; a talos pod session needs no
detection, its environment is stated by the injected base context.

- **Interactive host** (Claude Code from gilbert (macos/arm64) or ringtail
  (nixos/amd64)): it's OK to use "op" to query for secrets to assist in
  deployment directly, because the user will need to confirm through
  biometric approval.

- **Talos pod session:** the injected base context (the `eblume/agents`
  `AGENTS.md`) states this is a talos pod and is the talos-pod document —
  follow it; work product is gitops PRs, and deployments go through the
  warrant system (§Privileged actions), not direct deploys.

## Rules

1. **Start every task by finding and reading the relevant docs and context**.
2. **Fork + PRs (bot is read-only on canonical).** The `talos` bot has **read**
   on `eblume/blumeops` and authors via its fork `talos/blumeops` — the clone's
   `origin` is the fork, `upstream` is canonical. Branch off `upstream/main`,
   push to `origin`, and open a **cross-repo** PR:
   `tea pr create --repo eblume/blumeops --base main --head talos:<branch>`.
   `git fetch upstream` before working. The bot **cannot** push to
   `eblume/blumeops` or commit to `main` directly (that's a human, from gilbert).
   Issue and comment posts that trigger talos cycles support pragmas (e.g. `!!plan: skip`, `!!noreply`) — the [talos README Pragmas section](https://forge.eblu.me/eblume/talos/blob/main/README.md#pragmas) is the authoritative list; the bare `plan: skip` form is retired.
3. Create, use, and modify tooling via the `mise run` system to provide tooling
   for users and agents. **Tasks whose description starts with `[human]` cannot
   run from an agent pod** — they need the blumeops vault, a tool the talos
   image does not carry, or an ssh route to a host the pod cannot reach. That is
   the fence, not a bug. Check `mise tasks` before reaching for one; if you need
   its *effect*, file a request (see §Privileged actions) or ask.

   Where the blocker is a **missing binary**, guard it at the point of use with
   `"$(dirname "$0")/_require" docker kubectl` under `set -euo pipefail`, so the
   task refuses with an explanation instead of half-running. Guard only what
   mise itself cannot supply — `mise.toml` installs pulumi,
   ansible-core and flyctl into the pod, so those are present inside
   `mise run`. Vault- and route-blocked tasks need no guard: `op` and `ssh`
   already fail legibly on their own.
4. **The lint gate runs automatically.** The pod's entrypoint installs
   prek git hooks (pre-commit + pre-push) into every pool clone whose
   canonical `main` carries a `prek.toml`, and session worktrees inherit
   them — so commits and pushes of blumeops already run the PR prek job's hook
   set (everything except prettier — CI keeps prettier; the pod skips it via
   `SKIP` in pre-push) before anything leaves the pod. Only a human may bypass
   these hooks (`--no-verify`); an agent that hits a hook failure stops and reports it. `mise run agent-lint` is the same gate
   on demand. **Tools resolve in layers:** prek itself is baked into the pod
   image as the default; a repo that needs a particular prek, or any other
   binary its hooks call (`actionlint`, `stylua`), pins it in its own
   `mise.toml`, which the entrypoint preinstalls at boot. `mise use -g` in a
   session lasts only until the next pod roll — the global mise config is
   rewritten from the image every boot, so declare tools in the repo. Agent PR
   checks sit pending until a human clicks approve-and-run, so a lint failure
   caught late costs a review round; `container-version-check` mismatches in
   particular are cheap to catch locally.
5. **Add changelog fragments (all change levels)** - `docs/changelog.d/<name>.<type>.md`
    Types: `feature`, `bugfix`, `infra`, `doc`, `ai`, `misc`
    - **Feature branch/PR** Use branch name: `<branch>.<type>.md`
    - **Direct to main:** Use orphan prefix: `+<descriptive-slug>.<type>.md` (avoids `main.*` collisions)
    - **Flatten slashes to dashes**: branch `agent/foo` → `agent-foo.<type>.md`,
      never `agent/foo.<type>.md`. Towncrier reads flat files only and skips
      subdirectories silently, so a nested fragment is simply lost.
      `mise run changelog-check` catches it, and **Docs Checks** runs on every PR.
    - **No fragment?** A branch that warrants no changelog entry adds an empty `<branch>.skip.md`.
      The pre-push hook and the Docs Checks "Branch adds a changelog fragment" job fail a branch with no
      fragment; towncrier ignores `*.skip.md`, and release-kit deletes them at release.
    - **Brief and declarative**: the fragment is a scannable summary of
      *what* changed, not a narrative of *how* it was verified. Try to
      keep it under 3 sentences (prefer one). Verification detail,
      investigation findings, and caveats belong in the PR description
      or commit messages, not the fragment.
6. Create, use, and modify forgejo workflows to enforce PR validity.
7. **Verify deployments** - `mise run agent-health` (Grafana alert state; works
   from anywhere). For anything alerts don't answer — restart counts, pod ages,
   whether last week's change moved the needle — `mise run agent-metrics
   '<promql>'` queries Prometheus through Grafana with the same credential.
   `increase(metric[30d])` covers "how much over the last month" in one query.
   `mise run services-check` is the fuller `[human]` check — it needs kubectl
   and ssh, so it is a gilbert job.
8. **Incident lesson, config-shape in origin?** After fixing an incident
   that was a config shape that only failed at runtime, check
   [[add-a-flake-invariant]] for whether it warrants a flake invariant
   (`invariants.nix` guard) so the reintroduction fails CI.
9. **Code comments are for *weird* code — non-obvious mechanics only.**
   A comment earns its place when the code can't be understood at a
   glance or a basic grep: a workaround, a hidden constraint, an ordering
   requirement. History, motivation, and "why we changed it" belong in
   commit messages and PR bodies, not in the code.
10. **Auto-apply lint on host-path PRs.** A PR whose diff touches an
   auto-apply host path applies all of main to that host at merge: run
   `mise run lint-auto-apply` (`--pending` before a PR exists, `<pr>`
   once it does) and paste/refresh its block (`Auto-apply: <host>` line
   plus the pending list) in the PR body; the `Lint / auto-apply` CI
   job enforces it ([[auto-apply]]).
11. **A workflow that can run outside a PR declares a failure sink.** Push, schedule,
   release and `workflow_run` workflows need one of:
   - a `failure()` step that calls the registered reporter. The exact shape:
     ```yaml
     steps:
       - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
       - name: Report failure
         if: failure()
         uses: ./.forgejo/actions/report-run-failure
         with:
           workflow: <workflow file stem>
     ```
     The `./` action path needs the repo checked out, hence the checkout step.
     The aspect checks the `if:` and the `uses:` path; `with:` is the reporter's
     required input. Never an inline `run:` curl filer; the aspect does not count it.
   - a Grafana alert on `forgejo_actions_last_success_timestamp_seconds` for that
     workflow in `argocd/manifests/grafana-*/alerting.yaml`, or
   - a one-line-reasoned exemption in `aspects/no-silent-workflow-failure/sinks.yaml`.

   Details: [[aspects]] `no-silent-workflow-failure`. When adding a *new sink type*
   (a new reporter, or the first alert sink), run the manual assessment in that
   aspect's `ASPECT.md` and record it in `sinks.yaml` `evidence`. Another workflow
   on an existing sink does not repeat it.

## Project Structure

```
./docs/                 # documentation (Diataxis, Quartz)
./docs/changelog.d/     # towncrier fragments
./.forgejo/             # forgejo-runner actions and workflows
./mise-tasks/           # scripts via `mise run`
./ansible/playbooks/    # ansible (indri.yml primary)
./ansible/roles/        # indri service roles
./argocd/apps/          # ArgoCD Application definitions
./argocd/manifests/     # k8s manifests per service
./fly/                  # fly.io proxy for public routing
./pulumi/               # Pulumi IaC (tailnet ACLs, dns, cloud)
~/.config/{nvim,fish}   # user's shell config, managed by chezmoi
~/code/personal/        # user's projects
~/code/personal/zk      # user's zettelkasten (Obsidian-sync). Reference-data source; migrating into heph docs (hephaestus).
~/code/3rd/             # mirrored external projects
```
This is just an overview — explore `docs/` for the rest. When you
encounter wiki-links (`[[like-this]]`) it is referring to docs/ cards.

## Privileged actions: request, don't ask

Agents cannot deploy, build containers, or run vault-backed scripts directly
— and don't need to ask for them in prose either. **File a request:**

```fish
mise run request-run <workflow> <full-40-char-sha> --pr <N> \
    [-i key=value ...] --why "one line"
```

Pass `--repo owner/name` when the PR the request is about lives in another
repo (e.g. `--repo eblume/talos`) — the workflow, the bound SHA, and the
dispatch stay blumeops; only the attached PR moves.

It validates the request against `warrant-policy.yaml` **on main**
(unknown, `class: deny`, or `class: auto` actions are refused at request time), then records
it as a PR comment, a heph task, and an entry in the approval queue. A human
approves in Horkos (né Warrant), which dispatches the workflow. Requestable today:
`argocd-deploy.yaml`, `argocd-sync-apps.yaml`, `deploy-fly.yaml`,
`run-script.yaml`, and `forge-bot-pat-rotate.yaml`. `ringtail-rebuild.yaml`
and `provision-indri.yaml` are
`class: auto`, so `request-run` refuses them — a push to main touching their
watched paths *is* the approval (auto-apply), with `workflow_dispatch` as the
manual fallback ([[auto-apply]]).
`argocd-deploy.yaml` also accepts
`revision=declared` for tag-tracking apps: sync the revision the Application on
main already declares, without re-pointing it (the bound SHA is the commit
declaring it).

**File it, don't recommend it.** `request-run` works from the agent pod, and
PR-branch SHAs are dispatchable pre-merge (Forgejo serves fork PR heads from
the canonical repo, so the runner's checkout finds them). Never end a session
by telling the human to run `request-run` — or worse, a `[human]` mise task —
for a requestable workflow: file the request yourself and link it in the PR.

**A PR body ends at the merge.** It describes the code in that PR and how to
review or deploy-test it **before** merge — nothing after. Anything outside
the diff takes one of three shapes: (1) automatic on merge (auto-sync apps,
container builds); (2) a warrant the post-merge cycle files, where the human
only approves; or (3) a `- [ ]` item in the linked issue's `## Human steps`
comment, for acts the forge cannot see. A PR carrying shape 2 or 3 must
reference an open issue, or the act has nowhere to live. The human list lives
on the issue, never the PR.

`mise run verify-runs` closes the loop afterwards; `mise run agent-health`
checks the fleet without cluster access. Adding a new privileged workflow
means adding its `warrant-policy.yaml` entry **in the same PR** — capability
and boundary get reviewed together.

See [[request-a-privileged-run]], [[horkos]], and
[[warrant-approval-gated-runs]] for the design and its invariants.

## Service Deployment

### Kubernetes (ArgoCD)

All Kubernetes workloads (including ArgoCD itself) run on ringtail's k3s cluster via ArgoCD (app-of-apps).

**Workload apps sync themselves.** A manifest change merged to `main` reaches
the cluster on its own, within ArgoCD's reconciliation interval — the PR review
and merge *are* the gate ([[argocd#Sync Policy]]). **Do not follow a merge with
a deploy.** It is not merely redundant: you are racing the auto-sync your own
merge started, and `argocd app set` loses that race with `another operation is
already in progress`.

Four applications are **manual** by design, each with its reason stated in its
manifest: `apps`, `argocd`, `cloudnative-pg-ringtail`,
`external-secrets-crds-ringtail`. Those are the ones that do need an
explicit deploy after merge.

`horkos` auto-syncs like every other workload app (since 2026-09-04; it was
manual before). Merging its `horkos-release-pin` PR *is* the deploy — the
stable per-service pin PR, updated in place on each release (a legacy
`horkos-release-vX.Y.Z` PR can still be open until horkos absorbs it) —
including a pin that repairs horkos's own dispatch, which is exactly why it
must not depend on the warrant path to reach the cluster; see
[[warrant-approval-gated-runs#Deploying horkos]].

**PR workflow:**
1. Create branch, modify `argocd/manifests/<service>/`
2. Push. Sync the `apps` app if the Application definition itself changed.
3. Optional, to test before merging: `argocd app set <service> --revision <branch> && argocd app sync <service>`
4. Merge. An auto-sync app deploys itself. Only if you pinned in step 3, undo
   it: `argocd app set <service> --revision main`

**Commands:** `argocd app list|get|diff|sync <app>`

**From an agent session** the `argocd` CLI works, but *read-only*: the pod
image wraps it with the `talos-argocd-readonly` account (get on applications and
projects, nothing else — no sync, no logs, no exec, and Secret values are
masked server-side). Use it to *inspect* — `argocd app list`, `argocd app
get/diff <app>` — to confirm deployed reality instead of inferring it from
repo state. There is still no cluster access (`kubectl` is a dead-end by
ACL design). For anything that mutates, the only path is `mise run
request-run argocd-deploy.yaml …` (see §Privileged actions), and it is
warranted for one of three reasons: one of the four manual apps, pinning an
application to a revision, or undoing such a pin. If you are reaching for it
because you just merged a manifest, stop — that deploy has already happened.

**Login:** `argocd login argocd.ops.eblu.me --sso` (opens browser for Authentik SSO). Admin fallback for break-glass: `argocd login argocd.ops.eblu.me --username admin --password "$(op read 'op://vg6xf6vvfmoh5hqjjhlhbeoaie/srogeebssulhtb6tnqd7ls6qey/password')"`

### Indri (nix-darwin + Ansible)

Native services: Forgejo, Zot, Caddy, Borgmatic, Alloy. The system profile
is the `darwin/indri` flake (nix-darwin, apply runbook [[provision]]); the
play rebuilds it ahead of the service roles.

```fish
mise run provision-indri                    # full (rebuild + roles)
mise run provision-indri -- --tags <role>   # specific role only
mise run provision-indri -- --tags rebuild  # generation only, zero op prompts
mise run provision-indri -- --check --diff  # dry run
mise run indri-flake-check                  # pre-apply build, on indri
```

### Routing

| Domain | Mechanism | Reachable from |
|--------|-----------|----------------|
| `*.eblu.me` | Fly.io proxy (Tailscale tunnel) | public internet |
| `*.ops.eblu.me` | Caddy on indri | k8s pods, containers, tailnet |
| `*.tail8d86e.ts.net` | Tailscale MagicDNS | tailnet clients only |

Check tailscale serve: `ssh indri 'tailscale serve status --json'`

**Forge: use `forge.ops.eblu.me` for all programmatic access.** The private
forge's public/private split ([eblume/blumeops#1208](https://forge.eblu.me/eblume/blumeops/issues/1208))
is moving its `ROOT_URL` from the public name to `forge.ops.eblu.me`;
`forge.eblu.me` will then serve only the static read-only public mirror
(code + tags, no API — non-git paths 302 to the private instance).
In-cluster HTTPS to the public name never worked once the CoreDNS alias
existed (indri's Caddy holds no cert for it) and dies outright after the
alias is retired. Use `forge.eblu.me` URLs only for the exposed repos'
public clone/browse and human-facing links. See
[[argocd#Why the Applications say forge.ops.eblu.me]].

## Releases

The release PR is the release. A `release vX.Y.Z` PR — prepared with the shared
release kit's `cut-release` (eblume/release-kit `docs/how-to/cut-a-release.md`) —
carries the towncrier-built CHANGELOG section (fragments consumed, older minor
series rotated into `docs/changelog/archive/`), the root `version` file bump, a
blurb under the section heading for minor/major releases, the indri
`caddy_docs_version` pin bump, and the docs `current-version` in
`service-versions.yaml` (the kit's repo hook). Merging it is the release decision:
`release.yaml` detects the version change on push to main, builds the docs
tarball, and tags + publishes the Forgejo release via `eblume/release-kit@v0.1.1`.
No dispatch, no main push, no PAT ([[update-documentation]]).

## Container Releases

```fish
mise run container-list                       # show images/tags
```
`container-list` reads `registry.ops.eblu.me`, which is tailnet-only. From an
agent pod, route it through the sidecar — `ALL_PROXY=socks5://localhost:1055
mise run container-list`. Without it the task now fails loudly rather than
reporting every container as untagged.
Container builds are merge-triggered: a push to main touching `containers/`
builds the changed containers and pushes them to zot, container PRs get the
build as a check, and horkos opens the kustomization pin PR on the push
webhook — no warrant, no dispatch ([[build-container-image]],
eblume/horkos#17 step 5).
The Image Pins PR check resolves kustomization pins under registry.ops.eblu.me against the registry, so a pin PR sits red until the merge-time build has pushed the tag — that red is the intended order, not a failure to work around.
**New services should use locally built containers** (Nix `dockerTools`,
pulled from `registry.ops.eblu.me` with source mirrored on
forge.ops.eblu.me) for supply-chain control. This is guidance for new work,
not a campaign to retroactively localize everything — some upstream images
(e.g. frigate's TensorRT build, immich's CUDA ML stack, the CloudNativePG
PostgreSQL operands) are impractical to rebuild and stay on their upstream
registries.

**After a build run** (merge-triggered), verify the
workflow succeeded before proceeding:

```fish
mise run runner-logs                          # find the run number
mise run runner-logs <run#>                   # see jobs in the run
mise run runner-logs <run#> -j <N>            # fetch logs on failure
```

This also works for other forge repos (`--repo eblume/talos`).

**Read pinned flake inputs from the Nix store, never a fresh clone.** To
read the source of a pinned input (nixpkgs, uv2nix, …), resolve its
store path — `nix eval --raw --impure --expr '(builtins.getFlake (toString ./containers)).inputs.nixpkgs.outPath'`,
or `nix flake archive --json ./containers` — and read it there; cloning
nixpkgs or another large upstream to read a pinned tree stalls the
session for minutes and isn't even the pinned revision. Git trees
otherwise come from forge mirrors, never github.com (see `## Third-Party
Projects`); give any command that could run for minutes an explicit
`timeout`.

## Third-Party Projects

Ask user to mirror on forge first, then clone to `~/code/3rd/<project>/`.

### Sporked Projects

Some mirrored projects are "sporked" — a floating-branch soft-fork strategy
where local patches are continuously rebased on top of upstream. See
[[spork-strategy]] and [[create-a-spork]] for the full methodology.

Sporked projects live in `~/code/3rd/<project>/` with three remotes:
`origin` (eblume/ fork on forge), `mirror` (mirrors/ on forge), `upstream`
(canonical). The `blumeops` branch is the default; `deploy` merges everything.

Create a new spork: `mise run spork-create <mirror-name>`

## Task Discovery

BlumeOps tasks live in [hephaestus](https://forge.eblu.me/eblume/hephaestus) (`heph`),
the user's self-hosted context/task system. The CLI is a thin client of the
local `hephd` daemon. (This replaced the retired `blumeops-tasks` mise task,
which read from Todoist.) If this agent doesn't have access to heph, there is a problem, and the agent should propose a fix to add it depending on the current context.

### Reading tasks

```fish
heph list --project Blumeops --json --due # outstanding Blumeops tasks as JSON
heph show <node_id>                       # one task with its scalars
heph context <node_id>                    # print the task's canonical-context doc
heph log <node_id>                        # print the task's latest log entries
```

JSON rows carry `node_id` (use this as `<ID>` in all commands below), `title`,
`state`, `do_date`/`late_on` (epoch ms), `recurrence` (RFC-5545), and
`attention` (red|orange|white|blue — a1–a4 urgency tiers; blue = on-deck).

### Manipulating tasks

```fish
heph done <node_id>                   # mark done (recurring tasks roll forward)
heph drop <node_id>                   # mark dropped
heph skip <node_id>                   # skip a recurring task's current occurrence
heph log <node_id> "text"             # append a log entry
heph context <node_id> --append "…"   # append to the canonical-context doc (--body replaces; `-` reads stdin)
heph edit <node_id> --do-date +3d     # reschedule; also --late-on/--recur/--attention/--project (`none` clears)
heph task "Title" --project Blumeops --do-date fri --attention white  # create a task
```

Date forms: `today|tomorrow|+3d|fri|YYYY-MM-DD`. Recurrence: presets
(`daily|weekly|monthly|yearly|weekdays`) or natural language (`"every 3 days"`).

Conventions: don't save TODOs to agent memory. Code-work progress lives in
the forge thread — don't file heph tasks to track or remind about code work
in talos-managed repos; file new work as a forge issue/PR instead. File a
heph task under the Blumeops project only for human actions needed *entirely*
outside of talos/blumeops — chores, projects, ideas, shopping lists, stuff
like that (e.g. if Erich asks to research good gifts, file "buy a gift for
X"). When completing a recurring chore Erich himself filed (e.g. "BlumeOps
doc review"), `heph log` a short note of what was done, then `heph done` it.

Most operational scripts are stored in `./mise-tasks/`. For scripts with any logic or
complexity, use uv run --script 's with explicit dependencies. CI workflows are plain
YAML steps; heavy container work is nix builds or docker runs, not dagger
pipelines. Mise tasks are for
development processes and operations - tools for the user or the agent.

## Credentials

Root store is 1Password. Never expose directly - use existing patterns (ansible
pre_tasks, external-secrets, scripts with `op` CLI). It's ok to use `op item
get` without `--reveal` to explore what secrets are available, however.

Prefer `op read "op://vault/item/field"` over `op item get --fields` to avoid
quoting issues with multi-line values.

remote-agent sessions operate with a restricted service token that provides access only to the "agents" vault. Some scripts will fail to work - it is OK to propose changes to the workflow or to request new credentials to accomplish the goal, but this must always involve user approval by design.
