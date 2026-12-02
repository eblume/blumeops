"""Watch a Skagit CCE course-catalog category and file a RED heph task into
Erich's heph when a new ceramics class appears.

Stdlib only (urllib, json, re, subprocess, datetime). Designed to run as a
systemd user oneshot (packaged by nixos/ringtail/skagit-cce-watch.nix).

Identity: each listed class carries an "Item Number" (the canonical CCE class
id, what you'd quote when registering). That is the "class id" this watch is
keyed on. A class is *new* when its item number has not been seen before. The
course id (course.aspx?C=) and section id (moreInfoDiv_N) are recorded too, as
fallbacks / provenance.

Alert policy: a new class whose title matches the ceramics pattern files a red
task and fires an ntfy push (self-hosted ntfy.ops.eblu.me, topic "ceramics").
The push then repeats every NAG_MINUTES until the red task is done or dropped,
for at most NAG_HOURS. A new class that is *not* ceramics is recorded (so we
never alert on it again) but files nothing.

First run establishes a baseline. Ceramics classes listed in ALREADY_SEEN are
baselined silently; any *other* ceramics class present on the first run still
alerts, so a class posted between a deploy being written and applied is not
swallowed into the baseline. An ntfy failure never fails the tick.
"""

import datetime
import json
import os
import re
import subprocess
import sys
import urllib.request
from urllib.parse import urlsplit

URL = os.environ.get(
    "SKAGIT_CCE_URL", "https://www.campusce.net/skagit/course/course.aspx?catId=47"
)
STATE_DIR = os.environ.get(
    "SKAGIT_CCE_STATE_DIR",
    os.path.join(os.path.expanduser("~"), ".local", "state", "skagit-cce-watch"),
)
STATE_FILE = os.path.join(STATE_DIR, "state.json")
PROJECT = os.environ.get("SKAGIT_CCE_PROJECT", "Ceramics")
HEPH = os.environ.get("SKAGIT_CCE_HEPH", "heph")
NTFY_URL = os.environ.get("SKAGIT_CCE_NTFY_URL", "https://ntfy.ops.eblu.me")
TOPIC_NAME = os.environ.get("SKAGIT_CCE_NTFY_TOPIC", "ceramics")
NTFY_TOKEN = os.environ.get("SKAGIT_CCE_NTFY_TOKEN", "")
NAG_MINUTES = int(os.environ.get("SKAGIT_CCE_NAG_MINUTES", "15"))
NAG_HOURS = int(os.environ.get("SKAGIT_CCE_NAG_HOURS", "24"))
ALREADY_SEEN = {
    s.strip()
    for s in os.environ.get("SKAGIT_CCE_ALREADY_SEEN", "").split(",")
    if s.strip()
}
# A ceramics class under whatever name the college gives it. Extend as needed;
# the title is short free text, so a loose term net is fine (a near-miss alert
# is cheap, a missed ceramics class is the failure we are here to avoid).
CERAMICS = re.compile(
    r"\b(ceramic|ceramics|pottery|clay|wheel[\s-]?throwing|stoneware|"
    r"porcelain|bisque|kiln|hand[\s-]?building|earthenware)\b",
    re.IGNORECASE,
)
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
# One course panel: the <h3><a course.aspx?C=..>title</a> anchor, then a window
# after it holding the Item Number / section id. The window is generous but
# bounded so a later course's item number is never attributed to the wrong one.
COURSE_RE = re.compile(r"course\.aspx\?C=(\d+)&pc=(\d+)(?:&[a-z0-9=]+)*'>([^<]+)</a>")
ITEM_RE = re.compile(r"Item Number:</strong>\s*(\d+)")
SECTION_RE = re.compile(r"moreInfoDiv_(\d+)")
WINDOW = 4000
# The timer fires every 5 min with up to 30 s of jitter, so a strict
# ">= NAG_MINUTES" check would routinely slip a whole tick late.
NAG_SLACK_MS = 60_000


def log(msg):
    print(f"skagit-cce-watch: {msg}", flush=True)


def now_ms():
    return int(datetime.datetime.now(datetime.UTC).timestamp() * 1000)


def fetch(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"}
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def parse_courses(html):
    entries = []
    for m in COURSE_RE.finditer(html):
        course_id, pc, title = m.groups()
        window = html[m.end() : m.end() + WINDOW]
        im = ITEM_RE.search(window)
        sm = SECTION_RE.search(window)
        item_no = im.group(1) if im else None
        section_id = sm.group(1) if sm else None
        entries.append(
            {
                "key": item_no or course_id,  # item number = the class id
                "item_no": item_no,
                "course_id": course_id,
                "pc": pc,
                "section_id": section_id,
                "title": title.strip(),
            }
        )
    return entries


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
    os.replace(tmp, STATE_FILE)


def heph(*args):
    return subprocess.run([HEPH, *args], capture_output=True, text=True, check=False)


def ensure_project():
    r = heph("project", "list")
    names = set()
    for line in r.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            names.add(parts[1].strip())
    if PROJECT in names:
        return
    r = heph("project", "add", PROJECT)
    if r.returncode != 0:
        log(f"warning: could not create project {PROJECT!r}: {r.stderr.strip()}")


def file_red_task(entry):
    """File the red task; return its node id, or None if filing failed."""
    today = datetime.datetime.now(datetime.UTC).astimezone().date().isoformat()
    title = f"New ceramics class: {entry['title']} (item {entry['key']})"
    r = heph(
        "task",
        title,
        "--project",
        PROJECT,
        "--do-date",
        "today",
        "--attention",
        "red",
        "--json",
    )
    if r.returncode != 0:
        log(f"error: heph task failed for {entry['title']!r}: {r.stderr.strip()}")
        return None
    try:
        node = json.loads(r.stdout).get("node_id")
    except (json.JSONDecodeError, AttributeError):
        node = None
    detail = (
        f"source: {URL}\n"
        f"course page: {course_url(entry)}\n"
        f"item number: {entry['key']}\n"
        f"course id: {entry['course_id']}"
        f"{', section ' + entry['section_id'] if entry['section_id'] else ''}\n"
        f"first seen: {today}\n"
        f"Phone reminders repeat every {NAG_MINUTES} min until this task is "
        f"done or dropped (at most {NAG_HOURS} h)."
    )
    if node:
        c = heph("context", node, "--append", detail)
        if c.returncode != 0:
            log(f"warning: could not append context to {node}: {c.stderr.strip()}")
    log(f"filed RED task node={node} title={title!r}")
    return node


def task_closed(node):
    """True when the task is done/dropped, False when still open, None when
    heph cannot say (the caller keeps nagging: a missed class costs more than
    an extra reminder, and NAG_HOURS bounds it)."""
    r = heph("show", node)
    if r.returncode != 0:
        log(f"warning: heph show {node} failed: {r.stderr.strip()}")
        return None
    # `heph show` prints the node JSON, then `task: {...}` with the scalars,
    # then the context body; only the task block carries `state`.
    i = r.stdout.find("\ntask: ")
    if i < 0:
        return None
    try:
        scalars, _ = json.JSONDecoder().raw_decode(r.stdout[i + len("\ntask: ") :])
    except json.JSONDecodeError:
        return None
    return scalars.get("state") in ("done", "dropped")


def course_url(e):
    """The course page for an entry, on the same host and path as the
    watched catalog, so a tapped notification opens exactly that class."""
    p = urlsplit(URL)
    return f"{p.scheme}://{p.netloc}{p.path}?C={e['course_id']}&pc={e['pc']}"


def ntfy_push(e, reminder=0):
    """Phone alert for a new ceramics class. Returns True on success. Any
    failure is logged and swallowed: a down ntfy must not fail the tick, and
    the next tick retries a reminder whose push failed."""
    if reminder:
        title = f"Reminder {reminder}: new ceramics class"
        body = (
            f"{e['title']}  (item {e['key']}). Reminders stop when Erich's heph "
            f"task is marked done (or after {NAG_HOURS} h)."
        )
    else:
        title = "New ceramics class"
        body = f"New ceramics class: {e['title']}  (item {e['key']})"
    headers = {
        "X-Title": title,
        "X-Priority": "5",
        "X-Click": course_url(e),
    }
    if NTFY_TOKEN:
        headers["Authorization"] = f"Bearer {NTFY_TOKEN}"
    req = urllib.request.Request(
        f"{NTFY_URL.rstrip('/')}/{TOPIC_NAME}",
        data=body.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            log(
                f"ntfy push sent (HTTP {r.status}, reminder={reminder}) to {TOPIC_NAME}"
            )
            return True
    except Exception as exc:  # noqa: BLE001 - best-effort by design
        log(f"warning: ntfy push failed: {exc}")
        return False


def alert(c, state, ts):
    ensure_project()
    node = file_red_task(c)
    pushed = ntfy_push(c)
    state.setdefault("alerts", {})[c["key"]] = {
        "node": node,
        "title": c["title"],
        "course_id": c["course_id"],
        "pc": c["pc"],
        "first_push": ts,
        # 0 when the first push failed, so the next tick retries it at once.
        "last_push": ts if pushed else 0,
        "reminders": 0,
    }


def nag(state, ts):
    """Re-push every open alert whose red task is still open. Returns True
    when state changed."""
    changed = False
    for key, a in state.get("alerts", {}).items():
        if a.get("closed"):
            continue
        if a.get("node") and task_closed(a["node"]):
            a["closed"] = ts
            log(f"item {key}: task {a['node']} closed; reminders stopped")
            changed = True
            continue
        if ts - a["first_push"] > NAG_HOURS * 3_600_000:
            a["closed"] = ts
            a["expired"] = True
            log(f"item {key}: {NAG_HOURS} h reminder window over; reminders stopped")
            changed = True
            continue
        if ts - a["last_push"] < NAG_MINUTES * 60_000 - NAG_SLACK_MS:
            continue
        e = {"key": key, **a}
        if ntfy_push(e, reminder=a["reminders"] + 1):
            a["reminders"] += 1
            a["last_push"] = ts
            changed = True
    return changed


def main():
    ts = now_ms()
    state = load_state()
    # Reminders run before the fetch so a catalog outage does not silence them.
    if nag(state, ts):
        save_state(state)

    try:
        html = fetch(URL)
    except Exception as e:  # noqa: BLE001 - a fetch failure should fail the tick
        log(f"error: fetch failed for {URL}: {e}")
        return 1

    courses = parse_courses(html)
    if not courses:
        # A zero-course parse almost always means a page/parse regression, not an
        # empty catalog. Refuse to touch state so we do not wipe the baseline or
        # flood alerts on the next real fetch; fail the unit so it gets noticed.
        log("error: parsed 0 courses; page layout or parse changed? state untouched")
        return 1

    first_run = "known" not in state
    known = state.get("known", {})
    new = [c for c in courses if c["key"] not in known]
    changed = [
        c
        for c in courses
        if c["key"] in known and known[c["key"]].get("title") != c["title"]
    ]

    for c in changed:
        known[c["key"]]["title"] = c["title"]
        known[c["key"]]["title_changed"] = ts

    alerted = 0
    for c in new:
        known[c["key"]] = {
            "title": c["title"],
            "first_seen": ts,
            "item_no": c["item_no"],
            "course_id": c["course_id"],
        }
        if not CERAMICS.search(c["title"]):
            if not first_run:
                log(
                    f"new non-ceramics class recorded (no alert): item {c['key']}: {c['title']}"
                )
        elif first_run and c["key"] in ALREADY_SEEN:
            log(f"baseline: ceramics item {c['key']} already seen, no alert")
        else:
            alert(c, state, ts)
            alerted += 1

    state["known"] = known
    save_state(state)
    if first_run:
        log(f"baseline: recorded {len(courses)} class(es), {alerted} ceramics alert(s)")
        for c in courses:
            log(f"  - item {c['key']}: {c['title']}")
    else:
        log(
            f"updated: {len(courses)} listed, {len(new)} new "
            f"({alerted} ceramics alert(s)), {len(changed)} title change(s)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
