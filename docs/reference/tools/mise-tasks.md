---
title: Mise Tasks
modified: 2026-10-24
last-reviewed: 2026-10-17
tags:
  - reference
  - tools
  - mise
---

# Mise Tasks

Operational tasks for BlumeOps, run via `mise run <task>`. Tasks live in
`mise-tasks/`; descriptions come from each script's `#MISE description=`
directive and argument parsing from `#USAGE` directives.

Run `mise tasks --sort name` for the live list with descriptions.

| Task | Description |
|------|-------------|
| `agent-health` | Fleet health via Grafana alert rules, using the talos-m2m JWT (agent-usable) |
| `agent-lint` | Run the CI lint gate (prek hookset) locally before pushing |
| `agent-metrics` | Run a PromQL query against Prometheus via Grafana, as the talos-m2m identity |
| `aspects` | Run the aspect suite (aspects/) — durable instance rules with red/green fixture meta-tests; --repo PATH targets another managed repo; budgets 10 s/test, 120 s/repo |
| `forge-reconcile` | [human] Reconcile eblume's forge desired state — the talos + horkos-forge bots' collaborations, webhooks, labels, and the delete-branch-after-merge repo setting (repos.json) and branch protections (protections apply only from a human run); `--check` is the single forge drift check (weekly + same-repo PRs); the convention is in [[declared-state-files]] |
| `ai-sources` | Concatenate all BlumeOps source files for AI context |
| `branch-cleanup` | [human] Delete branches that have been merged into main (local and remote); `--all-repos` sweeps managed repos (canonical only, remote only; dry run unless `--execute`) |
| `changelog-check` | Validate changelog fragments are flat files in docs/changelog.d/ |
| `container-list` | List available containers and their recent tags |
| `container-pin-check` | Check that kustomization image pins under registry.ops.eblu.me exist in the registry |
| `container-version-check` | Validate container version consistency across nix derivations and service-versions.yaml |
| `dns-acme-cleanup` | [human] Delete orphaned ACME challenge TXT records in eblu.me |
| `dns-preview` | [human] Preview DNS changes to eblu.me with Pulumi |
| `dns-up` | [human] Apply DNS changes to eblu.me with Pulumi |
| `docs-check-frontmatter` | Check that all docs have required frontmatter fields |
| `docs-check-links` | Validate all wiki-links point to existing doc files |
| `docs-build-tarball` | Build the Quartz docs site in a node:22-slim container and package it as a tarball |
| `docs-preview` | [human] Build docs and serve locally, opening to a specific card |
| `docs-review` | Review the most stale documentation card by last-reviewed date |
| `docs-review-stale` | Report docs by git-last-modified date, highlighting stale ones |
| `docs-review-tags` | Print frontmatter tag inventory across all docs |
| `ensure-k3s-ringtail-kubectl-config` | [human] Ensure kubectl config for k3s-ringtail is set up on this workstation |
| `fly-deploy` | [human] Deploy the Fly.io public proxy |
| `fly-reload` | [human] Reload Fly.io proxy nginx config (re-resolves upstream DNS) |
| `fly-setup` | [human] One-time setup: configure Fly.io secrets and certs (idempotent) |
| `fly-shutoff` | [human] Emergency shutoff: stop all Fly.io proxy machines |
| `forge-api` | Authenticated Forgejo API call against forge.ops.eblu.me (api-token from the blumeops vault) |
| `frigate-export-model` | [human] Export YOLOv9 model weights to ONNX for Frigate NVR via docker run |
| `generate-authentik-venv-lock` | Regenerate containers/authentik/venv-lock.nix (the resolved third-party venv closure, IFD-free eval data for #1860) from the pinned trio + sources.nix rev; keeps `containers/authentik/make-venv.py` byte-exact with the pinned pyproject-nix; `--check` (the Lint freshness gate) fails on drift |
| `indri-flake-check` | [human] Build indri's darwin configuration on indri (pre-apply check) |
| `horkos-test` | Run the repo-tooling unit tests — request-run, verify-runs, the auto-apply lint, and the lint scope check (no network, no cluster) |
| `mirror-create` | [human] Create a new upstream mirror in the mirrors/ Forgejo org |
| `mirror-push-wire` | [human] Create the forge push mirrors for the fly static mirror (prints the public keys to commit) |
| `mirror-update-pats` | [human] Push the current GitHub PAT onto every forge pull mirror on indri |
| `ollama-down` | [human] Scale the ollama inference service down (replicas 1 -> 0) to free the RTX 4080 |
| `ollama-up` | [human] Scale the ollama inference service up (replicas 0 -> 1) for an evaluation window |
| `op-backup` | [human] Encrypt a 1Password .1pux export and send to indri for borgmatic |
| `openrouter-probe` | Per-provider OpenRouter probe: effort sensitivity, empty-completion, error/429 rates (agent-usable) |
| `openrouter-reconcile` | [human] Reconcile the OpenRouter workspace guardrail against openrouter/guardrails.json (spend limit, reset interval, ZDR/training/BYOK flags, content-filter builtins); `--check` exits 1 on drift, `--dry-run` prints the PATCH, the plain run applies and reads back (run from gilbert: the management key is in the blumeops vault) |
| `pending-deploys` | Report first-party image releases not yet pinned/deployed on main, plus open pin-bump PRs |
| `pr-comments` | Read all comments, reviews and review threads on a PR |
| `provision-indri` | [human] Run ansible playbook to provision indri |
| `provision-sifaka` | [human] Run ansible playbook to provision sifaka |
| `pulumi-restore-check` | [human] Verify the pulumi stack backup is restorable (extract from the newest borg archive, import into scratch file:// backends, shred) |
| `prune-ringtail-generations` | [human] Prune old NixOS generations on ringtail, preserving rollback safety |
| `reconcile-authentik-principals` | [human] Reconcile live Authentik against the principals/retiring rosters: list unknown live accounts, and `--delete --apply` empties the retiring queue (zot key gate + Grafana JIT-user sweep); the flow is in [[manage-authentik-principals]] |
| `request-run` | Request a privileged workflow run (approval-gated; see warrant-approval-gated-runs) |
| `rip-cd` | [human] Rip an audio CD to FLAC in a staging dir with disc IDs, CD-TEXT and MusicBrainz candidates (indri's Pioneer drive) |
| `rip-cd-finish` | [human] Tag a rip-cd staging dir from its metadata.json and file it into the music library (indri) |
| `rip-video` | [human] Rip a DVD or Blu-ray with makemkvcon into a staging dir with a title inventory for labeling (indri's Pioneer drive) |
| `rip-video-finish` | [human] File a rip-video staging dir into the Jellyfin library per its metadata.json (indri) |
| `review-compliance-reports` | Summarize the latest Prowler security-scan reports from sifaka |
| `runner-logs` | List recent Forgejo Actions runs or fetch logs for a specific job |
| `seed-secrets` | [human] Seed on-host secret files from the vault (ringtail, indri) |
| `service-review` | Review the most stale service for version freshness |
| `services-check` | [human] Check that all services are online and responding |
| `spork-create` | [human] Create a spork (floating-branch soft-fork) of a mirrored upstream project |
| `tailnet-preview` | [human] Preview tailnet changes with Pulumi |
| `tailnet-up` | [human] Apply tailnet changes with Pulumi |
| `talos-authkey-sync` | Sync the Pulumi tag:talos Tailscale auth key into 1Password (for the talos-pod ExternalSecret) |
| `unifi` | [human] Home network (UniFi UX7) as code: `export [--check]` snapshots the live config into `network/unifi/`; `plan [--secrets]` diffs the YAML's declared fields against the UX7; `apply [--yes] [--core]` writes them (dry run by default) |
| `verify-runs` | Sweep open Approve tasks: match to workflow runs, close settled ones (warrant Phase 2 audit); report horkos self-filed requests from the queue. Needs heph: a broker-only agent session has no hephd, so it skips the sweep and exits 0 |
| `horkos-forge-provision` | [human] Provision the horkos-forge forge identity + dispatch PAT (gilbert, human-run) |

`agent-health` and `agent-metrics` read Grafana through the talos broker when
`TALOS_BROKER_URL` and `TALOS_BROKER_TOKEN` are both set (Bearer auth, no
`op` read or Authentik grant); with either unset they use the direct
`agents`-vault path above.

The forge reads of `request-run`, `verify-runs`, `pending-deploys`,
`lint-auto-apply`, `pr-comments` and `runner-logs` take the same broker when
both are set (`<broker>/api/v1`, Bearer); writes stay direct.

## Indri ssh legs: verify in-band

Tailscale SSH on indri exited 0 for any remote failure (upstream
tailscale/tailscale#18256; the fix #20626 is still open), so the indri
legs of `indri-flake-check`, `services-check`, `mirror-update-pats` and
`pulumi-restore-check` never trust ssh's rc: each remote command prints a
success sentinel (or validated output) only after it has actually run,
and the local side requires it. See [[indri]] §Nix. (blumeops#1379)

## Related

- [[ansible]] — Configuration management
- [[argocd-cli]] — ArgoCD deployment workflows
- [[probe-openrouter-model]] — Per-provider OpenRouter probe for model providers
- [[pulumi]] — DNS and Tailscale IaC
- [[qart-tuner]] — QR code art generator (`utils/qart/`)
