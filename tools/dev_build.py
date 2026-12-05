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
  weekly                   commits per week (weeks start on Monday, author date, UTC), with the outside share
  releases                 every tag, with its date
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
import datetime as dt, json, os, re, subprocess, sys

URL = "https://gitlab.com/zycord-group/zycord-node.git"
BRANCH = "dev"
REPO_LABEL = "gitlab.com/zycord-group/zycord-node"
RULE_ROW = re.compile(rb"^\| [BF][0-9]+[a-z]? \|", re.M)
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true")


def git(repo, *args, timeout=120):
    r = subprocess.run(["git", "--git-dir", repo, *args], capture_output=True, timeout=timeout, env=GIT_ENV)
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]}: rc {r.returncode}: {r.stderr.decode(errors='replace').strip()[-300:]}")
    return r.stdout


def fetch(cache):
    repo = os.path.join(cache, "zycord-node.git")
    if not os.path.isdir(repo):
        os.makedirs(cache, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", repo], check=True, timeout=30)
    git(repo, "fetch", "-q", "--prune", "--force", URL, f"+refs/heads/{BRANCH}:refs/heads/{BRANCH}", "+refs/tags/*:refs/tags/*", timeout=240)
    return repo


def day(ts):
    return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).date()


def history(repo):
    rows = []
    for line in git(repo, "log", "--format=%H%x1f%P%x1f%at%x1f%an%x1f%ae", f"refs/heads/{BRANCH}").decode(errors="replace").splitlines():
        h, parents, at, name, email = line.split("\x1f")
        rows.append(dict(merge=len(parents.split()) > 1, day=day(at), name=name, email=email.strip().lower()))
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
        a, b = find("e:" + r["email"]), find("n:" + re.sub(r"\s+", "", r["name"].lower()))
        if a != b:
            parent[b] = a
    count = {}
    for r in rows:
        r["who"] = find("e:" + r["email"])
        count[r["who"]] = count.get(r["who"], 0) + 1
    lead = max(count, key=count.get)
    first, last = min(r["day"] for r in rows), max(r["day"] for r in rows)
    wk, out = {}, {}
    for r in rows:
        m = r["day"] - dt.timedelta(days=r["day"].weekday())
        wk[m] = wk.get(m, 0) + 1
        out[m] = out.get(m, 0) + (r["who"] != lead)
    weekly, m = [], first - dt.timedelta(days=first.weekday())
    today = dt.datetime.now(dt.timezone.utc).date()
    end = today - dt.timedelta(days=today.weekday())
    while m <= end:
        weekly.append(dict(week=m.isoformat(), commits=wk.get(m, 0), outside=out.get(m, 0)))
        m += dt.timedelta(days=7)
    return dict(first_commit=first.isoformat(), last_commit=last.isoformat(), commits=len(rows),
                merges=sum(r["merge"] for r in rows), people=len(count), contributors_besides_lead=len(count) - 1,
                outside_commits=sum(1 for r in rows if r["who"] != lead), weekly=weekly)


def releases(repo):
    out = []
    for line in git(repo, "for-each-ref", "--sort=creatordate", "--format=%(refname:short)%09%(creatordate:unix)", "refs/tags").decode().splitlines():
        tag, ts = line.split("\t")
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
    """Contents of the given blobs, read in one git cat-file --batch call."""
    p = subprocess.run(["git", "--git-dir", repo, "cat-file", "--batch"], input=("\n".join(shas) + "\n").encode(),
                       capture_output=True, timeout=180, env=GIT_ENV)
    if p.returncode != 0:
        raise RuntimeError("git cat-file failed")
    data, i, out = p.stdout, 0, {}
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
    for k in ("commits", "go_lines", "test_functions", "protocol_rules", "people"):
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
