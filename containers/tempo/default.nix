# Nix-built Grafana Tempo for ringtail (amd64), phase 3 of [[retire-minikube]].
#
# Lift-and-shift of the Dockerfile build: same forge mirror, tag, and
# ldflags. Tempo vendors its Go dependencies in-repo, so vendorHash is
# null. Runtime layout matches the Dockerfile (UID 10001, /var/tempo).
#
# Resolves <nixpkgs> from containers/flake.lock; its go_1_27 covers the
# v3.1.x go.mod floor (Go 1.27.3). The assert below pins the toolchain.
let
  pkgs = import <nixpkgs> { system = "x86_64-linux"; };

  version = "3.1.1";

  src = pkgs.fetchgit {
    url = "https://forge.ops.eblu.me/mirrors/tempo.git";
    rev = "v${version}";
    hash = "sha256-p6EtNjQHM0U+fkyIL4OC5ZYrn5Md9SvQV9gPQWq4+ik=";
  };

  tempo = (pkgs.buildGoModule.override { go = pkgs.go_1_27; }) {
    inherit src version;
    pname = "tempo";
    vendorHash = null; # repo vendors its dependencies

    doCheck = false;
    subPackages = [ "cmd/tempo" ];
    env.CGO_ENABLED = 0;

    ldflags = [
      "-s"
      "-w"
      "-X main.Version=v${version}"
      "-X main.Branch=HEAD"
      "-X main.Revision=blumeops-build"
    ];

    meta.mainProgram = "tempo";
  };
in

assert tempo.go.version == "1.27.4";

pkgs.dockerTools.buildLayeredImage {
  name = "blumeops/tempo";

  contents = [
    tempo
    pkgs.cacert
    pkgs.tzdata
  ];

  fakeRootCommands = ''
    mkdir -p ./var/tempo
    chown 10001:10001 ./var/tempo
  '';

  config = {
    Entrypoint = [ "${tempo}/bin/tempo" ];
    Env = [
      "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
      "TZDIR=${pkgs.tzdata}/share/zoneinfo"
    ];
    ExposedPorts = {
      "3200/tcp" = { };
      "4317/tcp" = { };
      "4318/tcp" = { };
      "9095/tcp" = { };
    };
    User = "10001";
  };
}
