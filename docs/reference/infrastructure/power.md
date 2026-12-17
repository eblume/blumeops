---
title: Power
modified: 2026-12-14
last-reviewed: 2026-09-22
tags:
  - infrastructure
  - reference
---

# Power Infrastructure

The homelab runs on battery-backed power to survive grid outages. Since the
home-office rewiring of 2026-09-21 the battery station and the UPS are two
tiers, not one chain: only the two servers and their switch get the UPS.

## Power Chain

```
AC Grid (120V) → Anker SOLIX F2000 ─┬─→ CyberPower CP1000PFCLCD → indri, ringtail, ethernet switch
                                    └─→ everything else (sifaka, UX7, Starlink, desk, peripherals)
```

| Stage | Device | Notes |
|-------|--------|-------|
| **Grid** | 120V AC mains | Charges the battery station |
| **Battery** | Anker SOLIX F2000 GaNPrime | 2048Wh portable power station; everything in the office runs through it |
| **UPS** | CyberPower CP1000PFCLCD | 1000VA / 600W, pure sine wave output, fast transfer; servers only |

## Devices on UPS

| Device | Role |
|--------|------|
| [[indri]] | Primary server |
| [[ringtail]] | GPU compute / gaming PC |
| Ethernet switch | The UniFi Flex Mini the servers hang off ([[unifi]]) |

## Devices on the battery station only

| Device | Role | Outage behaviour |
|--------|------|------------------|
| [[sifaka]] | NAS | Can power off on the station's transfer blip; restarts itself on power return (see below) |
| UniFi Express 7 | WiFi router | Same; expect a brief network drop during a grid outage |
| Starlink | Satellite internet uplink | Same |
| Standing desk, monitors, chargers | Office | Same |

## Why the split

Before the rewiring every device sat behind the UPS, which was oversubscribed:
transient loads such as raising the standing desk (its motors are the largest
single draw in the office) while ringtail was under heavy load pushed the UPS
past 600W and it alarmed. Moving everything but the servers and their switch
onto the battery station keeps the UPS's headroom and its pure-sine, fast-transfer
output for the two hosts that cannot tolerate a power blip.

The cost is that the router and Starlink now ride the battery station's slower
transfer, so a grid outage can still drop the network briefly even though the
servers stay up. There is no wire routing today that avoids this; a second,
larger UPS would.

## Failure mode: a sub-second blip powers off sifaka

On 2026-12-08 at about 12:55 PST a grid blip of under a second got through the
battery station's transfer. indri, ringtail and the desk switch stayed up on the
UPS. Everything on the battery station alone rebooted: the UX7, the Flex Mini by
the router, and sifaka. WiFi came back by itself, but sifaka stayed off for six
days until someone powered it on by hand. While it was down:

- Every sifaka NFS mount on ringtail hung (frigate, navidrome, audiobookshelf,
  immich, paperless, torrents), and the stuck I/O pushed ringtail's load past 50.
- The nightly paperless-media dump hung on that mount, which failed the whole
  borgmatic run, including the BorgBase offsite archive
  ([eblume/blumeops#2694](https://forge.ops.eblu.me/eblume/blumeops/issues/2694)).

The only signal was borg failures. No alert fires on sifaka being unreachable.

sifaka stayed off because DSM's power-recovery setting ("Restart automatically
when power issue is fixed", `enableRCPower` in `/etc/synoinfo.conf`) was off. It
was turned on 2026-12-14, from the shell rather than the DSM UI:

```bash
ssh sifaka 'sudo /usr/syno/bin/synowebapi --exec api=SYNO.Core.Hardware.PowerRecovery method=get version=1'
ssh sifaka 'sudo /usr/syno/bin/synowebapi --exec api=SYNO.Core.Hardware.PowerRecovery method=set version=1 rc_power_config=true'
```

With that setting on, a blip costs a reboot instead of an outage that lasts until
someone notices. The plan is to buy a second UPS for the network and NAS stack
(UX7, Starlink, the router-side Flex Mini, sifaka), so that a blip costs
nothing. That UPS has not been bought yet.

## Related

- [[hosts]] - Device inventory
- [[unifi]] - Network topology
- [[restart-indri]] - Indri shutdown and startup procedure
- [[restart-ringtail]] - Ringtail shutdown and startup procedure
