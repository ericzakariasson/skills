#!/usr/bin/env python3
"""Transcript adapter for bots whose history lives on the server, not in the box's store.db / audit.jsonl.

collect.py reads transcript_entries from each bot's store.db and tool calls from audit.jsonl. On the server-side
setup those files are empty, so collect.py finds 0 messages. This adapter reads ReadTranscript dumps instead and
writes a synthetic agent-data root that the unchanged collect.py reads through GROK_BOT_AGENT_DATA.

Standard library only. Read-only on the box: it reads agents/*/profile.json and store.db (mode=ro) and the dumps,
and writes only under --out / --work. It never opens secrets, cookies, tokens or credential files.

Subcommands:
  check     Says whether the box has local history. Prints LOCAL_OK or NEEDS_ADAPTER.
  bots      Lists the user's bots on the box as JSON [{id, name}] (for the first ReadTranscript pass).
  plan      From the dumps read so far, lists the ReadTranscript calls still needed to cover every position.
  build     Turns the dumps into the synthetic root and prints coverage per bot.
  set-totals  Writes counts collect.py cannot see on this setup (routines) into data.json and the filled page.

Owner messages are <user_query> blocks that carry a <timestamp> and start with [tNNNu] or an answered-form marker.
Hidden prompts, memory blocks, automation completions and other agents' messages are not counted. When 4 or more
owner messages in one bot share the same minute stamp they are copies replayed by an account move, not real times,
and are dropped. Tool calls come from CallDynamicTool (namespace and toolName, cursor.* skipped) and Shell.
"""
import argparse, collections, datetime as dt, glob, hashlib, json, os, re, shutil, sqlite3, sys

H = re.compile(r'Transcript of agent "(.*?)" \(([0-9a-f-]+)\), positions (\d+)\u2013(\d+) of (\d+)')
TS = re.compile(r'<timestamp>\w+, (\w+) (\d+), (\d+), (\d+):(\d+) (AM|PM) \(UTC([+-]\d+)(?::(\d+))?\)</timestamp>')
UQ = re.compile(r'<user_query>\s*(.*?)\s*</user_query>', re.S)
OWNER = re.compile(r'^\[t(\d+)u\]|^\[Sent from[^\]]*\]\s*(?:\[Answering your question t(\d+)s\d+)?')
MON = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
LIVE = os.environ.get("GROK_BOT_AGENT_DATA_LIVE", "/home/box/agent-data")


def ts_ms(m):
    mon, d, y, h, mi, ap, off, offm = m.groups()
    h = int(h) % 12 + (12 if ap == "PM" else 0)
    sign = 1 if int(off) >= 0 else -1
    tz = dt.timezone(dt.timedelta(hours=int(off), minutes=(int(offm) if offm else 0) * sign))
    return int(dt.datetime(int(y), MON[mon], int(d), h, int(mi), tzinfo=tz).timestamp() * 1000)


def box_bots(live):
    out = []
    for p in sorted(glob.glob(os.path.join(live, "agents", "*", "profile.json"))):
        try:
            j = json.load(open(p))
        except Exception:
            continue
        out.append({"id": os.path.basename(os.path.dirname(p)), "name": j.get("name") or ""})
    return out


def local_messages(live):
    n = 0
    for db in glob.glob(os.path.join(live, "agents", "*", "store.db")):
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
            n += con.execute("select count(*) from transcript_entries").fetchone()[0]
            con.close()
        except Exception:
            pass
    return n


def read_dumps(dumps):
    for f in sorted(glob.glob(os.path.join(dumps, "*.txt"))):
        try:
            t = open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        m = H.search(t)
        if m:
            yield m, t


def coverage(dumps):
    cov, tot, name = collections.defaultdict(list), {}, {}
    for m, _ in read_dumps(dumps):
        k = m.group(2)
        cov[k].append((int(m.group(3)), int(m.group(4))))
        tot[k] = max(tot.get(k, 0), int(m.group(5)))
        name[k] = m.group(1)
    return cov, tot, name


def cmd_check(a):
    n = local_messages(a.live)
    print("LOCAL_OK" if n > 0 else "NEEDS_ADAPTER", n)


def cmd_bots(a):
    print(json.dumps(box_bots(a.live), indent=1))


def cmd_plan(a):
    cov, tot, name = coverage(a.dumps)
    calls, rows = [], []
    for k in tot:
        seen = bytearray(tot[k])
        for lo, hi in cov[k]:
            for i in range(lo, min(hi + 1, tot[k])):
                seen[i] = 1
        rows.append((name[k], sum(seen), tot[k]))
        i = tot[k] - 1
        while i >= 0:
            if seen[i]:
                i -= 1
                continue
            j = i
            while j >= 0 and not seen[j]:
                j -= 1
            b = i + 1
            while b > j + 1:
                calls.append({"in": k, "before": b, "limit": min(a.step, b - (j + 1))})
                b -= a.step
            i = j
    read = sum(r[1] for r in rows)
    total = sum(r[2] for r in rows)
    json.dump(calls, open(a.calls, "w"))
    print("%d calls still needed; %d of %d positions read" % (len(calls), read, total))
    for n, r, t in sorted(rows, key=lambda x: -x[2]):
        print("  %s: %d/%d" % (n, r, t))


def cmd_build(a):
    agents = {}
    for m, t in read_dumps(a.dumps):
        name, aid, lo, hi, n = m.group(1), m.group(2), int(m.group(3)), int(m.group(4)), int(m.group(5))
        g = agents.setdefault(aid, {"name": name, "total": n, "ranges": [], "owner": {}, "tools": {}, "hidden": 0})
        g["ranges"].append((lo, hi))
        g["total"] = max(g["total"], n)
        for line in t.split("\n"):
            if not line.startswith('{"role"'):
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            for p in e.get("message", {}).get("content", []) or []:
                if not isinstance(p, dict):
                    continue
                if e.get("role") == "user" and p.get("type") == "text":
                    x = p.get("text") or ""
                    q, tm = UQ.search(x), TS.search(x)
                    if not q or not tm:
                        continue
                    body = q.group(1)
                    if body.startswith("[GROK_BOT_HIDDEN_PROMPT"):
                        g["hidden"] += 1
                        continue
                    o = OWNER.match(body)
                    if not o:
                        continue
                    key = o.group(1) or o.group(2) or hashlib.md5(body.encode()).hexdigest()
                    g["owner"][key] = ts_ms(tm)
                elif e.get("role") == "assistant" and p.get("type") == "tool_use":
                    inp = p.get("input") if isinstance(p.get("input"), dict) else {}
                    dyn = p.get("name") == "CallDynamicTool"
                    g["tools"][p.get("id")] = (p.get("name"), inp.get("namespace") if dyn else None, inp.get("toolName") if dyn else None)
    shutil.rmtree(a.out, ignore_errors=True)
    os.makedirs(os.path.join(a.out, "agents"))
    if os.path.isdir(os.path.join(a.live, "workflows")):
        os.symlink(os.path.join(a.live, "workflows"), os.path.join(a.out, "workflows"))
    for b in box_bots(a.live):
        os.makedirs(os.path.join(a.out, "agents", b["id"]))
        shutil.copy(os.path.join(a.live, "agents", b["id"], "profile.json"), os.path.join(a.out, "agents", b["id"], "profile.json"))
    rep = {}
    for aid, g in agents.items():
        d = os.path.join(a.out, "agents", aid)
        if not os.path.isdir(d):
            continue
        per_min = collections.Counter(g["owner"].values())
        replay = {k for k, v in g["owner"].items() if per_min[v] >= 4}
        good = sorted((v, k) for k, v in g["owner"].items() if k not in replay)
        con = sqlite3.connect(os.path.join(d, "store.db"))
        con.execute("create table transcript_entries (seq integer primary key, id text not null unique, entry text not null)")
        for i, (ms, k) in enumerate(good):
            con.execute("insert into transcript_entries values (?,?,?)", (i, "o" + k, json.dumps({"kind": "message", "role": "user", "timestampMs": ms})))
        con.commit()
        con.close()
        n = {"mcp": 0, "shell": 0}
        with open(os.path.join(d, "audit.jsonl"), "w") as fh:
            for nm, ns, tn in g["tools"].values():
                if nm == "CallDynamicTool" and ns and ns != "cursor" and not ns.startswith("cursor."):
                    fh.write(json.dumps({"type": "mcp_tool_call", "serverIdentifier": ns, "toolName": tn or "", "status": "ok"}) + "\n")
                    n["mcp"] += 1
                elif nm == "Shell":
                    fh.write(json.dumps({"type": "shell_command"}) + "\n")
                    n["shell"] += 1
        read, last = 0, -1
        for lo, hi in sorted(g["ranges"]):
            lo = max(lo, last + 1)
            if hi >= lo:
                read += hi - lo + 1
                last = hi
        rep[aid] = {"name": g["name"], "positions_read": read, "positions_total": g["total"], "owner_msgs": len(good),
                    "replay_excluded": len(replay), "hidden_prompts_excluded": g["hidden"], "mcp_calls": n["mcp"], "shell": n["shell"]}
    json.dump(rep, open(a.report, "w"), indent=1)
    tot = collections.Counter()
    for r in rep.values():
        for k, v in r.items():
            if isinstance(v, int):
                tot[k] += v
    print(json.dumps(dict(tot)))
    for aid, r in sorted(rep.items(), key=lambda kv: -kv[1]["owner_msgs"]):
        print(" ", r["name"], json.dumps({k: v for k, v in r.items() if k != "name"}))
    print("Now run collect.py with GROK_BOT_AGENT_DATA=%s" % a.out)


def cmd_set_totals(a):
    vals = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        if k not in ("routines", "routinesSetUp"):
            sys.exit("only routines and routinesSetUp can be set")
        vals[k] = int(v)
    d = json.load(open(a.data))
    d["totals"].update(vals)
    json.dump(d, open(a.data, "w"), indent=1)
    if a.page:
        s = open(a.page).read()
        m = re.search(r"const DATA: Data = (\{.*\});\n", s)
        if not m:
            sys.exit("no DATA block in %s" % a.page)
        pd = json.loads(m.group(1))
        pd["totals"].update(vals)
        open(a.page, "w").write(s[:m.start(1)] + json.dumps(pd) + s[m.end(1):])
    print(json.dumps(d["totals"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "bots", "plan", "build"):
        p = sp.add_parser(name)
        p.add_argument("--live", default=LIVE)
        if name in ("plan", "build"):
            p.add_argument("--dumps", required=True, help="folder holding the ReadTranscript dump .txt files")
        if name == "plan":
            p.add_argument("--step", type=int, default=45)
            p.add_argument("--calls", default="calls.json")
        if name == "build":
            p.add_argument("--out", required=True)
            p.add_argument("--report", default="coverage.json")
    p = sp.add_parser("set-totals")
    p.add_argument("--data", required=True)
    p.add_argument("--page", default="")
    p.add_argument("set", nargs="+", help="routines=N routinesSetUp=N")
    a = ap.parse_args()
    {"check": cmd_check, "bots": cmd_bots, "plan": cmd_plan, "build": cmd_build, "set-totals": cmd_set_totals}[a.cmd](a)


main()
