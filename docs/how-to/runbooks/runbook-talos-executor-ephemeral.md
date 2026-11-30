---
title: "Runbook: Talos Executor Ephemeral Storage"
modified: 2026-11-30
last-reviewed: 2026-11-30
tags:
  - how-to
  - alerting
  - runbook
---

# Runbook: Talos Executor Ephemeral Storage

**Alert names:** `TalosExecutorEphemeralHigh`, `TalosExecutorEphemeralStale`

These alerts watch the talos **executor** container's pod-tmp usage. They exist
so the climb toward the kubelet's eviction line is seen before the kubelet acts.
The eviction that motivated them is [eblume/talos#802](https://forge.ops.eblu.me/eblume/talos/issues/802):
parallel hephaestus builds filled the executor's writable layer and the pod was evicted.

## What the gauge measures

`talos_executor_ephemeral_bytes` is the executor container's `$HOME` (minus the
PVC subPath mounts) plus `/tmp`. It is a **lower bound** on what the kubelet
charges against the executor's ephemeral-storage limit: anything the container
writes outside those two paths is not counted.

The ratio's denominator, `talos_executor_ephemeral_limit_bytes`, is the
executor's own **70Gi** limit, not the pod's 100Gi. The server container's
**30Gi** is covered by the existing `TalosStoreWatermark` rule, not this one.

The gauges are measured by the executor and read by the server, so they are
absent until the first read. Each successful measurement refreshes
`talos_executor_ephemeral_measured_timestamp_seconds`. A failed measurement
leaves the bytes value at its last good reading and increments
`talos_executor_ephemeral_measure_failures_consecutive`. The server never clears
the bytes gauge, so a stale value looks like a quiet one.

## `TalosExecutorEphemeralHigh`

Fires when `talos_executor_ephemeral_bytes / talos_executor_ephemeral_limit_bytes`
stays above 0.8 for 5 minutes. The alert is quiet (`noDataState: OK`) while the
series is absent.

### Triage

1. **Check the fleet.** `mise run agent-health` (Grafana alert state, from
   anywhere). Confirm whether the stale rule is also firing; if it is, the ratio
   may be old and see the next section first.

2. **Confirm the trend.** `mise run agent-metrics 'talos_executor_ephemeral_bytes'`
   and the same query over a window (`max_over_time(...[6h])`) tell you whether
   usage is climbing or a one-off build spiked it.

3. **Find the large directories.** From the talos executor container, in the
   `$HOME` and `/tmp` trees the gauge measures. Session cargo targets are the usual
   cause: about 4.7 GB each per the #802 measurement.

   ```fish
   kubectl -n talos exec deploy/talos -c executor -- sh -c 'du -sh "$HOME"/* "$HOME"/.cache/* /tmp/* 2>/dev/null | sort -h | tail -30'
   ```

   `kubectl` is a gilbert/ringtail job, not a pod job; run it from ringtail.

4. **Remove what is safe to remove.** A session's cargo target is a build cache:
   deleting it costs the next build a rebuild. Do not delete a session directory
   that still has uncommitted work. Check the session worktree is clean and pushed
   before removing anything under `~/sessions/`. If the cleanup is a pod-side
   change rather than a one-off, it belongs in a PR, not a hand edit.

5. **Escalate if it keeps climbing.** If the value keeps rising after cleanup,
   attribute the growth (which session, which build) and add the findings to
   [eblume/talos#802](https://forge.ops.eblu.me/eblume/talos/issues/802).

## `TalosExecutorEphemeralStale`

Fires when either:

- `time() - talos_executor_ephemeral_measured_timestamp_seconds > 900`: the last
  successful measurement is over 15 minutes old. The executor re-measures every
  300 s while idle, so this means measurements have stopped succeeding; or
- `talos_executor_ephemeral_measure_failures_consecutive > 0` (sustained 15 minutes):
  the bytes value is old.

**Treat the ratio as unknown while this fires.** The bytes gauge is the last good
reading, so `TalosExecutorEphemeralHigh` can read low while usage climbs.

### Triage

1. **Check the executor log** for the measurement error. From ringtail:

   ```fish
   kubectl -n talos logs --timestamps deploy/talos -c executor | grep -i 'ephemeral\|pod-tmp\|du '
   ```

2. **Common cause:** the measurement is a `du` over `$HOME` and `/tmp`. A `du`
   that fails on a permission error or a file that disappears mid-walk makes
   the measurement fail every cycle. A slow `du` over very large trees can exceed
   the 900 s window on its own.

3. **Restart the executor** only after the log shows the cause: a restart does not
   fix a `du` that fails for a persistent reason. The report file is removed on the
   executor's startup, so the gauges come back fresh after a successful measurement.

4. Once the gauges are fresh again, the `High` rule is trustworthy; re-run its
   triage above if it is firing.

## Related

- [[runbook-talos-event-loop-lag]] — the sibling talos runbook
- [[observability]] — the observability stack these alerts run on
