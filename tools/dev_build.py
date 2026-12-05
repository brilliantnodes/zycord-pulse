#!/usr/bin/env python3
"""Zycord Pulse development figures (v1, Zycord Pulse v1.3): counts the public Zycord node repository automatically.

Replaces the hand count. Reads gitlab.com/zycord-group/zycord-node (branch dev, plus all release tags) into a bare
git copy, counts the figures shown in the page's Development section, and writes them into the "dev" part of
CURRENT_PULSE_JSON. Nothing from the counted repository is run or checked out: files are read as git objects only.

Definitions (the same as the hand counts of 22 Nov 2026, which this script reproduces exactly at commit 4716c29):
  commits, merges          every commit on dev, and the merge commits among them
  first_commit/last_commit author dates (UTC) of the first and newest commit on dev
  people                   distinct authors; two author entries are one person if they share an e-mail address or
                           the same name (case and spaces ignored)
  outside_commits          commits by everyone except the lead developer (the person with the most commits)
  weekly                   commits per week (weeks start on Monday, author date, UTC), with the outside share, up to
                           the last full week (author dates before 2020 or in the future are left out of the weeks)
  releases                 every release-shaped tag (such as v0.7.2), with its date
  go_files, go_lines       .go files on dev and their lines (tests included)
  test_lines               lines in _test.go files
  test_functions           lines starting "func Test" in _test.go files; fuzz_targets the same for "func Fuzz"
  go_packages              folders that hold .go files
  test_vector_files        files under spec/vectors/
  protocol_rules           numbered block (B) and state (F) rules in the rule index of docs/PROTOCOL.md
  protocol_doc_lines       lines of docs/PROTOCOL.md

Safety: if a count fails, or a main figure falls by more than 20% from the current one, nothing is written and the
page keeps the figures it has (exit code 2).

usage: dev_build.py CURRENT_PULSE_JSON CACHE_DIR
"""
import datetime as dt, json, os, re, shutil, signal, subprocess, sys

URL = "https://gitlab.com/zycord-group/zycord-node.git"
BRANCH = "dev"
REPO_LABEL = "gitlab.com/zycord-group/zycord-node"
RULE_ROW = re.compile(rb"^\| [BF][0-9]+[a-z]? \|", re.M)
TAG_OK = re.compile(r"^v?[0-9][0-9A-Za-z.+-]{0,30}$")
MAX_BLOB, MAX_TOTAL = 50 * 2**20, 1024 * 2**20  # refuse to read a counted file over 50 MB, or over 1 GB in all
EARLIEST = dt.date(2020, 1, 1)
# no user or system git config (it could change the output format), no prompts
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


def git(repo, *args, timeout=20, stdin=None):
    """Run git in its own process group, so a timeout also ends its helpers (git-remote-https)."""
    p = subprocess.Popen(["git", "--git-dir", repo, *args], stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=GIT_ENV, start_new_session=True)
    try:
        out, err = p.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise RuntimeError(f"git {args[0]}: timed out after {timeout} s")
    if p.returncode != 0:
        raise RuntimeError(f"git {args[0]}: rc {p.returncode}: {err.decode(errors='replace').strip()[-300:]}")
    return out


def fetch(cache):
    repo = os.path.join(cache, "zycord-node.git")
    if not os.path.isdir(repo):
        os.makedirs(cache, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", repo], check=True, timeout=30, env=GIT_ENV)
    try:
        git(repo, "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=20", "fetch", "-q", "--prune", "--force",
            "--no-recurse-submodules", URL, f"+refs/heads/{BRANCH}:refs/heads/{BRANCH}", "+refs/tags/*:refs/tags/*", timeout=45)
    except Exception:
        shutil.rmtree(repo, ignore_errors=True)  # start clean next time (about 20 MB)
        raise
    return repo


def day(ts):
    return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).date()


def history(repo):
    rows = []
    today = dt.datetime.now(dt.timezone.utc).date()
    # one record per commit, fields and records separated by NUL bytes (git never puts NUL in names or e-mails)
    raw = git(repo, "log", "-z", "--format=%H%x00%P%x00%at%x00%an%x00%ae", f"refs/heads/{BRANCH}", timeout=15)
    f = raw.decode(errors="replace").split("\0")
    for i in range(0, len(f) - 4, 5):
        h, parents, at, name, email = f[i:i + 5]
        h = h.strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", h) or not at.isdigit():
            raise RuntimeError(f"unexpected git log record near {h[:12]!r}")
        d = day(at)
        rows.append(dict(h=h, merge=len(parents.split()) > 1, day=d if EARLIEST <= d <= today else None,
                         name=name, email=email.strip().lower()))
    if not rows:
        raise RuntimeError("no commits on dev")
    # people: union of author entries sharing an e-mail or a normalised name
    parent = {}
    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for r in rows:
        keys = []
        if r["email"]:
            keys.append("e:" + r["email"])
        n = re.sub(r"\s+", "", r["name"].lower())
        if n:
            keys.append("n:" + n)
        r["key"] = keys[0] if keys else "c:" + r["h"]  # an author with no name and no e-mail counts alone
        for k in keys[1:]:
            a, b = find(keys[0]), find(k)
            if a != b:
                parent[b] = a
    count = {}
    for r in rows:
        r["who"] = find(r["key"])
        count[r["who"]] = count.get(r["who"], 0) + 1
    lead = max(count, key=count.get)
    dated = [r for r in rows if r["day"]]  # author dates before 2020 or in the future are left out of dates and weeks
    if not dated:
        raise RuntimeError("no commit with a usable date")
    first, last = min(r["day"] for r in dated), max(r["day"] for r in dated)
    wk, out = {}, {}
    for r in dated:
        m = r["day"] - dt.timedelta(days=r["day"].weekday())
        wk[m] = wk.get(m, 0) + 1
        out[m] = out.get(m, 0) + (r["who"] != lead)
    weekly, m = [], first - dt.timedelta(days=first.weekday())
    # weeks up to the last full week, or to the week of the newest commit if that is later (no empty part-week bar)
    end = max(today - dt.timedelta(days=today.weekday() + 7), last - dt.timedelta(days=last.weekday()))
    while m <= end:
        weekly.append(dict(week=m.isoformat(), commits=wk.get(m, 0), outside=out.get(m, 0)))
        m += dt.timedelta(days=7)
    return dict(first_commit=first.isoformat(), last_commit=last.isoformat(), commits=len(rows),
                merges=sum(r["merge"] for r in rows), people=len(count), contributors_besides_lead=len(count) - 1,
                outside_commits=sum(1 for r in rows if r["who"] != lead), weekly=weekly)


def releases(repo):
    out = []
    for line in git(repo, "for-each-ref", "--sort=creatordate", "--format=%(refname:short)%09%(creatordate:unix)", "refs/tags").decode(errors="replace").splitlines():
        tag, _, ts = line.partition("\t")
        if TAG_OK.match(tag) and ts.strip().isdigit():  # release-shaped tags only, with a date
            out.append(dict(tag=tag, date=day(ts).isoformat()))
    if not out:
        raise RuntimeError("no release tags")
    return out


def tree(repo):
    entries = []
    for e in git(repo, "ls-tree", "-r", "-z", f"refs/heads/{BRANCH}").split(b"\0"):
        if not e:
            continue
        meta, path = e.split(b"\t", 1)
        mode, kind, sha = meta.split()
        if kind == b"blob" and mode != b"120000":
            entries.append((path.decode(errors="replace"), sha.decode()))
    return entries


def blobs(repo, shas):
    """Contents of the given blobs, read in one git cat-file --batch call, after a size check."""
    req = ("\n".join(shas) + "\n").encode()
    total = 0
    for line in git(repo, "cat-file", "--batch-check", stdin=req, timeout=20).decode().splitlines():
        head = line.split()
        if len(head) != 3 or head[1] != "blob":
            raise RuntimeError(f"object {head[0][:12] if head else '?'} missing or not a file")
        size = int(head[2]); total += size
        if size > MAX_BLOB or total > MAX_TOTAL:
            raise RuntimeError("counted files too large; not read")
    data, i, out = git(repo, "cat-file", "--batch", stdin=req, timeout=30), 0, {}
    for sha in shas:
        nl = data.index(b"\n", i)
        head = data[i:nl].split()
        if len(head) != 3:
            raise RuntimeError(f"blob {sha} missing")
        size = int(head[2])
        out[sha] = data[nl + 1:nl + 1 + size]
        i = nl + 1 + size + 1
    return out


def code(repo):
    entries = tree(repo)
    go = [(p, s) for p, s in entries if p.endswith(".go")]
    proto = [s for p, s in entries if p == "docs/PROTOCOL.md"]
    content = blobs(repo, sorted({s for _, s in go} | set(proto)))
    go_lines = test_lines = tests = fuzz = 0
    for p, s in go:
        b = content[s]
        n = b.count(b"\n")
        go_lines += n
        if p.endswith("_test.go"):
            test_lines += n
            tests += len(re.findall(rb"^func Test", b, re.M))
            fuzz += len(re.findall(rb"^func Fuzz", b, re.M))
    if not proto:
        raise RuntimeError("docs/PROTOCOL.md not found")
    pb = content[proto[0]]
    return dict(go_files=len(go), go_packages=len({os.path.dirname(p) for p, _ in go}), go_lines=go_lines,
                test_lines=test_lines, test_functions=tests, fuzz_targets=fuzz,
                test_vector_files=sum(1 for p, _ in entries if p.startswith("spec/vectors/")),
                protocol_rules=len(RULE_ROW.findall(pb)), protocol_doc_lines=pb.count(b"\n"))


def main():
    cur_p, cache = sys.argv[1:3]
    cur = json.load(open(cur_p))
    old = cur.get("dev", {})
    repo = fetch(cache)
    new = dict(old)  # keeps licence and engineering-practice flags, which are read by hand from the docs
    new.update(generated=dt.datetime.now(dt.timezone.utc).date().isoformat(), repo=REPO_LABEL, branch=BRANCH)
    new.update(history(repo))
    new["releases"] = releases(repo)
    new.update(code(repo))
    for k in ("commits", "go_files", "go_lines", "test_functions", "fuzz_targets", "test_vector_files", "protocol_rules", "people"):
        if old.get(k) and new[k] < 0.8 * old[k]:
            print(f"dev figures kept: {k} fell from {old[k]} to {new[k]}", file=sys.stderr)
            sys.exit(2)
    if len(new["releases"]) < len(old.get("releases", [])):
        print(f"dev figures kept: releases fell from {len(old['releases'])} to {len(new['releases'])}", file=sys.stderr)
        sys.exit(2)
    cur["dev"] = new
    tmp = cur_p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cur, f, separators=(",", ":"))
    os.replace(tmp, cur_p)
    print(f"dev figures: {new['commits']} commits, last {new['last_commit']}, {len(new['releases'])} releases "
          f"(latest {new['releases'][-1]['tag']}), {new['go_lines']:,} Go lines, {new['protocol_rules']} rules")


if __name__ == "__main__":
    main()
