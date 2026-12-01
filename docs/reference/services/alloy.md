---
title: Alloy
modified: 2026-12-01
last-reviewed: 2026-12-01
tags:
  - service
  - observability
---

# Grafana Alloy

Unified observability collector for metrics and logs with three deployments:
1. **Indri (host)** - System metrics and service logs from macOS host
2. **Kubernetes (DaemonSet)** - Automatic pod log collection and service health probes
3. **Fly.io proxy (embedded)** - nginx access log metrics and log forwarding from [[flyio-proxy]]

## Quick Reference

| Property | Value |
|----------|-------|
| **Indri Binary** | `~/.local/bin/alloy` |
| **Indri Config** | `~/.config/grafana-alloy/config.alloy` |
| **K8s Namespace** | `alloy` |
| **K8s Image** | `registry.ops.eblu.me/blumeops/alloy:v1.22.0-0ce3718-nix` (locally built; also alloy-tracing-ringtail) |
| **ArgoCD App** | `alloy-ringtail` (plus `alloy-tracing-ringtail`, same namespace, Beyla eBPF tracing) |
| **Fly.io Config** | `fly/alloy.river` |
| **Fly.io Image** | `grafana/alloy:v1.20.1` (binary copied into nginx container, sha-pinned) |

## Metrics Collected

### From Indri
- System metrics via `prometheus.exporter.unix`
- Textfile collector: `borgmatic.prom`, `zot.prom`, `jellyfin.prom`, `process_memory.prom` (`minikube.prom` retired with the cluster)
- Zot registry metrics from `http://localhost:5050/metrics`
- Pushed to [[prometheus]] via remote_write

### From Kubernetes
- All pod logs via `loki.source.kubernetes`
- Service health probes (blackbox `http_2xx`) for the services listed in `argocd/manifests/alloy-ringtail/config.alloy`, e.g. argocd, grafana, prometheus, loki, miniflux, kiwix, transmission
- The ringtail agent pushes to Prometheus and Loki by their cluster-local Service names, not the `*.tail8d86e.ts.net` ingress names: after a node reboot CoreDNS can capture the host resolvers before tailscaled installs MagicDNS, and `*.ts.net` is then NXDOMAIN from pods until CoreDNS restarts (2026-09-10).

### From Fly.io Proxy
- `flyio_nginx_http_requests_total` — request rate by status/method/host
- `flyio_nginx_http_request_duration_seconds` — latency histogram
- `flyio_nginx_http_response_bytes_total` — response bandwidth
- `flyio_nginx_cache_requests_total` — cache HIT/MISS/EXPIRED counts
- `flyio_nginx_upstream_response_time_seconds` — upstream response time
- Pushed to [[prometheus]] via remote_write directly over the tailnet (`prometheus.tail8d86e.ts.net`), bypassing [[caddy]]: flyio-proxy ACLs do not admit `tag:homelab`, where Caddy on indri runs

## Logs Collected

**Brew services:** tailscale

**mcquack LaunchAgents:** alloy, borgmatic, zot, jellyfin, forgejo, forgejo-runner, and others (see `darwin/indri/config.alloy`)

Logs pushed to [[loki]] at `https://loki.ops.eblu.me/loki/api/v1/push`.

**Fly.io proxy:** nginx JSON access logs pushed to [[loki]] at `https://loki.tail8d86e.ts.net/loki/api/v1/push`, directly over the tailnet, bypassing [[caddy]] for the same ACL reason as metrics.

## Why Built from Source

The Homebrew bottle uses `CGO_ENABLED=0`, which breaks Tailscale MagicDNS. Building with `CGO_ENABLED=1` uses the macOS native resolver.

**Note:** This may no longer be needed now that services use `*.ops.eblu.me` URLs (routed via Caddy) instead of `*.tail8d86e.ts.net`. Should be tested in the future.

## Related

- [[prometheus]] - Metrics storage
- [[loki]] - Log storage
- [[grafana]] - Visualization
