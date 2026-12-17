#!/run/current-system/sw/bin/bash
# Ringtail-side endpoint for indri's borgmatic k8s/PV dumps
# (eblume/blumeops#1484). Run as root via sudo by the dedicated `borgmatic`
# user (its only privilege) with exactly one argument: a name from the fixed
# table at the bottom. The dump streams to stdout; diagnostics go to stderr.
#
# The table is the single source of truth for the dump parameters; indri's
# borgmatic config (darwin/indri/borgmatic.nix) calls this by name only.
set -euo pipefail

# sudo carries the caller's PATH unless sudoers sets secure_path; pin it for
# the root (production) path. Tests run unprivileged with their own stub
# PATH, mirroring the K3S guard below.
if [[ ${EUID:-0} -eq 0 ]]; then
  PATH=/run/current-system/sw/bin
  export PATH
fi

# Pinned store path under root (the sudo path); the env override exists for
# tests and dry-runs only and must stay inert when the script runs as root.
K3S=/run/current-system/sw/bin/k3s
if [[ ${EUID:-0} -ne 0 && -n "${BORGMATIC_K3S:-}" ]]; then
  K3S="$BORGMATIC_K3S"
fi

# Online SQLite backup: stage the file next to the source DB (minimal nix
# images have no /tmp), read it back, delete. Pod image must ship python3.
# Only a Running pod: an Evicted/Failed pod lingers as an object, sorts first
# by name, and exec into it aborts the run.
dump_sqlite() { # <namespace> <selector> <db_path> <name>
  local ns=$1 sel=$2 db=$3 name=$4 pod
  local pod_tmp
  pod_tmp="$(dirname "$db")/.borgmatic-backup-${name}.db"
  pod=$($K3S kubectl -n "$ns" get pod -l "$sel" --field-selector=status.phase=Running \
    -o jsonpath='{.items[0].metadata.name}')
  $K3S kubectl -n "$ns" exec "$pod" -- python3 -c \
    "import sqlite3; sqlite3.connect('$db').backup(sqlite3.connect('$pod_tmp'))" 1>&2
  $K3S kubectl -n "$ns" exec "$pod" -- python3 -c \
    "import sys, shutil; shutil.copyfileobj(open('$pod_tmp', 'rb'), sys.stdout.buffer)"
  $K3S kubectl -n "$ns" exec "$pod" -- python3 -c \
    "import os; os.unlink('$pod_tmp')" 1>&2
}

# Stream the pod's data dir as tar. Container named for multi-container pods
# (kubectl exec without -c refuses them); pod image must ship tar.
dump_tar() { # <namespace> <selector> <dir> <name> [<container>] [<exclude_glob>...]
  local ns=$1 sel=$2 dir=$3 name=$4 pod ex
  local container=${5:-} err rc
  local -a exec_cmd tar_args
  pod=$($K3S kubectl -n "$ns" get pod -l "$sel" --field-selector=status.phase=Running \
    -o jsonpath='{.items[0].metadata.name}')
  # cf - comes first: after a long option, GNU tar 1.35 no longer treats the
  # bare `cf` cluster as the operation.
  tar_args=(cf - --warning=no-file-changed)
  for ex in "${@:6}"; do
    tar_args+=(--exclude="$ex")
  done
  tar_args+=(-C "$(dirname "$dir")" "$(basename "$dir")")
  exec_cmd=("$K3S" kubectl -n "$ns" exec)
  if [[ -n "$container" ]]; then
    exec_cmd+=(-c "$container" "$pod")
  else
    exec_cmd+=("$pod")
  fi
  exec_cmd+=(-- tar "${tar_args[@]}")
  # stdout is the streamed archive and must pass straight through.
  err=$(mktemp)
  rc=0
  "${exec_cmd[@]}" 2>"$err" || rc=$?
  # stderr is always passed through before branching, so non-fatal warnings
  # reach the borgmatic log on every path.
  cat "$err" >&2
  if [[ $rc -eq 0 ]]; then
    rm -f "$err"
    return 0
  fi
  # tar's file-changed exit 1 is tolerated (kubectl prints its `command
  # terminated with exit code 1` line); a kubectl transport error also exits
  # 1 but without that line and stays fatal.
  if [[ $rc -eq 1 ]] && grep -Fq 'command terminated with exit code 1' "$err"; then
    echo "borgmatic-dump: $name: tar exited 1 (file changed as we read it); the changed file may have inconsistent contents in this archive" >&2
    rm -f "$err"
    return 0
  fi
  rm -f "$err"
  return "$rc"
}

# Reachability of the NFS server behind a dump's source, bounded. Only a TCP
# connect to the NFS port: a stat or read on a hard mount of a dead server
# hangs in D-state, the very failure these guards exist to stop.
# BORGMATIC_NFS_PROBE (non-root only, like BORGMATIC_K3S) swaps in a stub.
nfs_server_reachable() { # <server>
  if [[ ${EUID:-0} -ne 0 && -n "${BORGMATIC_NFS_PROBE:-}" ]]; then
    "$BORGMATIC_NFS_PROBE" "$1"
    return
  fi
  timeout 5 bash -c "exec 3<>\"/dev/tcp/\$1/2049\"" _ "$1" 2>/dev/null
}

# Refuse a dump whose source is a PV on an unreachable NFS server, in seconds,
# rather than inside a tar that never returns.
require_nfs_reachable() { # <namespace> <pvc> <name>
  local ns=$1 pvc=$2 name=$3 pv server
  pv=$($K3S kubectl -n "$ns" get pvc "$pvc" -o jsonpath='{.spec.volumeName}')
  if [[ -z "$pv" ]]; then
    echo "borgmatic-dump: PVC $pvc not bound in $ns ($name)" >&2
    exit 1
  fi
  server=$($K3S kubectl get pv "$pv" -o jsonpath='{.spec.nfs.server}')
  if [[ -z "$server" ]]; then
    echo "borgmatic-dump: PV $pv is not an NFS volume ($name)" >&2
    exit 1
  fi
  if ! nfs_server_reachable "$server"; then
    echo "borgmatic-dump: $name: NFS server $server unreachable on tcp/2049; refusing the dump (its tar would hang in D-state on the hard mount and never exit)" >&2
    exit 1
  fi
}

# A previous run's tar can outlive its caller: once stuck in D-state on a
# hard NFS mount it cannot be killed, so each stacked run leaks one more.
# Scan /proc in the container (reading comm never touches the mount) for a
# live tar. Any tar in that container counts, so the web container must never
# run a tar of its own. The probe is bounded: a wedged exec must not wedge the run.
require_no_stale_tar() { # <namespace> <selector> <container> <name>
  local ns=$1 sel=$2 container=$3 name=$4 pod stale
  pod=$($K3S kubectl -n "$ns" get pod -l "$sel" --field-selector=status.phase=Running \
    -o jsonpath='{.items[0].metadata.name}')
  stale=$(timeout 30 "$K3S" kubectl -n "$ns" exec -c "$container" "$pod" -- bash -c \
    "for d in /proc/[0-9]*; do [ \"\$(cat \"\$d/comm\" 2>/dev/null)\" = tar ] && echo \"\${d#/proc/}\"; done; exit 0") || {
    echo "borgmatic-dump: $name: could not scan $pod for a stale tar; refusing the dump" >&2
    exit 1
  }
  if [[ -n "$stale" ]]; then
    echo "borgmatic-dump: $name: a previous tar is still alive in $pod (pid ${stale//$'\n'/ }); refusing to stack another tar on the stuck NFS mount" >&2
    exit 1
  fi
}

# Ferry the pod's own newest backup file matching <glob>. Pod image must ship
# coreutils (ls/cat). A missing match is a hard error — a live service should
# have a backup.
dump_file() { # <namespace> <selector> <dir> <glob> <name>
  local ns=$1 sel=$2 dir=$3 glob=$4 name=$5 pod
  local newest="" f
  pod=$($K3S kubectl -n "$ns" get pod -l "$sel" --field-selector=status.phase=Running \
    -o jsonpath='{.items[0].metadata.name}')
  while IFS= read -r f; do
    [[ -n "$f" ]] || continue
    # shellcheck disable=SC2053  # glob match on purpose, like the indri helpers
    [[ "$f" == $glob ]] || continue
    [[ "$f" > "$newest" ]] && newest="$f"
  done < <($K3S kubectl -n "$ns" exec "$pod" -- ls -1 "$dir")
  if [[ -z "$newest" ]]; then
    echo "borgmatic-dump: no $glob in $dir ($name)" >&2
    exit 1
  fi
  echo "borgmatic-dump: $name -> $newest" >&2
  $K3S kubectl -n "$ns" exec "$pod" -- cat "$dir/$newest"
}

# Read the newest export off a local-path PV's host dir (no pod exec: the
# source CronJob's pod is Succeeded by ferry time). A missing or empty export
# keeps the previous staged export: no output, exit 0. An unresolvable PVC/PV
# or a missing PV dir is a real error and aborts.
dump_pv() { # <namespace> <pvc> <subpath> <glob> <name>
  local ns=$1 pvc=$2 dir=$3 glob=$4 name=$5
  local pv_name pv_path src
  local newest="" f
  pv_name=$($K3S kubectl -n "$ns" get pvc "$pvc" -o jsonpath='{.spec.volumeName}')
  if [[ -z "$pv_name" ]]; then
    echo "borgmatic-dump: PVC $pvc not bound in $ns ($name)" >&2
    exit 1
  fi
  pv_path=$($K3S kubectl get pv "$pv_name" -o jsonpath='{.spec.local.path}')
  if [[ -z "$pv_path" ]]; then
    echo "borgmatic-dump: PV $pv_name has no local.path ($name)" >&2
    exit 1
  fi
  if [[ ! -d "$pv_path" ]]; then
    echo "borgmatic-dump: PV dir $pv_path missing on host or not a directory ($name)" >&2
    exit 1
  fi
  local listing
  if [[ -d "$pv_path$dir" ]]; then
    if ! listing="$(ls -1 "$pv_path$dir" 2>&1)"; then
      # An existing dir we cannot list is a real host error — it must not
      # fall into the keep-previous path below.
      echo "borgmatic-dump: $pv_path$dir: $listing ($name)" >&2
      exit 1
    fi
    while IFS= read -r f; do
      [[ -n "$f" ]] || continue
      # shellcheck disable=SC2053  # glob match on purpose, like the indri helpers
      [[ "$f" == $glob ]] || continue
      [[ "$f" > "$newest" ]] && newest="$f"
    done <<<"$listing"
  fi
  if [[ -z "$newest" ]]; then
    echo "borgmatic-dump: no $glob in $pv_path$dir yet ($name); keeping previous staged export" >&2
    exit 0
  fi
  src="$pv_path$dir/$newest"
  if [[ ! -s "$src" ]]; then
    echo "borgmatic-dump: newest $glob ($newest) is empty ($name); keeping previous staged export" >&2
    exit 0
  fi
  echo "borgmatic-dump: $name -> $newest (pv:$pv_path)" >&2
  cat "$src"
}

# Receive talos-data's archive receipt on stdin and place it in the talos pod's
# snapshot dir for the talos sweep (eblume/blumeops#2703). Validation runs
# before any exec: a bad receipt must never reach the pod, or the sweep would
# trust a forged or half-written archive. The tmp+rename keeps the file
# whole for a reader that may open it at any moment.
write_receipt() {
  local receipt pod archive
  local validator writer
  receipt="$(cat)"
  validator='
import datetime, json, re, sys

def fail(why):
    sys.stderr.write("borgmatic-dump: talos-data-receipt: " + why + "\n")
    sys.exit(1)

def no_dup(pairs):
    if len({k for k, _ in pairs}) != len(pairs):
        fail("duplicate key")
    return dict(pairs)

raw = sys.stdin.buffer.read()
if len(raw) > 4096:
    fail("larger than 4096 bytes")
try:
    doc = json.loads(raw, object_pairs_hook=no_dup)
except ValueError:
    fail("not valid JSON")
if not isinstance(doc, dict):
    fail("not a JSON object")
want = {"schema", "archive", "repos", "seq", "sha256", "written_at"}
if set(doc) != want:
    fail("keys must be exactly " + ", ".join(sorted(want)))
if type(doc["schema"]) is not int or doc["schema"] != 1:
    fail("schema must be integer 1")
archive = doc["archive"]
if not isinstance(archive, str) or not archive.startswith("talos-data-") or archive == "talos-data-":
    fail("archive must be talos-data-<name>")
repos = doc["repos"]
if not isinstance(repos, list) or not repos or not all(isinstance(x, str) and x for x in repos):
    fail("repos must be a non-empty list of non-empty strings")
if type(doc["seq"]) is not int or doc["seq"] <= 0:
    fail("seq must be an integer > 0")
sha = doc["sha256"]
if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
    fail("sha256 must be 64 lowercase hex digits")
written = doc["written_at"]
if not isinstance(written, str):
    fail("written_at must be a string")
try:
    stamp = datetime.datetime.fromisoformat(written[:-1] + "+00:00" if written.endswith("Z") else written)
except ValueError:
    fail("written_at must be RFC 3339")
if stamp.tzinfo is None:
    fail("written_at must carry a UTC offset")
print(archive)
'
  archive="$(printf '%s' "$receipt" | python3 -c "$validator")"
  pod=$($K3S kubectl -n talos get pod -l app=talos --field-selector=status.phase=Running \
    -o jsonpath='{.items[0].metadata.name}')
  writer="import sys, os; p = '/home/talos/data/event-store-snapshot/archive-receipt.json'; t = p + '.tmp'; d = sys.stdin.buffer.read(); f = open(t, 'wb'); f.write(d); f.close(); os.replace(t, p)"
  printf '%s' "$receipt" | $K3S kubectl -n talos exec -i "$pod" -- python3 -c "$writer"
  echo "borgmatic-dump: talos-data-receipt -> archive-receipt.json ($archive)" >&2
}

if [[ $# -ne 1 ]]; then
  echo "borgmatic-dump: usage: borgmatic-dump <name>" >&2
  echo "  names: mealie horkos navidrome audiobookshelf pulumi-tail8d86e-state" \
    " pulumi-eblu-me-state talos-data paperless-media mealie-data talos-data-receipt" >&2
  exit 2
fi

case $1 in
  # k8s-sqlite: online .backup via in-pod python3.
  mealie)
    dump_sqlite mealie app=mealie /app/data/mealie.db mealie
    ;;
  horkos)
    dump_sqlite horkos app=horkos /data/horkos.db horkos
    ;;
  # k8s-file: the service's own newest backup file, ferried out of a pod.
  navidrome)
    dump_file navidrome app=navidrome /data/backup 'navidrome_backup_*.db' navidrome
    ;;
  audiobookshelf)
    dump_file audiobookshelf app=audiobookshelf /metadata/backups '*.audiobookshelf' audiobookshelf
    ;;
  # k8s-file, pv mode: export read off the PVC's host dir.
  pulumi-tail8d86e-state)
    dump_pv pulumi-stack-backup pulumi-stack-backup /tail8d86e 'stack_*.json' pulumi-tail8d86e-state
    ;;
  pulumi-eblu-me-state)
    dump_pv pulumi-stack-backup pulumi-stack-backup /eblu-me 'stack_*.json' pulumi-eblu-me-state
    ;;
  # k8s-tar: pod data dir tarred in-pod.
  talos-data)
    # session-index.sqlite (+ transient -journal) is a derived cache over
    # sessions/*.jsonl — excluded so a mid-write copy can't be torn; it
    # rebuilds from the jsonl on cold start. The live event store and its WAL
    # are excluded too: the talos engine writes a consistent VACUUM INTO copy
    # to event-store-snapshot/ nightly, and that copy is what the archive keeps.
    dump_tar talos app=talos /home/talos/data talos-data '' \
      'session-index.sqlite*' \
      'event-store/event-store.sqlite*' \
      'event-store-snapshot/event-store.sqlite.tmp'
    ;;
  talos-data-receipt)
    write_receipt
    ;;
  paperless-media)
    require_nfs_reachable paperless paperless-media paperless-media
    require_no_stale_tar paperless app=paperless web paperless-media
    dump_tar paperless app=paperless /usr/src/paperless/media paperless-media web
    ;;
  # The whole mealie data dir (recipe images included). mealie.db is staged
  # by the mealie row above, so its live files are excluded here; the
  # transient .borgmatic-backup-mealie.db is excluded in case a run died
  # before unlinking it. Image ships gnutar (containers/mealie).
  mealie-data)
    dump_tar mealie app=mealie /app/data mealie-data '' \
      'mealie.db*' \
      '.borgmatic-backup-mealie.db' \
      'mealie.log*'
    ;;
  *)
    echo "borgmatic-dump: unknown dump name: $1" >&2
    exit 2
    ;;
esac
