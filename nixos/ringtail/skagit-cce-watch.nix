# Watch the Skagit CCE course catalog for a new ceramics class.
#
# The college adds classes without notice, so this polls the public catalog
# category (catId=47) and files a RED heph task into eblume's heph, plus a
# repeating ntfy push, the first time a ceramics-titled class appears. The
# watch logic and its alert policy live in skagit-cce-watch.py (read raw, so
# no Nix string escaping to keep in sync); this module is the schedule and
# packaging. History, AAR and how to re-enable:
# docs/explanation/skagit-cce-ceramics-watch.md.
#
# Off by default. ringtail/configuration.nix sets services.skagitCceWatch.enable
# to false; flip it to true to turn the watch back on.
{ config, pkgs, lib, hephPkg, ... }:

let
  cfg = config.services.skagitCceWatch;
  home = "/home/eblume";
  # Real dir under eblume's home (not /nix/store), so it survives rebuilds and
  # holds the known-item-number baseline across runs.
  stateDir = "${home}/.local/state/skagit-cce-watch";

  ntfyTopics = import ../../ntfy/topics.nix { inherit lib; };
  ntfyTopic = (lib.findFirst (t: t.name == "ceramics")
    (throw "ntfy/topics.json: skagit-cce-watch needs the `ceramics` topic declared")
    ntfyTopics).name;

  watch = pkgs.writeText "skagit-cce-watch.py"
    (builtins.readFile ./skagit-cce-watch.py);

  run = pkgs.writeShellScript "skagit-cce-watch" ''
    set -euo pipefail
    export HOME=${home}
    export PATH=${hephPkg}/bin:$PATH
    export SKAGIT_CCE_STATE_DIR=${stateDir}
    export SKAGIT_CCE_PROJECT="Ceramics"
    export SKAGIT_CCE_NTFY_URL="https://ntfy.ops.eblu.me"
    export SKAGIT_CCE_NTFY_TOPIC="${ntfyTopic}"
    export SKAGIT_CCE_NAG_MINUTES=15
    export SKAGIT_CCE_NAG_HOURS=24
    # Ceramics classes already listed when this was written (the fall 2026
    # section). The first run baselines these silently and alerts on any other
    # ceramics class it finds.
    export SKAGIT_CCE_ALREADY_SEEN="38826"
    exec ${pkgs.python3}/bin/python3 ${watch}
  '';
in
{
  options.services.skagitCceWatch.enable = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = ''
      Run the Skagit CCE ceramics catalog watch (user timer, every 5 minutes).
      See docs/explanation/skagit-cce-ceramics-watch.md for the re-enable path.
    '';
  };

  config = lib.mkIf cfg.enable {
    # A systemd USER service (not system) — the same load-bearing constraint as
    # eblume-heph-spoke and myeve-heph-sync: `heph` reaches `hephd` over a socket
    # under $XDG_RUNTIME_DIR (/run/user/1000/heph/hephd.sock), which only the user
    # manager provides. eblume.linger is already true (heph-eblume.nix).
    systemd.user.services.skagit-cce-watch = {
      description = "Watch Skagit CCE catalog for a new ceramics class";
      unitConfig = {
        ConditionUser = "eblume";
        # Skip cleanly (not failed) while the spoke is still starting after
        # boot. %t is XDG_RUNTIME_DIR.
        ConditionPathExists = "%t/heph/hephd.sock";
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${run}";
        Nice = 10;
      };
      after = [ "eblume-heph-spoke.service" ];
    };

    systemd.user.timers.skagit-cce-watch = {
      description = "Periodic Skagit CCE ceramics watch";
      unitConfig.ConditionUser = "eblume";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        # Every 5 minutes: one small GET per tick, and it sets the reminder
        # granularity. Persistent guarantees a catch-up tick after downtime.
        OnCalendar = "*:0/5";
        RandomizedDelaySec = "30s";
        Persistent = true;
        AccuracySec = "1m";
      };
    };
  };
}
