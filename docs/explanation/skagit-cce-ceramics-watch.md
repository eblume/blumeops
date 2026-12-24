---
title: Skagit CCE ceramics watch
modified: 2026-12-21
last-reviewed: 2026-09-01
tags:
  - explanation
  - ringtail
  - decommission
  - paused
---

# Skagit CCE ceramics watch

A NixOS **user** timer on ringtail that watches the Skagit Community &
Continuing Education course catalog for a new ceramics class. First run
2026-08-11 to 2026-09-01: it caught a new ceramics class (Item Number 38826)
the day the college listed it, filed the red heph task, pushed the ntfy alert,
and Erich acted on it; it was then decommissioned per
[eblume/blumeops#779](https://forge.eblu.me/eblume/blumeops/issues/779).
**Revived 2026-12-01** to catch the next quarter's class. This doc is the
record of both runs and the AAR.

**Paused 2026-12-21** (eblume/blumeops#2757): the watch is off again, gated
behind `services.skagitCceWatch.enable` (default `false`) so it can be turned
back on by one line. See [Re-enable](#re-enable) below.

## Second run (2026-12)

Revived after the fall 2026 section (38826, 9/23 – 12/2) ended, to catch the
winter or spring 2027 section, whichever the college lists first. On revival
the catalog's only ceramics listing was 38826. Changes from the first run:

- **Reminders until acknowledged** (the AAR's open item): after the first push,
  the watch re-pushes every 15 minutes (`SKAGIT_CCE_NAG_MINUTES`) until the red
  heph task is done or dropped, for at most 24 h (`SKAGIT_CCE_NAG_HOURS`).
  Reminders run before the catalog fetch, so a catalog outage does not silence
  them; a heph lookup failure keeps them going (the 24 h cap bounds that).
- **No silent first-run baseline for unknown ceramics classes**: the state
  file was deleted at decommission, so the revived watch starts with a
  baseline. `SKAGIT_CCE_ALREADY_SEEN` lists the ceramics items known when the
  change was written (38826); any other ceramics class present on the first run
  alerts instead of disappearing into the baseline.
- **heph from the nix store**: the first run's unit put `~/.cargo/bin` on PATH
  and gated on `~/.cargo/bin/heph` existing; those bins are now deleted at boot
  (`heph-cargo-bin-cleanup.nix`), so the module uses `hephPkg` instead.
- **Topic from the declaration**: the ntfy topic name comes from
  `ntfy/topics.json` via `ntfy/topics.nix`, like the apply watchers.
- **Deploy by merge**: ringtail is auto-apply now ([[auto-apply]]), so merging
  the PR is the deploy. Pausing it again is the same: set the option to `false`
  (see Re-enable and Pause below), or a PR that removes the module.

## Re-enable

The module is gated behind an option set in `nixos/ringtail/configuration.nix`:

```nix
services.skagitCceWatch.enable = false;   # true = the watch runs
```

To turn it back on:

1. Set the option to `true` in `nixos/ringtail/configuration.nix` and open a PR
   (the flag line is the only change needed; the module, script and baseline
   stay as they are).
2. Merge. ringtail auto-applies on merge to main (`ringtail-rebuild.yaml`), so
   the merge is the deploy.
3. Verify on ringtail (as eblume): `systemctl --user list-timers | grep skagit`
   shows `skagit-cce-watch.timer`, and `journalctl --user -u skagit-cce-watch -n 20`
   shows the ticks. The state file is kept across a pause, so the watch resumes
   from its old `known` set: a ceramics class listed during the pause alerts on
   the first tick. Only if the state file was deleted does the first run
   re-baseline, and then `SKAGIT_CCE_ALREADY_SEEN` (38826) stays silent.

To turn it off again: set the option back to `false` in the same place and
merge. The verify is the same, except `list-timers` comes back empty.

Checked at the eval level on 2026-12-21: `nix eval --json
'.#nixosConfigurations.ringtail.config.systemd.user.timers' --apply
builtins.attrNames` (from `nixos/ringtail/`) gives `[myeve-heph-sync,
systemd-tmpfiles-clean]` with the flag `false`, and adds `skagit-cce-watch` with
it `true`.

## Success record

The first run was the success: it caught the fall 2026 ceramics class (38826)
the day the college listed it, with no false alerts and no state loss (see
the AAR below). The second run (revived 2026-12-01) has no recorded ticks
in this doc; its runtime status was not checked when it was paused.

Interest in this watch has come from other people. The next time it is
enabled, **strongly consider making it subscribable**: a per-topic ntfy
channel people opt into, instead of one personal topic. That needs a decision
on who receives alerts and whether the heph task (a personal agenda item)
stays personal, so it is a question for the next enable, not this pause.

## What it was

A systemd **user** timer (`skagit-cce-watch`, every 5 minutes) running a
stdlib-only Python script:

- scrapes the Skagit CCE course catalog category page (public ASPX,
  campusce.net)
- diffs catalog Item Numbers against a baseline state file
- on a new ceramics-sounding title: files a **red** heph task under the
  Ceramics project (course link in the task's context) plus a best-effort ntfy
  push to the self-hosted ntfy's `ceramics` topic (`X-Click` opens the course
  page)

Timeline:

- 2026-08-11: introduced (hourly cadence) — blumeops PR #593
- 2026-08-13: cadence raised to every 5 minutes; ntfy push added (heph task
  01M098EQ1PVFB1A56BD0MSEANC)
- 2026-09-01: it fired — red task "New ceramics class: Ceramics (item 38826)"
  (heph 01M1EWASKR5M3CDG0HZD2V3J2J), first seen 2026-09-01
- 2026-09-01: Erich acted; requested retirement + AAR (eblume/blumeops#779)

## AAR — what worked

- The red heph task was the primary alert and it landed in the agenda: the
  college lists classes without notice, and we caught this one day one.
- The two-channel design did its job: the ntfy push reached the phone with a
  tappable course link; a push failure was never allowed to fail the tick.
- The defensive details paid off through ~3 weeks of operation — first run
  baselines silently, a zero-course parse fails loudly instead of wiping
  state, and the item-number keying prevented duplicate alerts. No false
  alerts, no state loss.

Caveat, honestly logged: the alert took ~45 minutes to get noticed. The ntfy
push used the default iOS alert sound, and the red task waited for the next
agenda pass. If the watch returns in a broader form, make the alert harder to
ignore — a distinct ntfy sound for the topic (ntfy's iOS app allows per-topic
sound settings) or a repeat until acknowledged.

## The pattern (if it returns in broader form)

The general pattern: poll a public catalog/feed → diff on a stable item id →
title-match → file a red heph task (+ best-effort ntfy push). The building
blocks: a systemd **user** timer/oneshot (user scope so `heph` can reach
eblume's spoke over `XDG_RUNTIME_DIR`), stdlib-only Python, a baseline state
file, silent first run, fail-loud-on-empty-parse, and a loose regex net for
the title match. The watch code itself
(`nixos/ringtail/skagit-cce-watch.{nix,py}`) is a usable starting point.

## Pause (second run, 2026-12-21)

Turned off under eblume/blumeops#2757 (asked for "easy to turn back on",
not a decommission). The module, script and baseline constant are kept. The
only change is `services.skagitCceWatch.enable = false` in
`nixos/ringtail/configuration.nix`, and the option's default is `false` in
`nixos/ringtail/skagit-cce-watch.nix`. The ntfy `ceramics` topic stays declared
in `ntfy/topics.json`, so re-enabling needs no topic change.

Verify off (after the merge deploys): as eblume on ringtail,
`systemctl --user list-timers | grep skagit` is empty and
`systemctl --user status skagit-cce-watch.timer` exits non-zero ("could not be
found"). The
state file `~/.local/state/skagit-cce-watch/` stays; it is the baseline a
re-enable would reuse.

## Decommission (first run, 2026-09-01)

No ArgoCD involvement: this was a NixOS *user* unit, and ArgoCD only manages
ringtail's k8s workloads — the host's NixOS is provisioned out-of-band by the
ansible playbook.

Repo side (this PR): deleted `nixos/ringtail/skagit-cce-watch.{nix,py}`,
removed the import from `nixos/ringtail/configuration.nix`, replaced the
reference-card section with a pointer to this doc.

Host side (one-time, after the merge): `mise run provision-ringtail` (from
gilbert) syncs blumeops to ringtail's `/etc/blumeops` and runs
`nixos-rebuild switch --flake /etc/blumeops/nixos/ringtail#ringtail`; the
activation prunes `skagit-cce-watch.{service,timer}`. Done 2026-09-01, from a
session on ringtail itself: `/etc/blumeops` checked out to `624a9f77` by hand
and the same detached `blumeops-nixos-rebuild` unit launched with
`systemd-run` — the play's own pattern minus its vault-backed pre_tasks.
`systemctl --user list-timers | grep skagit` (as eblume) came back empty.
Later rebuilds of that shape are requested instead: `mise run request-run
ringtail-rebuild.yaml <sha> -i revision=<sha> --why "…"` (the
`ringtail-rebuild` warrant, once its polkit grant is on the host).
Optional: `rm -rf ~/.local/state/skagit-cce-watch` (baseline state file).
ntfy: nothing server-side (the topic was client-side only); remove the
`ceramics` subscription on any phone if desired. heph: the Ceramics project
and the success task 01M1EWASKR5M3CDG0HZD2V3J2J stay as the record.
