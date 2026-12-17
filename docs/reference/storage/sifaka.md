---
title: Sifaka
modified: 2026-12-14
last-reviewed: 2026-10-27
tags:
  - storage
---

# Sifaka NAS

Synology NAS providing network storage and backup target.

## Quick Reference

| Property | Value |
|----------|-------|
| **Dashboard** | https://nas.ops.eblu.me |
| **Model** | Synology DS423+ (DSM 7) |
| **Storage** | 10.9TB RAID 5 (4x Seagate IronWolf 4TB, ST4000VN006) |
| **Role** | Backup target, media storage |
| **Power** | Battery station only, no UPS; restart after power loss is on (see [[power#Failure mode: a sub-second blip powers off sifaka]]) |

## Network Shares

| Share | Path | Purpose | Consumers |
|-------|------|---------|-----------|
| backups | `/volume1/backups` | Borg backup repository | [[borgmatic]] |
| torrents | `/volume1/torrents` | ZIM downloads | [[kiwix]], [[transmission]] |
| music | `/volume1/music` | Music library | [[navidrome]] |
| allisonflix | `/volume1/allisonflix` | Video library | [[jellyfin]] |
| photos | `/volume1/photos` | Photo library | [[immich]] |
| frigate | `/volume1/frigate` | NVR recordings, clips, models | [[frigate]] |
| paperless | `/volume1/paperless` | Paperless document library | [[paperless]] |
| shower | `shower` (SMB share) | Backup source mounted on indri | [[borgmatic]] |
| models | `/volume1/models` | Open-weight LLM archive (see below) | none yet |

indri reaches backups, allisonflix, photos, music, and shower over **SMB** via `darwin/indri/mount-sifaka.sh`. [[borgmatic]] and [[jellyfin]] consume those SMB mounts.

## Model Archive

`/volume1/models` holds open-weight LLM weights pulled ahead of the M5 Ultra Mac Studio (256GB unified memory) so they survive upstream takedowns or license changes. Picks were sized to load in 256GB with room for KV cache, across small (<35B), medium, and large-MoE tiers (~1TB total).

| Setting | Value |
|---------|-------|
| Created | 2026-10-30, in DSM |
| Data checksum | On (Btrfs bit-rot detection; can only be set at creation) |
| Recycle bin | Off |
| Quota | 1.5TB |
| Permissions | `eblume` read/write |
| NFS | None — copy to the consumer over SMB/rsync |

Layout is `/volume1/models/<org>/<repo>`, mirroring the Hugging Face repo id. The share root also holds `download.sh`, the script that defines what was pulled: it runs in a one-off `python:3.12-slim` container (`llm-download`) using `hf download`. Re-running it resumes and skips completed files:

```bash
ssh sifaka 'sudo /volume1/@appstore/ContainerManager/usr/bin/docker start llm-download'
ssh sifaka 'sudo /volume1/@appstore/ContainerManager/usr/bin/docker logs llm-download 2>&1 | grep ==='
```

### Archived models

As of 2026-12-14, 13 models (1022G):

| Tier | Repo | Size | Notes |
|------|------|------|-------|
| small | `mlx-community/gpt-oss-20b-MXFP4-Q8` | 12G | |
| small | `mlx-community/gemma-4-26b-a4b-it-8bit` | 27G | |
| small | `mlx-community/Qwen3.8-27B-8bit` | 28G | Dense; current production `TALOS_MODEL` (via OpenRouter) |
| small | `mlx-community/gemma-4-31b-it-8bit` | 32G | |
| small | `mlx-community/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-8bit` | 32G | |
| small | `mlx-community/Qwen3.6-35B-A3B-8bit` | 36G | |
| small | `mlx-community/Qwen4-35B-A3B-8bit` | 56G | Added 2026-12-14; hoped-for primary talos model on the M5 Ultra |
| medium | `mlx-community/gpt-oss-120b-MXFP4-Q8` | 60G | |
| medium | `unsloth/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-GGUF` | 76G | GGUF (llama.cpp), `Q8_0/` + `mmproj-BF16.gguf` only |
| medium | `mlx-community/Qwen3.8-Flash-Next-oQ6e-mtp` | 141G | |
| large | `mlx-community/MiMo-V2.6-Flash-RL-mxfp4-q8` | 156G | |
| large | `mlx-community/MiniMax-M3.1-Flash-oQ3e-mtp` | 183G | |
| large | `mlx-community/GLM-5.3-Flash-4bit` | 191G | |

**Qwen4-35B-A3B is the hoped-for primary talos model** once the M5 Ultra arrives: an A3B MoE keeps per-token compute low, which matters for Metal prefill. Production stays on Qwen3.8-27B until it is benchmarked on the Mac. The large tier exceeds macOS's default GPU wired-memory limit (~70–75% of unified memory) and needs `iogpu.wired_limit_mb` raised to load.

`hf download` takes one glob per `--include`; extra bare arguments become explicit filenames and silently disable `--include` (the Nemotron Bolt pull fetched only two small files on 2026-10-31 for this reason).

The share and the container were set up by hand, outside Ansible. Moving share, NFS, and container management into `provision-sifaka` is tracked in heph.

## NFS Exports

| Export | Allowed Clients | Squash | Purpose |
|--------|-----------------|--------|---------|
| `/volume1/torrents` | 192.168.1.0/24, 100.64.0.0/10 | unverified (check DSM) | k8s pods |
| `/volume1/music` | 192.168.1.0/24, 100.64.0.0/10 | unverified (check DSM) | k8s pods |
| `/volume1/photos` | 192.168.1.0/24, 100.64.0.0/10 | No mapping | k8s pods |
| `/volume1/frigate` | per-host rule (see PV notes) | No mapping (per PV notes) | k8s pods on ringtail |
| `/volume1/reports` | per-host rule (see PV notes) | No mapping (per PV notes) | Prowler reports |
| `/volume1/paperless` | per-host rule (see PV notes) | No mapping | [[paperless]] on ringtail |

Squash settings are configured in DSM, not in this repo. Photos is `No mapping` per a direct check on sifaka recorded in [[security]] (non-root section, 2026-09-05); frigate, reports, and paperless are `No mapping` per their PV setup notes. Torrents and music are unverified, so check the DSM export rules directly rather than assuming `all_squash`. If NFS mounts fail with permission denied, see [[troubleshoot-sifaka-nfs]].

## Monitoring

Prometheus exporters run as Docker containers, managed by Ansible (`mise run provision-sifaka`).

| Exporter | Port | Purpose |
|----------|------|---------|
| node_exporter | 9100 | System metrics (CPU, memory, disk I/O) |
| smartctl_exporter | 9633 | SMART disk health data |

Scraped by [[prometheus]] via Caddy L4 TCP proxy at `nas.ops.eblu.me:9100` and `nas.ops.eblu.me:9633`. Dashboard: [[grafana]] > Sifaka Disk Health.

## First-Time Setup

These steps were performed once to enable Ansible provisioning. They are documented here for reference if sifaka is ever replaced or reset.

### 1. Enable SSH

DSM Control Panel > Terminal & SNMP > Enable SSH service (port 22).

### 2. SSH Key Authentication

From a tailnet client with an existing SSH key:

```bash
ssh-copy-id eblume@sifaka   # uses password auth initially
```

Synology requires strict permissions on the home directory. On sifaka:

```bash
chmod 755 ~                  # DSM defaults to 777; SSH refuses keys otherwise
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

Home directory path: `/var/services/homes/eblume`.

### 3. Passwordless Sudo for Docker

Ansible needs `become: true` for Docker commands. Create a sudoers drop-in:

```bash
sudo vi /etc/sudoers.d/docker-ansible
```

Contents:

```
eblume ALL=(ALL) NOPASSWD: /volume1/@appstore/ContainerManager/usr/bin/docker
```

This grants passwordless sudo only for the Docker binary — no broader root access.

### 4. Docker Path

Synology installs Docker via Container Manager at a non-standard path:

```
/volume1/@appstore/ContainerManager/usr/bin/docker
```

This is configured in the `sifaka_exporters` role defaults.

### 5. Synology Device Naming

Synology uses `/dev/sata*` (e.g., `/dev/sata1` through `/dev/sata4`) instead of the standard `/dev/sd*` naming. The `smartctl_exporter` cannot auto-detect these devices, so they are passed explicitly via `--smartctl.device=` flags in the Ansible role.

## Tailscale

- Tag: `tag:nas`
- ACL: `tag:homelab` can reach `tag:nas` (general grant)
- **Must run in TUN mode** for NFS — see [[troubleshoot-sifaka-nfs]]

## Backup

Sifaka is the **target** for [[backup|backups]], not a backup source. [[borgmatic]] sends backups TO sifaka, not OF sifaka.

Data protection for sifaka itself currently relies on the Synology RAID 5 configuration, which provides single-disk fault tolerance. Future plans include offsite duplication for additional resiliency.

## Related

- [[troubleshoot-sifaka-nfs]] - NFS permission denied troubleshooting
- [[power]] - Power chain, blip failure mode, and the power-recovery setting
- [[backups|Backups]] - Backup policy
- [[borgmatic]] - Backup system
- [[frigate]] - NVR recordings consumer
- [[immich]] - Photo consumer
- [[jellyfin]] - Media consumer
- [[navidrome]] - Music consumer
