# Auto-apply drill (#1525): comment-only, eval-equivalent; the merge is the drill.
{ config, pkgs, lib, hephPkg, ... }:

let
  # Libraries exposed to prebuilt mise runtimes through nix-ld.
  buildDeps = with pkgs; [ zlib readline bzip2 xz libffi ncurses sqlite openssl ];

  # Erich's heph toolchain (the nix-store package, shared with the agent
  # spoke). Imported here too so the sway session can bind the quick-capture
  # popover.
  heph = import ./heph-common.nix { inherit pkgs lib; };
  hephQuickadd = heph.mkQuickaddLauncher { binDir = "${hephPkg}/bin"; };
  hephShims = heph.mkShims { bins = heph.desktopBins; binDir = "${hephPkg}/bin"; };
  # LAN + netconsole endpoints (context: heph 01M2KSPXQKACVJB5QB1AMX86M7)
  indriHostIp = "192.168.1.99";
  indriEn0Mac = "14:98:77:30:29:68";
  ringtailLanIp = "192.168.1.21";

  # Forgejo Actions runners, built from forge/runners.json (the declared
  # topology, eblume/blumeops#1526): instance key, name, labels, capacity come
  # from the file; token file paths stay literal until per-host secrets.json
  # (#1524). The read is relative to this flake root, which is only part of a
  # larger git checkout (/etc/blumeops, CI checkouts) — it holds only while
  # the file is git-tracked at the repo root and the apply runs from a
  # checkout; untrack it or build a bare copy of just nixos/ringtail and the
  # eval fails loudly. forge/runners.nix validates every entry; the instance
  # key is the unit with its gitea-runner-/.service affixes stripped, so a
  # unit without them is refused rather than yielding a stray instance.
  runners = import ../../forge/runners.nix { inherit lib; };
  # ntfy topics (eblume/blumeops#1611): the apply watcher's topic comes from
  # the declaration, validated by ntfy/topics.nix; the read is relative to
  # this flake root, the same /etc/blumeops checkout constraint as
  # forge/runners.nix above.
  ntfyTopics = import ../../ntfy/topics.nix { inherit lib; };
  ntfyTopicsByName = lib.listToAttrs (map (t: { name = t.name; value = t; } ) ntfyTopics);
  # Instance key from a runner's unit: gitea-runner-<instance>.service.
  unitInstance = r:
    if lib.hasPrefix "gitea-runner-" r.unit && lib.hasSuffix ".service" r.unit
    then lib.strings.removeSuffix ".service" (lib.strings.removePrefix "gitea-runner-" r.unit)
    else throw "forge/runners.json: ringtail runner ${r.name} unit ${r.unit} must be gitea-runner-<instance>.service";
  # The nix-container-builder instances, each run as its own static user
  # (nix-builder-users.nix).
  ringtailBuilders = map (r: { key = unitInstance r; user = "nix-builder-${lib.strings.removePrefix "ringtail-nix-builder-" r.name}"; })
    (lib.filter (r: r.host == "ringtail" && !r.privileged) runners);
  ringtailRunners =
    let
      basePkgs = with pkgs; [ bash coreutils curl gawk gitMinimal gnused jq nodejs wget ];
      # _1password-cli: job-time `op read` of blumeops-ci items with
      # OP_SERVICE_ACCOUNT_TOKEN ([[blumeops-ci-item-migration]]);
      # argocd/kubectl: warrant dispatch ([[warrant-approval-gated-runs]]).
      # uv + python3: the PEP-723 lint-auto-apply generator (ringtail flake-update posting job); python3 keeps uv from fetching CPython.
      builderPkgs = basePkgs ++ (with pkgs; [ nix skopeo _1password-cli uv python3 ]);
      # flyctl with a plain fetchgit source (eblume/blumeops#1926). nixpkgs'
      # src runs a postCheckout (`git rev-parse HEAD > COMMIT`) that the FOD
      # check rejects with no catalogue entry, so the source is pinned here
      # by commit and NAR hash and the commit is written as a literal.
      flyctlPlain = pkgs.flyctl.overrideAttrs (_: {
        src = pkgs.fetchgit {
          url = "https://forge.ops.eblu.me/mirrors/flyctl";
          rev = "e4090acb4e44253c06c85816d88ca4ad8422db07"; # v0.4.52
          hash = "sha256-d9dOsv5+owBcDmeDnWrELbPAp3oZ4vuN0dY9Fa6BJ2Q=";
        };
        preBuild = ''
          export GOFLAGS="$GOFLAGS -buildvcs=false"
          substituteInPlace internal/buildinfo/buildinfo.go \
            --replace '@commit@' "e4090acb4e44253c06c85816d88ca4ad8422db07"
          GOOS= GOARCH= CGO_ENABLED=0 go generate ./...
        '';
      });
      privPkgs = basePkgs ++ (with pkgs; [ argocd _1password-cli kubectl gnutar uv ]) ++ [ flyctlPlain ];
    in
    lib.listToAttrs (
      map (r: {
        name = unitInstance r;
        value = {
          enable = true;
          name = r.name;
          url = "https://forge.ops.eblu.me";
          tokenFile =
            if r.privileged then "/etc/forgejo-runner/priv.env"
            else "/etc/forgejo-runner/nix-builder-${lib.strings.removePrefix "ringtail-nix-builder-" r.name}.env";
          labels = r.labels;
          hostPackages = if r.privileged then privPkgs else builderPkgs;
          settings = {
            log.level = "info";
            runner = {
              capacity = r.capacity;
              timeout = if r.privileged then "1h" else "3h";
            };
          };
        };
      }) (lib.filter (r: r.host == "ringtail") runners)
    );
in
{
  imports = [
    ./agent-heph-spoke.nix
    ./audio.nix
    ./cli-tools.nix
    ./containerd-image-prune.nix
    ./factorio.nix
    ./heph-cargo-bin-cleanup.nix
    ./heph-eblume.nix
    ./myeve-heph-sync.nix
    ./seed-secrets-check.nix
    ./skagit-cce-watch.nix
    ./invariants.nix
    (import ./nix-builder-users.nix { builders = ringtailBuilders; })
  ];

  # Skagit CCE ceramics watch: off (eblume/blumeops#2757). To re-enable, set
  # this to true and merge; see docs/explanation/skagit-cce-ceramics-watch.md.
  services.skagitCceWatch.enable = false;

  # Allow unfree packages (NVIDIA drivers, Steam)
  nixpkgs.config.allowUnfree = true;

  # Bootloader
  boot.loader.systemd-boot.enable = true;
  boot.loader.efi.canTouchEfiVariables = true;
  # Memtest86+ entry in the boot menu, for burn-in after a RAM change
  # (see the restart-ringtail runbook). Free software, ~1 MB on the ESP.
  boot.loader.systemd-boot.memtest86.enable = true;
  # Cap the boot menu at the same generation count the manual
  # `mise run prune-ringtail-generations` task keeps.
  boot.loader.systemd-boot.configurationLimit = 5;

  # No TPM module on this board
  systemd.tpm2.enable = false;

  # Networking
  # Wired interface (enp5s0) uses a static IP configured by NixOS scripted
  # networking; NetworkManager is left enabled for the wireless fallback only.
  networking.hostName = "ringtail";
  networking.networkmanager = {
    enable = true;
    unmanaged = [ "interface-name:enp5s0" ];
  };
  networking.useDHCP = false;
  networking.interfaces.enp5s0.ipv4.addresses = [{
    address = "${ringtailLanIp}";
    prefixLength = 24;
  }];
  networking.defaultGateway = "192.168.1.1";
  # The UX7 only: it forwards to Quad9 over DoH (network/unifi/dns.yaml). A
  # public fallback would bypass that in plaintext whenever the router's DNS
  # fails, and with the UX7 down there is no route out anyway.
  networking.nameservers = [ "192.168.1.1" ];

  # Pin sifaka (Synology NAS) to its LAN IP so NFS mounts resolve over the LAN
  # rather than via tailscale MagicDNS — kept off the tailnet and immune to
  # node-key churn. /etc/hosts (nsswitch `files`) wins over MagicDNS, so this
  # is authoritative; sifaka's NFS export permits 192.168.1.0/24. Assumes
  # sifaka keeps .203 — keep a DHCP reservation.
  networking.hosts."192.168.1.203" = [ "sifaka" "sifaka.tail8d86e.ts.net" ];

  # K3s pod networking and Tailscale tunnel routing require IP forwarding.
  # NixOS leaves it off by default and static networking doesn't enable it,
  # so set it explicitly.
  boot.kernel.sysctl."net.ipv4.ip_forward" = 1;

  # Time zone
  time.timeZone = "America/Los_Angeles";

  # Locale
  i18n.defaultLocale = "en_US.UTF-8";

  # NVIDIA proprietary drivers
  hardware.graphics.enable = true;
  services.xserver.videoDrivers = [ "nvidia" ];
  hardware.nvidia = {
    modesetting.enable = true;
    open = false; # Use proprietary driver for RTX 4080
    nvidiaSettings = true;
    package = config.boot.kernelPackages.nvidiaPackages.stable;
  };

  # NVIDIA container toolkit (CDI specs + runtime for containerd/k3s GPU pods)
  hardware.nvidia-container-toolkit.enable = true;

  # Stable path to NVIDIA driver libraries for k3s device plugin pod mounts.
  # Avoids mounting all of /nix/store — only the driver derivation is needed.
  environment.etc."nvidia-driver/lib".source = "${config.hardware.nvidia.package}/lib";

  # Stable-path wrapper for nvidia-container-runtime.cdi (the CDI-based OCI
  # runtime that injects GPU devices/libs from NixOS-generated CDI specs).
  # The wrapper adds runc to PATH since k3s doesn't ship a standalone runc binary.
  environment.etc."nvidia-container-runtime/nvidia-runtime-cdi-wrapper" = {
    mode = "0755";
    text = ''
      #!/bin/sh
      export PATH="${pkgs.runc}/bin:$PATH"
      exec ${pkgs.nvidia-container-toolkit.tools}/bin/nvidia-container-runtime.cdi "$@"
    '';
  };

  # NFS client support (required for k3s to mount NFS PersistentVolumes)
  boot.supportedFilesystems = [ "nfs" ];

  # Wayland / Sway
  #
  # No extraSessionCommands here. The sway that actually runs is
  # home-manager's wayland.windowManager.sway build, which never executes this
  # module's session wrapper, so anything exported there silently does
  # nothing. Sway session environment goes in environment.variables — see
  # WLR_NO_HARDWARE_CURSORS below.
  programs.sway = {
    enable = true;
    wrapperFeatures.gtk = true;
    # ReGreet shlex-runs the Exec of the wayland-sessions desktop file it
    # finds via $XDG_DATA_DIRS: this module's session entry, whose stock
    # `Exec=sway` resolves through PATH. Bake the proprietary-NVIDIA flag
    # into the wrapper instead of the entry; the home-manager sway (which
    # wins PATH at login) carries the same flag below.
    extraOptions = [ "--unsupported-gpu" ];
    extraPackages = with pkgs; [
      swaylock
      swayidle
      wezterm # terminal
      wmenu # app launcher
      mako # notifications
      grim # screenshots
      slurp # region selection
    ];
  };
  security.polkit.enable = true;
  security.pam.services.swaylock = {}; # Allow swaylock to authenticate
  security.sudo.wheelNeedsPassword = false;

  # greetd greets via ReGreet on cage: the compositor holds the DRM master
  # and suspends fbcon, so loglevel-7 kernel text (netconsole) stays off the screen.
  services.greetd.enable = true;
  programs.regreet.enable = true;

  # Fish shell
  programs.fish.enable = true;

  # Firefox with 1Password extension
  programs.firefox = {
    enable = true;
    policies = {
      ExtensionSettings = {
        "{d634138d-c276-4fc8-924b-40a0ea21d284}" = {
          install_url = "https://addons.mozilla.org/firefox/downloads/latest/1password-x-password-manager/latest.xpi";
          installation_mode = "force_installed";
        };
      };
    };
  };

  # Run Firefox on XWayland instead of natively on Wayland. NVIDIA's Wayland
  # EGL explicit-sync path can leave a DRM timeline fence unsignaled in
  # eglSwapBuffers, which deadlocks the browser whenever a popup is painted
  # (the UI thread waits on the compositor synchronously). No Firefox pref or
  # wlroots toggle reaches this path, so XWayland is the only lever; the
  # nixpkgs firefox wrapper uses `--set-default MOZ_ENABLE_WAYLAND 1`, so
  # setting it here wins.
  environment.variables.MOZ_ENABLE_WAYLAND = "0";

  # Software cursors under the NVIDIA proprietary driver: wlroots' hardware
  # cursor path corrupts or drops the pointer there. wlroots reads this from
  # the compositor's own environment at output creation, so it must be set
  # before sway execs. environment.variables reaches it set system-wide:
  # greetd's source_profile runs `. /etc/profile; exec cage`, and both cage
  # and ReGreet inherit /etc/profile → /etc/set-environment down to sway.
  environment.variables.WLR_NO_HARDWARE_CURSORS = "1";

  # 1Password (modules handle CLI group/setgid and polkit for GUI integration)
  programs._1password.enable = true;
  programs._1password-gui = {
    enable = true;
    polkitPolicyOwners = [ "eblume" ];
  };

  # K3s single-node cluster
  services.k3s = {
    enable = true;
    role = "server";
    tokenFile = "/etc/k3s/token";
    extraFlags = toString [
      "--disable=traefik"
      "--disable=servicelb"
      "--disable=metrics-server"
      # 0600, NOT 0644: ringtail is multi-user (the unprivileged `agent`
      # user runs the agent workspaces). A world-readable admin kubeconfig would
      # hand `agent` cluster-admin — and via the argocd-* secrets, a deploy path
      # — bypassing the vault gate that is supposed to keep agents author-only.
      # Root still reads it; ansible provisions via `k3s kubectl` as root, and a
      # human on the host uses `sudo k3s kubectl`. See agent-workspaces.md.
      "--write-kubeconfig-mode=600"
      "--tls-san=ringtail.tail8d86e.ts.net"
      # Kubelet refuses to start when swap is present unless told otherwise.
      # We run zram swap (below) as an OOM pressure valve since this is a
      # gaming+homelab host. Default swapBehavior is NoSwap, so pod cgroups
      # still get memory.swap.max=0 (RAM-bound, OOM at limit) — only host
      # processes (the game, system.slice) may use the zram swap.
      "--kubelet-arg=fail-swap-on=false"
      # Terminated-pod GC. The upstream default (12500) never fires on this
      # single node, so Failed/Completed pods pile up after reboots. CronJob
      # history pods count toward N too; that trim is acceptable.
      "--kube-controller-manager-arg=terminated-pod-gc-threshold=5"
    ];
    # Graceful Node Shutdown: on host reboot/poweroff the kubelet holds the
    # shutdown via a logind delay lock and terminates the pods (grace
    # periods and preStop included) while the network is still up — instead
    # of systemd-shutdown killing the containers after NetworkManager
    # stops. 60s covers transmission's 10s termination cap plus preStop;
    # the InhibitDelayMaxSec below keeps logind from capping that lock.
    # eblume/blumeops#906 — journal analysis of every retained reboot.
    gracefulNodeShutdown = {
      enable = true;
      shutdownGracePeriod = "60s";
      shutdownGracePeriodCriticalPods = "15s";
    };
    containerdConfigTemplate = ''
      {{ template "base" . }}

      [plugins.'io.containerd.cri.v1.runtime']
        enable_cdi = true
        cdi_spec_dirs = ["/var/run/cdi", "/etc/cdi"]

      [plugins.'io.containerd.cri.v1.runtime'.containerd.runtimes.nvidia]
        privileged_without_host_devices = false
        runtime_type = "io.containerd.runc.v2"
      [plugins.'io.containerd.cri.v1.runtime'.containerd.runtimes.nvidia.options]
        BinaryName = "/etc/nvidia-container-runtime/nvidia-runtime-cdi-wrapper"
    '';

  };

  # NixOS k3s manifests linger after removal: the module links them into
  # /var/lib/rancher/k3s/server/manifests/ and never unlinks them, so k3s
  # keeps re-applying a manifest dropped from this config. Cluster resources
  # go through ArgoCD instead. Lifting this guard is a deliberate decision —
  # see docs/reference/kubernetes/cluster.md.
  assertions = [
    {
      assertion = config.services.k3s.manifests == { };
      message = "services.k3s.manifests is not allowed on ringtail: cluster resources go through ArgoCD (argocd/manifests/). Removing a manifest from nixos/ringtail does not remove it from the cluster — see docs/reference/kubernetes/cluster.md before lifting this guard.";
    }
    {
      assertion = config.services.k3s.autoDeployCharts == { };
      message = "services.k3s.autoDeployCharts is not allowed on ringtail: cluster resources go through ArgoCD (argocd/manifests/). Charts are not pruned on removal — see docs/reference/kubernetes/cluster.md before lifting this guard.";
    }
    {
      assertion = config.services.k3s.charts == { };
      message = "services.k3s.charts is not allowed on ringtail: cluster resources go through ArgoCD (argocd/manifests/). Charts are not pruned on removal — see docs/reference/kubernetes/cluster.md before lifting this guard.";
    }
  ];

  # Raise memlock rlimit for k3s so eBPF workloads (Beyla/Alloy tracing) can
  # call setrlimit(RLIMIT_MEMLOCK, unlimited) inside privileged containers.
  systemd.services.k3s.serviceConfig.LimitMEMLOCK = "infinity";

  # The kubelet's Graceful Node Shutdown delay lock (above) is capped by
  # logind's InhibitDelayMaxSec; set to the grace period so the kubelet does
  # not write its own /etc/systemd/logind.conf.d drop-in and poke logind.
  services.logind.settings.Login.InhibitDelayMaxSec = "60s";

  # Allow BPF in privileged containers (Beyla eBPF tracing). NixOS defaults
  # to 2 (block BPF outside init namespace even with CAP_BPF). Value 1 allows
  # BPF for processes with CAP_BPF/CAP_SYS_ADMIN in any namespace.
  boot.kernel.sysctl."kernel.unprivileged_bpf_disabled" = 1;

  # Compressed RAM-backed swap as an OOM pressure valve: this box is a gaming
  # + ~25-service homelab on 32G with no headroom, and zram lets cold anonymous
  # pages compress into RAM when a spike hits instead of triggering OOM-kills —
  # no disk thrash, no SSD wear. zstd ~3:1 on such pages.
  zramSwap = {
    enable = true;
    algorithm = "zstd";
    memoryPercent = 50; # max uncompressed logical size; real RAM cost is /ratio
  };

  # Only swap under genuine pressure — keep the game's hot working set resident.
  boot.kernel.sysctl."vm.swappiness" = 10;

  # systemd-oomd pressure-kill, scoped to user.slice. The zram valve above
  # stops the *kernel* OOM-killer from firing on a host memory spike, but adds
  # no real capacity — a game spike can still fill zram and thrash the whole
  # host into a multi-minute memory-pressure stall (everything frozen, sshd
  # included).
  #
  # Goal: when the host genuinely thrashes, the gaming/desktop session dies
  # first and k3s pods are never candidates. enableUserSlices puts
  # ManagedOOMMemoryPressure=kill on user.slice, so oomd only kills that
  # slice's *descendants* (session scopes, user@ services) — kubepods and
  # k3s.service are structurally out of scope. Pod OOM remains the job of each
  # pod's memory limit + the kernel cgroup OOM-killer. Avoid enableRootSlice:
  # root-slice pressure-kill picks victims across ALL descendants, including
  # pods. PSI is measured, not bookkept, so unlike a swap-based trigger it
  # cannot go stale.
  systemd.oomd.enableUserSlices = true;

  # Module default is 80% avg10 full-pressure — near-total stall; 50% sustained
  # for the default 30s inside user.slice means the session is thrashing hard,
  # well before the whole host wedges.
  systemd.slices."user".sliceConfig.ManagedOOMMemoryPressureLimit = "50%";

  # K3s containerd registry mirrors (pull through Zot on indri)
  environment.etc."rancher/k3s/registries.yaml".source = ./k3s-registries.yaml;

  # Tailscale
  services.tailscale = {
    enable = true;
    # extraUpFlags is dead here: its only consumer (tailscaled-autoconnect)
    # is created only when authKeyFile is set, and ringtail sets none.
    # extraSetFlags is applied by the tailscaled-set unit instead.
    extraSetFlags = [ "--accept-routes" "--ssh=false" ];
  };

  # Trust Tailscale and k3s CNI interfaces
  # - tailscale0: ArgoCD on indri connects via tailnet
  # - cni0/flannel.1: k3s pod overlay network (pods must reach host API server)
  networking.firewall.trustedInterfaces = [ "tailscale0" "cni0" "flannel.1" ];

  # SSH
  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      PermitRootLogin = "no";
    };
  };

  # Tailscale SSH passes the local username through; indri's user is
  # erichblume, not eblume, so map it system-wide (interactive shell, mise
  # tasks, and agent sessions alike).
  programs.ssh.extraConfig = ''
    Host indri
      User erichblume
  '';

  # User account
  users.users.eblume = {
    isNormalUser = true;
    shell = pkgs.fish;
    extraGroups = [ "wheel" "networkmanager" "video" ];
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILmh1SSCdDAyu3vkSQH7kAXEPDi8APyjo9JXDTjtha2j"
    ];
  };

  # System packages
  environment.systemPackages = with pkgs; [
    git
    kubectl
    python3 # required for Ansible
    vim
    htop
    curl
    wget
    chezmoi
    neovim
    eza
    fd
    fzf
    zoxide
    starship
    atuin
    bat
    ripgrep
    mise
    uv
    gcc
    gnumake
    pkg-config
    openssl
    gnupg
    unzip
    fuzzel
    pulseaudio
    # Forgejo CLI; authenticate once with `tea login add` (token from
    # 1Password); the config lands in ~/.config/tea/config.yml.
    tea
    argocd
  ];

  # Allow running dynamically linked binaries (mise-installed runtimes, etc.)
  programs.nix-ld.enable = true;
  programs.nix-ld.libraries = buildDeps ++ [ pkgs.icu ];

  # mise runtimes: prebuilt (python-build-standalone etc.) via nix-ld, not
  # compiled. mise defaults to compiling on NixOS; compiled binaries bake
  # /nix/store RUNPATHs that GC removes.
  # Flavor pin: mise 2025.x otherwise picks the freethreaded asset for 3.14.
  environment.sessionVariables = {
    MISE_ALL_COMPILE = "false";
    MISE_PYTHON_COMPILE = "false";
    MISE_PYTHON_PRECOMPILED_FLAVOR = "install_only_stripped";
    # Prebuilt python bundles OpenSSL and cannot find NixOS's CA bundle alone.
    SSL_CERT_FILE = "/etc/ssl/certs/ca-bundle.crt";
  };

  # Fonts
  fonts.packages = with pkgs; [
    nerd-fonts.victor-mono
  ];

  # Home Manager (minimal — chezmoi owns dotfiles, this is ringtail-specific)
  home-manager.useGlobalPkgs = true;
  home-manager.useUserPackages = true;
  home-manager.users.eblume = {
    home.stateVersion = "26.05";

    # `heph`/`heph-tui`/`heph-quickadd` shims to the store package's bin dir,
    # which is on no session PATH here — sway comes up under greetd with only
    # the nix profile directories, so without these a terminal opened from the
    # desktop can't find heph at all.
    home.packages = [ hephShims ];

    # External-IP helper as `myip` rather than `ip`, which would shadow
    # iproute2's real `ip`. Managed declaratively so it can't drift.
    xdg.configFile."fish/functions/myip.fish".text = ''
      function myip --description 'Show public IP (no arg) or look up an IP via ipinfo.io'
          if count $argv >/dev/null
              curl ipinfo.io/$argv
          else
              curl checkip.amazonaws.com
          end
      end
    '';

    xdg.mimeApps = {
      enable = true;
      defaultApplications = {
        "x-scheme-handler/http" = [ "firefox.desktop" ];
        "x-scheme-handler/https" = [ "firefox.desktop" ];
        "text/html" = [ "firefox.desktop" ];
      };
    };

    wayland.windowManager.sway = {
      enable = true;
      checkConfig = false;
      # Mirrors programs.sway.extraOptions: this wrapper is the `sway` that
      # ReGreet's session entry (and a TTY `exec sway`) actually resolves to.
      extraOptions = [ "--unsupported-gpu" ];
      config = {
        terminal = "wezterm";
        modifier = "Mod4";
        fonts = {
          names = [ "VictorMono Nerd Font" ];
          size = 10.0;
        };
        bars = [{ command = "waybar"; }];
        gaps = {
          inner = 8;
          outer = 4;
        };
        window = {
          border = 2;
          titlebar = false;
          commands = [
            { command = "inhibit_idle fullscreen"; criteria = { class = ".*"; }; }
            { command = "inhibit_idle fullscreen"; criteria = { app_id = ".*"; }; }
            { command = "fullscreen enable"; criteria = { class = "steam_app_1174180"; }; }
            # heph quick-capture popover: a borderless HUD, centred over
            # whatever you were doing. It can't place itself — winit ignores
            # window positioning on Wayland — so sway centres it.
            {
              command = "floating enable, border none, move position center";
              criteria = { app_id = "heph-quickadd"; };
            }
          ];
        };
        colors = {
          focused = {
            border = "#8aadf4";
            background = "#24273a";
            text = "#cad3f5";
            indicator = "#c6a0f6";
            childBorder = "#8aadf4";
          };
          focusedInactive = {
            border = "#494d64";
            background = "#1e2030";
            text = "#a5adcb";
            indicator = "#494d64";
            childBorder = "#494d64";
          };
          unfocused = {
            border = "#363a4f";
            background = "#1e2030";
            text = "#6e738d";
            indicator = "#363a4f";
            childBorder = "#363a4f";
          };
          urgent = {
            border = "#ed8796";
            background = "#24273a";
            text = "#cad3f5";
            indicator = "#ed8796";
            childBorder = "#ed8796";
          };
        };
        input = {
          "*" = {
            xkb_options = "ctrl:nocaps";
          };
        };
        output = {
          "DP-1" = {
            mode = "2560x1440@165Hz";
            # VRR off: the OMEN 27i IPS pumps gamma/brightness when the panel
            # refresh swings into its low VRR range (e.g. low-fps game
            # cutscenes), producing a ~20Hz flicker that compounds over a long
            # session until a reboot. Fixed refresh at 165Hz eliminates it.
            # If you want VRR back, cap in-game fps so refresh never dips low.
            adaptive_sync = "off";
            bg = "~/.config/sway/wallpaper.jpg fill";
          };
        };
        # Extend (not replace) the home-manager default sway keybindings.
        # lib.mkForce is needed on keys whose defaults we want to override
        # (same priority otherwise conflicts). Audio keys and Mod+d (wmenu-run
        # vs the default menu binding) don't collide with defaults.
        keybindings = let mod = "Mod4"; in lib.mkOptionDefault {
          "${mod}+Return" = lib.mkForce "exec wezterm";
          "${mod}+d" = lib.mkForce "exec wmenu-run";
          "${mod}+space" = lib.mkForce "exec fuzzel";
          "${mod}+l" = lib.mkForce "exec swaylock -f";
          "${mod}+F1" = "exec grep '^bindsym' ~/.config/sway/config | fuzzel --dmenu";
          # heph quick capture. Alt+' rather than the Super+' this uses on
          # gilbert: Super is sway's own modifier here, and ⌘' is muscle memory
          # for the *Command* key, which Alt sits under on this keyboard. Bound
          # in sway (not by the app) because Wayland has no global key grab —
          # which is also what makes it fire regardless of what has focus.
          "Mod1+apostrophe" = "exec ${hephQuickadd}/bin/heph-quickadd-popover";
          "--locked XF86AudioMute" = "exec pactl set-sink-mute @DEFAULT_SINK@ toggle";
          "--locked XF86AudioLowerVolume" = "exec pactl set-sink-volume @DEFAULT_SINK@ -5%";
          "--locked XF86AudioRaiseVolume" = "exec pactl set-sink-volume @DEFAULT_SINK@ +5%";
          "--locked XF86AudioMicMute" = "exec pactl set-source-mute @DEFAULT_SOURCE@ toggle";
        };
        startup = [
          { command = "1password"; }
          { command = "steam"; }
        ];
      };
      # Workspace 10 (Mod+0) is the game dev-loop workspace: a game tiled beside
      # a Claude terminal (RexWorks-WoW's `mise run layout` puts them there at
      # 70/30). No gaps there so the game gets every pixel; other workspaces
      # keep the gaps above.
      extraConfig = ''
        workspace 10 gaps inner 0
        workspace 10 gaps outer 0
      '';
    };

    programs.swaylock = {
      enable = true;
      settings = {
        color = "24273a";
        font = "VictorMono Nerd Font";
        font-size = 24;
        indicator-radius = 100;
        indicator-thickness = 7;
        inside-color = "24273a";
        inside-clear-color = "24273a";
        inside-ver-color = "24273a";
        inside-wrong-color = "24273a";
        key-hl-color = "8aadf4";
        bs-hl-color = "ed8796";
        ring-color = "363a4f";
        ring-clear-color = "f5a97f";
        ring-ver-color = "8aadf4";
        ring-wrong-color = "ed8796";
        line-color = "00000000";
        line-clear-color = "00000000";
        line-ver-color = "00000000";
        line-wrong-color = "00000000";
        separator-color = "00000000";
        text-color = "cad3f5";
        text-clear-color = "cad3f5";
        text-ver-color = "cad3f5";
        text-wrong-color = "ed8796";
        show-failed-attempts = true;
      };
    };

    # swaylock is spawned by swayidle, so it lives in swayidle's cgroup; the
    # default KillMode=control-group would kill the locker on every restart.
    systemd.user.services.swayidle.Service.KillMode = "process";

    services.swayidle = {
      enable = true;
      events = {
        before-sleep = "${pkgs.swaylock}/bin/swaylock -f";
        lock = "${pkgs.swaylock}/bin/swaylock -f";
      };
      timeouts = [
        {
          timeout = 900; # 15 minutes — lock screen
          command = "${pkgs.swaylock}/bin/swaylock -f";
        }
        {
          timeout = 3600; # 60 minutes — turn off display
          command = "${pkgs.sway}/bin/swaymsg 'output * dpms off'";
          resumeCommand = "${pkgs.sway}/bin/swaymsg 'output * dpms on'";
        }
      ];
    };

    programs.fuzzel = {
      enable = true;
      settings = {
        main = {
          font = "VictorMono Nerd Font:size=14";
          terminal = "wezterm";
          width = 40;
          horizontal-pad = 16;
          vertical-pad = 8;
        };
        border = {
          radius = 8;
          width = 2;
        };
        colors = {
          background = "24273add";
          text = "cad3f5ff";
          match = "8aadf4ff";
          selection = "363a4fff";
          selection-text = "cad3f5ff";
          selection-match = "8aadf4ff";
          border = "8aadf4ff";
        };
      };
    };

    programs.waybar = {
      enable = true;
      settings = [{
        layer = "top";
        position = "top";
        height = 30;
        modules-left = [ "sway/workspaces" "sway/mode" ];
        modules-center = [ "sway/window" ];
        modules-right = [ "pulseaudio" "bluetooth" "network" "clock" "tray" ];
        tray = { spacing = 8; };
        clock = { format = "{:%a %b %d  %H:%M}"; };
        network = {
          interval = 2;
          format-ethernet = "{bandwidthDownBits} down  {bandwidthUpBits} up";
          format-wifi = "{essid} {bandwidthDownBits} down  {bandwidthUpBits} up";
          format-disconnected = "disconnected";
        };
        pulseaudio = {
          format = "{icon} {volume}%";
          format-muted = " muted";
          format-icons = {
            headphone = "";
            default = [ "" "" "" ];
          };
        };
      }];
      style = ''
        * {
          font-family: "VictorMono Nerd Font";
          font-size: 13px;
          border: none;
          border-radius: 0;
          min-height: 0;
        }
        window#waybar {
          background-color: rgba(30, 32, 48, 0.9);
          color: #cad3f5;
          margin: 4px 4px 0 4px;
        }
        #workspaces button {
          padding: 0 8px;
          margin: 0 2px;
          color: #6e738d;
          background: transparent;
          border-radius: 4px;
        }
        #workspaces button.focused {
          color: #8aadf4;
          background: #363a4f;
          border-bottom: 2px solid #8aadf4;
        }
        #workspaces button.urgent {
          color: #ed8796;
        }
        #window {
          color: #a5adcb;
        }
        #bluetooth {
          color: #8aadf4;
        }
        #bluetooth.off, #bluetooth.disabled {
          color: #6e738d;
        }
        #clock, #network, #pulseaudio, #bluetooth, #tray {
          padding: 0 12px;
          margin: 4px 2px;
          color: #cad3f5;
          background: #363a4f;
          border-radius: 4px;
        }
        #clock {
          color: #8aadf4;
        }
        #pulseaudio {
          color: #f5a97f;
        }
        #network {
          color: #a6da95;
        }
        #network.disconnected {
          color: #ed8796;
        }
      '';
    };
  };

  # Ensure mounted drives are owned by eblume
  systemd.tmpfiles.rules = [
    "d /mnt/games 0755 eblume users -"
    "d /mnt/storage1 0755 eblume users -"
    # ringtail-apply@<sha>.service appends its log and writes its .status
    # verdict sidecar here (see below).
    "d /var/log/ringtail-apply 0755 root root -"
  ];

  # Container config for skopeo (used by the forgejo runner to push images)
  # and for unqualified image pulls via Zot pull-through cache
  environment.etc."containers/policy.json".text = builtins.toJSON {
    default = [{ type = "insecureAcceptAnything"; }];
  };
  environment.etc."containers/registries.conf".text = ''
    unqualified-search-registries = ["registry.ops.eblu.me", "docker.io", "ghcr.io", "quay.io"]
  '';

  # Tor Snowflake proxy (anti-censorship bridge, not an exit node)
  systemd.services.snowflake-proxy = {
    description = "Tor Snowflake Proxy";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = toString [
        "${pkgs.snowflake}/bin/proxy"
        "-metrics" "-metrics-address" "0.0.0.0"
        "-geoipdb" "${pkgs.tor.geoip}/share/tor/geoip"
        "-geoip6db" "${pkgs.tor.geoip}/share/tor/geoip6"
      ];
      DynamicUser = true;
      Restart = "always";
      RestartSec = 10;
      # Hardening
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictNamespaces = true;
      RestrictRealtime = true;
      MemoryDenyWriteExecute = true;
      MemoryMax = "512M";
    };
  };

  # Forgejo Actions runners, built from forge/runners.json (see the let
  # bindings above): repo-scoped registration tokens (blumeops#1358) and the
  # module's re-register-on-token-change behavior are unchanged.
  services.gitea-actions-runner = {
    package = pkgs.forgejo-runner;
    instances = ringtailRunners;
  };

  # The priv runner gets its own static system user instead of the module's
  # DynamicUser `gitea-runner`, for two reasons: (1) polkitd can't resolve a
  # DynamicUser's name — since the gen-134 nixpkgs roll, subject.user for the
  # runner came through as the bare uid string, so the ringtail-apply rule
  # below stopped matching (blumeops#1254); (2) a rule keyed on the shared
  # DynamicUser name would also match the nix builders, which run PR jobs.
  # The sandbox DynamicUser implied is spelled out here.
  users.users.horkos-runner = {
    isSystemUser = true;
    group = "horkos-runner";
    home = "/var/lib/horkos-runner";
  };
  users.groups.horkos-runner = { };

  # Per-principal SSH (eblume/blumeops#1484): indri's borgmatic backs up
  # ringtail's k8s/PV data through this dedicated user. `restrict` + the
  # forced command (with the client command quoted as one argument) pin
  # every session to `sudo /etc/borgmatic/borgmatic-dump <name>` — the
  # endpoint below — and strip pty/forwarding. The shell must
  # stay a real one: OpenSSH executes a forced command as `shell -c <command>`,
  # so a nologin shell would break it.
  users.users.borgmatic = {
    isSystemUser = true;
    group = "borgmatic";
    home = "/var/lib/borgmatic";
    createHome = true;
    shell = pkgs.bashInteractive;
    # from= pins indri's Tailscale IP (100.98.163.89): the key is only
    # usable from indri, not from anything else that can reach the sshd.
    # Update this line if indri's Tailscale IP changes (ringtail.md notes it).
    openssh.authorizedKeys.keys = [
      "from=\"100.98.163.89\",restrict,command=\"sudo /etc/borgmatic/borgmatic-dump \\\"$SSH_ORIGINAL_COMMAND\\\"\" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAII6OIk+oJaQ/ZZ8bPdYv4/0XguaRqCNRbSwA4Hr7UThX borgmatic@indri"
    ];
  };
  users.groups.borgmatic = { };

  # The ringtail half of indri's borgmatic k8s/PV dumps (eblume/blumeops#1484):
  # a fixed table of the eight ringtail dumps, reached via the forced command
  # above.
  environment.etc."borgmatic/borgmatic-dump" = {
    mode = "0755";
    source = ./borgmatic-dump.sh;
  };

  # The only privilege the borgmatic user gets: run the dump endpoint as
  # root, no password. The script accepts exactly one argument — a name from
  # its fixed table — and rejects anything else, so the sudo rule need not
  # (and cannot) pin the argument itself.
  security.sudo.extraRules = [
    {
      users = [ "borgmatic" ];
      runAs = "root";
      commands = [
        { command = "/etc/borgmatic/borgmatic-dump"; options = [ "NOPASSWD" ]; }
      ];
    }
  ];
  systemd.services.gitea-runner-priv = {
    environment.HOME = lib.mkForce "/var/lib/horkos-runner/priv";
    serviceConfig = {
      DynamicUser = lib.mkForce false;
      User = lib.mkForce "horkos-runner";
      Group = "horkos-runner";
      StateDirectory = lib.mkForce "horkos-runner";
      WorkingDirectory = lib.mkForce "-/var/lib/horkos-runner/priv";
      # What DynamicUser=yes implied.
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = "read-only";
      PrivateTmp = true;
      RemoveIPC = true;
      RestrictSUIDSGID = true;
      # One-time carry-over of the forge registration from the DynamicUser
      # state dir, so the runner keeps its identity instead of registering a
      # second ringtail-priv-runner. Runs as root ("+"), before the module's
      # registration script; a no-op once .runner exists.
      ExecStartPre = lib.mkBefore [
        "+${pkgs.writeShellScript "horkos-runner-migrate-state" ''
          new=/var/lib/horkos-runner/priv
          old=/var/lib/private/gitea-runner/priv
          if [ ! -e "$new/.runner" ] && [ -e "$old/.runner" ]; then
            install -d -o horkos-runner -g horkos-runner -m 0755 "$new"
            for f in .runner .labels .token-hash; do
              install -o horkos-runner -g horkos-runner -m 0600 "$old/$f" "$new/$f"
            done
          fi
        ''}"
      ];
    };
  };

  # Warrant path for agent-requestable ringtail rebuilds (ringtail-rebuild.yaml).
  # The priv runner runs with NoNewPrivileges=yes — so no setuid path, sudo
  # included, can ever escalate from a job. Instead the job asks systemd to
  # *start* the root template unit ringtail-apply@<sha>.service, and polkit
  # permits exactly that: user horkos-runner, verb start, an instance name that
  # is a 40-hex sha.
  # The unit runs the wrapper, which checks out the bound SHA in /etc/blumeops
  # and drives the detached blumeops-nixos-rebuild unit; its output lands in
  # /var/log/ringtail-apply/<sha>.log, readable by the (unprivileged) job so
  # the run log can carry the verdict, and the wrapper's verdict sidecar
  # /var/log/ringtail-apply/<sha>.status feeds the watcher service below. See
  # docs/explanation/warrant-approval-gated-runs.md.
  environment.etc."ringtail-apply/apply".source = ./ringtail-apply.sh;
  environment.etc."ringtail-apply/watcher".source = ./ringtail-apply-watcher.sh;
  systemd.services."ringtail-apply@" = {
    description = "Apply blumeops %i to ringtail (ringtail-rebuild warrant)";
    # NixOS rewrites this unit's Environment= on every nixpkgs roll; a switch
    # restarting the in-flight instance would kill its own apply. The unit is
    # idle between applies, so new definitions take effect on the next start.
    restartIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "/etc/ringtail-apply/apply %i";
      # Same explicit environment the wrapper hands its inner systemd-run.
      Environment = [ "PATH=/run/current-system/sw/bin:/usr/bin:/bin" "HOME=/root" ];
      # Not LogsDirectory=: systemd opens stdio before it creates the exec
      # directories, so append: into a LogsDirectory fails on first use with
      # status 209/STDOUT. A tmpfiles rule (with the /mnt ones above) makes
      # the dir at boot and at every activation instead.
      StandardOutput = "append:/var/log/ringtail-apply/%i.log";
      StandardError = "inherit";
      # Inner unit gets 3300s; the wrapper's own poll deadline is 3480s.
      TimeoutStartSec = 3600;
    };
  };

  # ringtail-apply-watcher: scans /var/log/ringtail-apply/*.status and ntfys
  # ops-approvals on any verdict other than success/superseded, and on a
  # started sidecar that never reached a verdict. Timer-triggered.
  systemd.services."ringtail-apply-watcher" = {
    description = "Alert on failed ringtail applies (ringtail-apply-watcher)";
    restartIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "/etc/ringtail-apply/watcher";
      # The default service PATH has no curl or coreutils - the same explicit
      # environment the ringtail-apply@ unit above carries. The topic comes
      # from ntfy/topics.json (eblume/blumeops#1611); the watcher's own NTFY_TOPIC
      # default is the fallback for its tests.
      Environment = [
        "PATH=/run/current-system/sw/bin:/usr/bin:/bin"
        "NTFY_TOPIC=https://ntfy.ops.eblu.me/${ntfyTopicsByName."ops-approvals".name}"
      ];
    };
  };
  systemd.timers."ringtail-apply-watcher" = {
    description = "Trigger ringtail-apply-watcher off the activation path";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "1min";
      OnUnitActiveSec = "60s";
      Persistent = true;
    };
  };
  security.polkit.extraConfig = ''
    // ringtail-rebuild warrant: the priv runner may start ringtail-apply@<sha>
    // and nothing else (no stop/restart/reload, no other unit).
    polkit.addRule(function(action, subject) {
      if (action.id == "org.freedesktop.systemd1.manage-units" &&
          action.lookup("verb") == "start" &&
          /^ringtail-apply@[0-9a-f]{40}\.service$/.test(action.lookup("unit")) &&
          subject.user == "horkos-runner") {
        return polkit.Result.YES;
      }
    });
  '';

  # Enable nix flakes
  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  # The nix-container-builder runners' nix builds run as their static
  # nix-builder-<repo> users: nixos-26.05 defaults trusted-users to [ "root" ] and allowed-users
  # to "*", so no extra trust is needed and none is granted (blumeops#1358 amendment 1 -
  # a trusted runner could add unsigned paths to the store and build root's system).
  # The flake invariant in invariants.nix fails the build if a runner user is
  # ever trusted again.

  # Weekly store GC: `--delete-older-than` prunes profile generations
  # (system + per-user) older than 14d, keeping the current generation
  # and the newest within the window. Complements, not replaces, the
  # manual `mise run prune-ringtail-generations` task.
  nix.gc.automatic = true;
  nix.gc.dates = "weekly";
  nix.gc.options = "--delete-older-than 14d";
  nix.optimise.automatic = true;
  nix.optimise.dates = "weekly";

  # Prevent machine from sleeping (workstation should stay on)
  systemd.sleep.settings.Sleep = {
    AllowSuspend = "no";
    AllowHibernation = "no";
    AllowHybridSleep = "no";
    AllowSuspendThenHibernate = "no";
  };

  # Cap systemd-coredump. Wine/Proton games (Diablo IV, etc.) segfault regularly
  # and dump multi-GB cores; with the stock (effectively unbounded) limits,
  # systemd-coredump spends minutes streaming and compressing each one to disk,
  # pinning the CPU and locking up the desktop. Those cores are useless anyway:
  # Nix .so files carry no build-id, so no backtrace can be generated. Capping
  # uncompressed size at 1G makes oversized cores get logged-but-skipped (the
  # kernel stops dumping once we stop reading) while real service cores (well
  # under 1G) are still captured. MaxUse bounds the on-disk store so frequent
  # game crashes can't accumulate.
  systemd.coredump.settings.Coredump = {
    ProcessSizeMax = "1G";
    ExternalSizeMax = "1G";
    MaxUse = "2G";
  };

  # Kernel crash capture: netconsole to indri, hardlockup -> panic, 30s journal sync (heph 01M2KSPXQKACVJB5QB1AMX86M7)
  # loglevel 7, not NixOS's default 4: 4 filters warn/info out of netconsole
  boot.consoleLogLevel = 7;
  boot.extraModprobeConfig = ''
    options netconsole netconsole=6665@${ringtailLanIp}/enp5s0,6666@${indriHostIp}/${indriEn0Mac}
  '';
  # Device unit instead of boot.kernelModules: modules-load beat enp5s0's coldplug
  # by ~0.9s, so netpoll setup failed and the module came up with zero targets
  systemd.services.netconsole = {
    description = "Load netconsole after the wired NIC exists";
    after = [ "sys-subsystem-net-devices-enp5s0.device" ];
    wantedBy = [ "sys-subsystem-net-devices-enp5s0.device" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.kmod}/bin/modprobe netconsole";
    };
  };
  boot.kernel.sysctl."kernel.hardlockup_panic" = 1;
  environment.etc."systemd/journald.conf.d/crash-capture.conf".text = ''
    [Journal]
    SyncIntervalSec=30s
  '';

  # NixOS release
  system.stateVersion = "26.05";
}
