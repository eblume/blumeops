# Nix-built UnPoller for ringtail (amd64), phase 1 of [[retire-minikube]].
#
# nixpkgs' unpoller lags badly, so this builds from the forge mirror at the
# pinned tag — the ntfy pattern.
#
# Resolves <nixpkgs> from containers/flake.lock; its go_1_27 covers the
# v5.10.x go.mod floor (Go 1.27.4). The assert below pins the toolchain.
{ }:

let
  pkgs = import <nixpkgs> { system = "x86_64-linux"; };

  version = "5.10.1";

  src = pkgs.fetchgit {
    url = "https://forge.ops.eblu.me/mirrors/unpoller.git";
    rev = "v${version}";
    hash = "sha256-MjEEf/p8ZS7Z46tvORQhLYaFNPpxrjv+SPiPXpAeKe0=";
  };

  unpoller = (pkgs.buildGoModule.override { go = pkgs.go_1_27; }) {
    inherit src version;
    pname = "unpoller";
    vendorHash = "sha256-HeE8e+4MJoOR+HDxR415hS8/g4OxUGbLz1CBEUb5hK0=";

    doCheck = false;
    subPackages = [ "." ];

    ldflags = [ "-s" "-w" ];

    meta.mainProgram = "unpoller";
  };
in

assert pkgs.go_1_27.version == "1.27.4";

pkgs.dockerTools.buildLayeredImage {
  name = "blumeops/unpoller";

  contents = [
    unpoller
    pkgs.cacert
    pkgs.tzdata
  ];

  config = {
    Cmd = [ "${unpoller}/bin/unpoller" "--config" "/etc/unpoller/up.conf" ];
    Env = [
      "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
      "TZDIR=${pkgs.tzdata}/share/zoneinfo"
    ];
    ExposedPorts = {
      "9130/tcp" = { };
    };
    User = "65534";
  };
}
