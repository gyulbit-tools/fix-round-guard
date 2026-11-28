# Pipe tests for fix_round_guard.py.
# Tests use each Env sequentially; TEMP folders containing literal shell-variable notation are unsupported.
# Env.last() reset after non-object input is guaranteed for ledger and auto calls only.
# Run: python -I -B run_tests.py   (last line: RESULT pass=N fail=M[ skip=K]; exit 1 if anything failed. Just above it,
#   one `FAILED <name>` line per failed test and one `SKIPPED <name>` line per part that could not be checked on this
#   machine. A skip is never counted as a pass.)
#   To test another copy of the hook, give its path in the environment variable FRG_HOOK.
# Every case gets a new temporary folder; the ledger, bundle lists, review-record folder, repo-list place, state, log and
# config file are pointed there with environment variables. The default files under ~/.config/fix-round-guard are never
# touched (the last cases compare them before and after).
# inputs/*.json are hook input templates. Slots such as {{REPO}}, {{REQ}}, {{REQ2}}, {{TGT}}, {{FILE}} are filled per case.
# Child processes run as python -I -B (no byte-code files).
# Each item has a defect side (notice, deny, diagnostic) and a good side (pass, counted as a round) as a pair.
# Case-name prefixes: H header, S shell, A agent, B bundle lists, C counting and messages, F recognized forms (F-OK must
# check the listed calls), SR single-review regressions, R3 to R7 regression groups, CX Codex
# apply_patch and the check-warn mode (template inputs/codex_apply_patch.json), P later fixes (fix_cases). Case names carry no internal review
# numbers; the name says what the case checks.
# hook_func cases load the hook file as a module and run one function (to hit times and file boundaries exactly).
# P24 (oracle_cases) asks PowerShell to parse review commands. It skips if neither powershell.exe nor pwsh is present.
# The reviewer model name used here is gpt-6.2-reviewer; the config written by Env sets codex_review_model to match it.
import datetime, json, os, shutil, subprocess, sys, tempfile, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.environ.get("FRG_HOOK") or os.path.join(os.path.dirname(HERE), "fix_round_guard.py")
PY = sys.executable
INPUTS = os.path.join(HERE, "inputs")
TODAY = time.strftime("%Y-%m-%d")
YEAR_MONTH = time.strftime("%Y-%m")
SHORT = f"{int(time.strftime('%m'))}-{time.strftime('%d')}"
HOME = os.path.expanduser("~")
PS_REVIEW = r"C:\tools\run-review.ps1"
NODE_REVIEW = r"C:\tools\run-review.mjs"
CODEX_CMD = "codex exec --model gpt-6.2-reviewer -c model_reasoning_effort=high --sandbox read-only -"
NO_HEADER = "request file has no review-round header, so this review is not counted as a round"
RESULTS = []
SKIPS = []
LEDGER_DIAGNOSTICS = []
APP = os.path.join(HOME, ".config", "fix-round-guard")
REAL = {
    "ledger": os.path.join(APP, "ledger.jsonl"),
    "ledger1": os.path.join(APP, "ledger.jsonl.1"),
    "state": os.path.join(APP, "state.json"),
    "lock": os.path.join(APP, "state.json.lock"),
    "log": os.path.join(APP, "log.jsonl"),
    "bundles": os.path.join(APP, "bundles"),
}


def fill(obj, subs):
    if isinstance(obj, str):
        for k, v in subs.items():
            obj = obj.replace("{{" + k + "}}", v)
        return obj
    if isinstance(obj, list):
        return [fill(x, subs) for x in obj]
    if isinstance(obj, dict):
        return {k: fill(v, subs) for k, v in obj.items()}
    return obj


def nk(p):
    return os.path.normcase(os.path.realpath(p))


def header(round_, targets, body="# Request\n\nBody\n"):
    lines = [f"review-round: {round_}"] + [f"review-target: {t}" for t in targets]
    return "\n".join(lines) + "\n\n" + body


class Env:
    def __init__(self, name, fake_home=False):
        # fake_home: the hook's home folder (USERPROFILE of the child) is the temp folder, so that ~, %USERPROFILE%, $env:USERPROFILE
        # and $HOME forms of the test files can be written wherever the temp folder is (outside the real home, another drive, 8.3 names).
        self.name = name
        self.tmp = tempfile.mkdtemp(prefix="frg-")
        self.home = self.tmp if fake_home else HOME
        self.repo = os.path.join(self.tmp, "fake repo")  # a path with blanks (like "My Notes 1")
        self.other = os.path.join(self.tmp, "other repo")
        self.bundles = os.path.join(self.tmp, "bundles")
        self.reviews = os.path.join(self.tmp, "review-records")
        self.skipcwd = os.path.join(self.tmp, "skip-me")
        self.config = os.path.join(self.tmp, "config.json")
        for d in (os.path.join(self.repo, "src"), os.path.join(self.repo, "reviews"), self.bundles, self.other,
                  self.reviews, self.skipcwd):
            os.makedirs(d, exist_ok=True)
        with open(self.config, "w", encoding="utf-8") as f:
            json.dump({"review_agents": {"deep-reviewer": "deep", "red-team": "red", "security-reviewer": "red"},
                       "codex_review_model": r"gpt-[\w.]*-reviewer", "skip_cwd": [self.skipcwd]}, f)
        self.ledger = os.path.join(self.tmp, "ledger", "review-ledger.jsonl")
        self.log = os.path.join(self.tmp, "logs", "fix-round-guard.jsonl")
        self.state = os.path.join(self.tmp, "state", "fix-round-guard.json")
        self.env = dict(os.environ)
        self.env.update({
            "FIX_ROUND_GUARD_LEDGER": self.ledger,
            "FIX_ROUND_GUARD_BUNDLES": self.bundles,
            "FIX_ROUND_GUARD_REVIEWS": self.reviews,
            "FIX_ROUND_GUARD_LOG": self.log,
            "FIX_ROUND_GUARD_STATE": self.state,
            "FIX_ROUND_GUARD_CONFIG": self.config,
            "FIX_ROUND_GUARD_REPO_LISTS": json.dumps([{
                "root": self.repo, "glob": r"open-items-[0-9][0-9][0-9][0-9]-[0-9][0-9].md", "section": "Open items",
                "exempt": ["open-items-*.md", "pending-notes*.md", "request-files\\**"]}], ensure_ascii=False),
        })
        for k in ("FIX_ROUND_GUARD_TEST_SLEEP", "FIX_ROUND_GUARD_TEST_SLEEP_OUTPUT"):
            self.env.pop(k, None)
        if fake_home:
            self.env["USERPROFILE"] = self.tmp
        self.target = self.make("src\\target.py", "print('x')\n")
        self.listonly = self.make("src\\listonly.py", "z\n")
        self.ref = self.make("src\\ref.md", "Reference\n")
        self.req = self.make("reviews\\request.md", header("work/r1", [self.target], f"# Request\n\nReference `{self.ref}`\n"))
        self.req2 = self.make("reviews\\request-r2.md", header("work/r2", [self.target, self.listonly]))
        self.tgt = self.make("reviews\\targets-r2.txt", "src/target.py\nsrc/listonly.py\n")
        self.n = 0
        self.last_ledger_call = None

    def make(self, rel, body, encoding="utf-8", raw=None):
        p = rel if os.path.isabs(rel) else os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if raw is not None:
            with open(p, "wb") as f:
                f.write(raw)
        else:
            with open(p, "w", encoding=encoding, newline="\n") as f:
                f.write(body)
        return p

    def hreq(self, round_, targets, body="# Request\n"):
        self.n += 1
        return self.make(f"reviews\\req-{self.n}.md", header(round_, targets, body))

    def subs(self, **kw):
        s = {"REPO": self.repo, "REQ": self.req, "REQ2": self.req2, "TGT": self.tgt, "FILE": self.target,
             "REF": self.ref}
        s.update(kw)
        return s

    def _exec(self, mode, payload, extra_env=None):
        env = dict(self.env)
        env.update(extra_env or {})
        data = None
        try:
            data = json.loads(payload)
            tool = data.get("tool_name")
        except (ValueError, AttributeError):
            tool = None
        tracks_ledger = mode == "ledger" or (mode == "auto" and tool in ("PowerShell", "Bash", "Agent", "Task"))
        if tracks_ledger and isinstance(data, dict):
            call_id = str(data.get("session_id") or "test-session") + "-" + uuid.uuid4().hex
            data["session_id"] = call_id
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            before_log = self.log_bytes()
        else:
            if mode in ("ledger", "auto") and not isinstance(data, dict):
                self.last_ledger_call = {"round_key_status": "no_new_ledger_row", "round_key": None}
            tracks_ledger = False
        t = time.monotonic()
        p = subprocess.run([PY, "-I", "-B", HOOK, mode], input=payload, capture_output=True, env=env, timeout=15)
        dt = time.monotonic() - t
        if tracks_ledger:
            self.last_ledger_call = self.ledger_since(call_id, before_log)
            reason = self.last_ledger_call.get("round_key_status")
            if reason in ("ledger_late", "ledger_lock_failed", "ledger_error"):
                LEDGER_DIAGNOSTICS.append(reason)
        out = p.stdout.decode("utf-8", "replace").strip()
        try:
            parsed, bad = (json.loads(out) if out else None), False
        except Exception:
            parsed, bad = out, True
        return {"code": p.returncode, "out": parsed, "bad_json": bad, "secs": dt,
                "err": p.stderr.decode("utf-8", "replace")}

    def run(self, template, raw=None, extra_env=None, **kw):
        if raw is None:
            with open(os.path.join(INPUTS, template), encoding="utf-8") as f:
                data = fill(json.load(f), self.subs(**kw))
            mode = data.pop("_mode", "auto")
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        else:
            mode, payload = "check", raw
        return self._exec(mode, payload, extra_env)

    def payload(self, tool, tool_input, cwd=None):
        data = {"session_id": "test-session", "cwd": self.repo if cwd is None else cwd,
                "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
        return json.dumps(data, ensure_ascii=False).encode("utf-8")

    def call(self, tool, tool_input, mode="auto", cwd=None, extra_env=None):
        return self._exec(mode, self.payload(tool, tool_input, cwd), extra_env)

    def shell(self, command, tool="PowerShell", cwd=None):
        return self.call(tool, {"command": command}, mode="ledger", cwd=cwd)

    def agent(self, prompt, subagent="deep-reviewer"):
        return self.call("Agent", {"subagent_type": subagent, "prompt": prompt}, mode="ledger")

    def review(self, req, how="agent", subagent="deep-reviewer"):
        if how == "agent":
            return self.agent(f"Read the request file {req} and review it.", subagent)
        return self.shell(f"& '{PS_REVIEW}' -Files @('{self.target}') -Requirements '{req}' -Root '{self.repo}' -Effort high")

    def rounds(self, path, names=("work/r1", "work/r2")):
        for r in names:
            self.review(self.hreq(r, [path]))

    def edit(self, path=None, **kw):
        return self.call("Edit", {"file_path": path or self.target, "old_string": "x", "new_string": "y"},
                         mode="check", **kw)

    def ledger_lines(self):
        if not os.path.exists(self.ledger):
            return []
        out = []
        with open(self.ledger, encoding="utf-8", errors="replace") as f:
            for x in f:
                try:
                    row = json.loads(x)
                    if isinstance(row, dict):
                        out.append(row)
                except Exception:
                    pass
        return out

    def last(self):
        if self.last_ledger_call is not None:
            return self.last_ledger_call
        rows = self.ledger_lines()
        return rows[-1] if rows else {}

    def ledger_since(self, call_id, before_log):
        rows = [row for row in self.ledger_lines() if row.get("session_id") == call_id]
        if rows:
            return rows[-1]
        after_log = self.log_bytes()
        new_log = after_log[len(before_log):] if after_log.startswith(before_log) else after_log
        events = [json.loads(line).get("event") for line in new_log.splitlines() if line.strip()]
        reason = next((event for event in reversed(events) if event in
                       ("ledger_late", "ledger_lock_failed", "ledger_error")), "no_new_ledger_row")
        return {"round_key_status": reason, "round_key": None}

    def log_bytes(self):
        try:
            with open(self.log, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return b""

    def log_events(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(x)["event"] for x in f if x.strip()]

    def bundle(self, name, body, encoding="utf-8", raw=None):
        p = os.path.join(self.bundles, name)
        if raw is not None:
            with open(p, "wb") as f:
                f.write(raw)
        else:
            with open(p, "w", encoding=encoding, newline="\n") as f:
                f.write(body)
        return p

    def two_rounds(self):
        # Round 1: API red-team (request.md, work/r1), round 2: deep review wrapper (request-r2.md, work/r2)
        return self.run("review_redteam.json"), self.run("review_headless.json")

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def kind(r):
    # Look at the exit code and the output shape first (if the exit code is not 0 or the shape is wrong, it is not counted as a pass).
    if r["code"] != 0:
        return f"exit{r['code']}"
    if r["out"] is None:
        return "pass"
    if r.get("bad_json") or not isinstance(r["out"], dict):
        return "badjson"
    h = r["out"].get("hookSpecificOutput")
    if not isinstance(h, dict) or h.get("hookEventName") != "PreToolUse":
        return "badshape"
    if h.get("permissionDecision") == "deny" and h.get("permissionDecisionReason"):
        return "deny"
    if h.get("additionalContext") and "permissionDecision" not in h:
        return "warn"
    return "badshape"


def text_of(r):
    h = (r["out"] or {}).get("hookSpecificOutput") or {} if isinstance(r["out"], dict) else {}
    return h.get("additionalContext") or h.get("permissionDecisionReason") or ""


def check(case, cond, detail=""):
    if not cond and LEDGER_DIAGNOSTICS:
        detail = (detail + " " if detail else "") + "ledger events: " + ", ".join(LEDGER_DIAGNOSTICS)
    LEDGER_DIAGNOSTICS.clear()
    RESULTS.append((case, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + case + (f"  [{detail}]" if detail else ""))


def skip(case, why):
    # Parts that cannot be checked on this PC. They are not counted as a pass; they are left in the SKIP lines at the end and in the skip count of RESULT.
    SKIPS.append((case, why))
    print(f"SKIP {case}  [{why}]")


def fast(r):
    return r["code"] == 0 and r["secs"] < 1.0


def st(row):
    return row.get("round_key_status"), row.get("round_key")


# Comparing the real files (a source of flaky tests): the old version compared modification times and failed when another process wrote the ledger, log or bundle lists during the tests.
# Now only traces left by the test process are looked for: the session_id "test-session" in the test input and the test temp folder name "frg-".
# Ledger and log: only the part appended after the tests started (the whole file if it shrank); state: the whole file; bundle lists: only files changed during the tests.
# The lock file has no content, so traces cannot be told apart and it is not looked at. That a bundle list changed is reported only as a NOTE line.
TRACE_MARKS = ("test-session", "\\frg-", "/frg-")


def snapshot_real():
    snap = {"t": time.time_ns()}
    for k in ("ledger", "ledger1", "log"):
        for p in (REAL[k], REAL[k] + ".1") if k == "log" else (REAL[k],):
            try:
                snap[p] = os.path.getsize(p)
            except OSError:
                snap[p] = None
    try:
        snap["bundles"] = {n: os.stat(os.path.join(REAL["bundles"], n)).st_mtime_ns for n in os.listdir(REAL["bundles"])}
    except OSError:
        snap["bundles"] = {}
    return snap


def line_time(line):
    # A ledger line has "t" (seconds), a log line has "time" (local time string). None if unreadable.
    try:
        rec = json.loads(line)
    except Exception:
        return None
    if not isinstance(rec, dict):
        return None
    t = rec.get("t")
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        return float(t)
    s = rec.get("time")
    if isinstance(s, str):
        try:
            return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z").timestamp()
        except ValueError:
            return None
    return None


def scan_appended(p, start, t0, t1):
    # Look line by line at the part after byte start of p (the appended part). Returns: (number of lines with test traces, lines without traces but created while the tests ran).
    # Traces: the session_id of the test input, the test temp folder name, the temp folder path the tests use. The time the tests ran (1 second before t0 to 1 second after t1);
    # lines written outside it are not from this run and are counted on neither side. A line whose time cannot be read skips the time condition (with a trace, it is on the failure side).
    # A line such as the hook's bad_input has no trace and cannot be told apart from lines left by other processes. So it is not counted as a failure and is left as a NOTE.
    try:
        with open(p, "rb") as f:
            if start:
                f.seek(start)
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return 0, []
    hit, unmarked = 0, []
    for line in data.splitlines():
        if not line.strip():
            continue
        t = line_time(line)
        if t is not None and not (t0 - 1 <= t <= t1 + 1):
            continue
        low = line.lower()
        if any(m in low for m in TRACE_MARKS):
            hit += 1
        elif t is not None:
            unmarked.append(line[:160])
    return hit, unmarked


def real_traces(before, notes=None):
    # Returns: (list of real files with traces, names of bundle list files changed during the tests). New lines without traces are added to the notes list as (file, line).
    t0, t1 = before["t"] / 1e9, time.time()

    def marked(p, start=0):
        try:
            with open(p, "rb") as f:
                if start:
                    f.seek(start)
                low = f.read().decode("utf-8", "replace").lower()
        except OSError:
            return False
        return any(m in low for m in TRACE_MARKS)
    found = []
    for p, size in before.items():
        if p in ("t", "bundles") or not os.path.exists(p):
            continue
        start = size if size is not None and size <= os.path.getsize(p) else 0
        hit, unmarked = scan_appended(p, start, t0, t1)
        if hit:
            found.append(p)
        if notes is not None:
            notes.extend((p, x) for x in unmarked)
    if marked(REAL["state"]):
        found.append(REAL["state"])
    changed = []
    try:
        names = os.listdir(REAL["bundles"])
    except OSError:
        names = []
    for n in names:
        p = os.path.join(REAL["bundles"], n)
        try:
            mt = os.stat(p).st_mtime_ns
        except OSError:
            continue
        if before["bundles"].get(n) != mt:
            changed.append(n)
            if os.path.isfile(p) and marked(p):
                found.append(p)
    return found, changed


# ---------- 1. Request header ----------

def header_cases():
    e = Env("h1")
    a = e.review(e.req, how="shell")
    row = e.last()
    check("H1a red-team with a header in the request file: pass (no output), ledger v2 ok, round work/r1, one target target.py",
          kind(a) == "pass" and fast(a) and row.get("v") == 2 and st(row) == ("ok", "work/r1")
          and row.get("targets") == [nk(e.target)], json.dumps(row, ensure_ascii=False)[:300])
    bare = e.make("reviews\\bare.md", f"# Request\n\nTarget: `{e.target}`\n")
    b = e.review(bare, how="shell")
    row = e.last()
    check("H1b shell request file with no header: diagnostic (unlisted, round null) plus one non-blocking notice line",
          st(row) == ("unlisted", None) and kind(b) == "warn" and "Counted forms table" in text_of(b), f"{st(row)} {text_of(b)[:80]}")
    e.close()

    e = Env("h2")
    gap = e.make("reviews\\gap.md", f"review-round: w/a\n\nreview-target: {e.target}\n")
    e.review(gap, how="shell")
    r1 = e.last()
    late = e.make("reviews\\late.md", f"# Title\nreview-round: w/a\nreview-target: {e.target}\n")
    e.review(late, how="shell")
    r2 = e.last()
    tight = e.make("reviews\\tight.md", f"review-round: w/a\nreview-target: {e.target}\n# Title\n")
    e.review(tight, how="shell")
    r3 = e.last()
    check("H2 the header is only the lines running on from line 1: a shell header without an accepted target or with a title on line 1 is unlisted · adjacent lines are ok",
          st(r1)[0] == "unlisted" and st(r2)[0] == "unlisted" and st(r3) == ("ok", "w/a"), f"{st(r1)} {st(r2)} {st(r3)}")
    e.close()

    e = Env("h3", fake_home=True)
    bad = e.make("reviews\\bad.md", "review-round: w/a\nreview-target: src\\target.py\n"
                 f"review-target: {e.repo}\\src\\missing.py\nreview-target: {e.repo}\\src\\target\n"
                 f"review-target: {e.target} (see note)\n")
    e.review(bad)
    r1 = e.last()
    rel = os.path.relpath(e.target, e.home)
    forms = [f"`{e.target}`", "~\\" + rel, "%USERPROFILE%\\" + rel, "$env:USERPROFILE\\" + rel]
    good = e.make("reviews\\good.md", "review-round: w/a\n" + "".join(f"review-target: {x}\n" for x in forms))
    e.review(good)
    r2 = e.last()
    check("H3 relative paths, missing files, names matching only as a prefix, and paths with text after them are not accepted (no_targets, 4 lines rejected) · "
          "~, %USERPROFILE%, $env:USERPROFILE and backtick wrapping are accepted",
          st(r1)[0] == "no_targets" and r1.get("rejected_targets") == 4 and st(r2)[0] == "ok"
          and r2.get("targets") == [nk(e.target)], f"{st(r1)} {r1.get('rejected_targets')} {st(r2)} {len(forms)}")
    per = []
    for x in forms:  # each form separately: the case above would still pass if only one were accepted and the rest rejected
        e.review(e.make(f"reviews\\form{len(per)}.md", f"review-round: w/a\nreview-target: {x}\n"))
        per.append((st(e.last())[0], e.last().get("rejected_targets")))
    check("H3b each target form (backtick, ~, %USERPROFILE%, $env:USERPROFILE) separately ok, 0 rejected",
          len(per) == 4 and all(p == ("ok", 0) for p in per), str(per))
    e.close()

    e = Env("h4")
    t = e.target
    b8 = e.make("reviews\\bom8.md", None, raw=b"\xef\xbb\xbf" + header("w/a", [t]).encode("utf-8"))
    b16 = e.make("reviews\\bom16.md", None, raw=b"\xff\xfe" + header("w/b", [t]).encode("utf-16-le"))
    b16be = e.make("reviews\\bom16be.md", None, raw=b"\xfe\xff" + header("w/c", [t]).encode("utf-16-be"))
    for p in (b8, b16, b16be):
        e.review(p, how="shell")
    rows = e.ledger_lines()
    broken = e.make("reviews\\broken.md", None, raw=b"review-round: w/\xff\xfe\nreview-target: " + t.encode("utf-8") + b"\n")
    x = e.review(broken, how="shell")
    check("H4 request files with a UTF-8 BOM, UTF-16 LE or BE BOM: all ok · broken UTF-8 shell header: unlisted plus a notice",
          [st(r) for r in rows] == [("ok", "w/a"), ("ok", "w/b"), ("ok", "w/c")]
          and st(e.last())[0] == "unlisted" and kind(x) == "warn",
          json.dumps([st(r) for r in e.ledger_lines()]))
    e.close()

    # Check that the findings of an earlier review are closed by the structure
    e = Env("h5")
    e.review(e.hreq("work/r1", [e.target]), how="shell")
    e.review(e.hreq("work/r1", [e.target]))  # the deep review of the same round uses a different request file
    e.review(e.hreq("work/r1", [e.target]), how="shell")  # a call made again after fixing an input defect
    a, b = e.edit(), e.edit()
    e.review(e.hreq("work/r2", [e.target]))
    c, d = e.edit(), e.edit()
    check("H5 three request files with the same round value (red-team, deep review, a re-run) = one round: both edits pass · "
          "a different round value gives a notice, then a denial",
          [kind(x) for x in (a, b, c, d)] == ["pass", "pass", "warn", "deny"], " ".join(kind(x) for x in (a, b, c, d)))
    e.close()

    e = Env("h6")
    e.rounds(e.target, ("a/r1", "b/r1"))
    e.rounds(e.listonly, ("solo", "other"))
    a, b, c = e.edit(), e.edit(), e.edit(e.listonly)
    e.rounds(e.target, ("a/r2",))
    d = e.edit()
    check("H6  reviews of different works (a/r1, b/r1) and values without / (solo, other) are not merged: pass · same work a/r1, a/r2: notice",
          [kind(x) for x in (a, b, c, d)] == ["pass", "pass", "pass", "warn"], " ".join(kind(x) for x in (a, b, c, d)))
    e.close()

    e = Env("h7")
    for i in range(2):
        plain = e.make(f"reviews\\plain{i}.md", f"# Request {i}\nTarget `{e.target}`\n")
        e.agent(f"Read the request file {plain} now.")
    a = e.edit()
    e.rounds(e.target)
    b = e.edit()
    check("H7 two reviews without a header: not counted, so pass · two rounds with a header: notice",
          kind(a) == "pass" and kind(b) == "warn" and all(r.get("round_key") is None for r in e.ledger_lines()[:2]),
          f"{kind(a)} {kind(b)}")
    e.close()

    e = Env("h8")
    # Narrowed forms: only the listed statements may follow a review, so the reference file is named in -Files and in the request body only
    # (a Get-Item after the review would make the command uncounted).
    for rq in (e.req, e.req2):
        e.shell(f"& '{PS_REVIEW}' -Files @('{e.target}','{e.ref}') -Requirements '{rq}' "
                f"-Root '{e.repo}' -Effort high; \"EXIT=$LASTEXITCODE\"")
    a, b = e.edit(e.ref), e.edit(e.ref)
    c = e.edit()
    check("H8 -Files of the command and reference files named in the request body are not targets: pass · target.py named in the header: notice",
          [kind(x) for x in (a, b, c)] == ["pass", "pass", "warn"]
          and all(nk(e.ref) not in r["targets"] for r in e.ledger_lines()), " ".join(kind(x) for x in (a, b, c)))
    e.close()


# ---------- 3. What is found in the shell ----------

def shell_cases():
    e = Env("s1")
    base = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    e.shell(f"if ($false) {{ {base} }}")
    r1 = e.last()
    e.shell(f"@(1) | ForEach-Object {{ node {NODE_REVIEW} --role deep --request '{e.req}' --targets '{e.tgt}' }}")
    r2 = e.last()
    n_before = len(e.ledger_lines())
    e.shell(f"node --check {NODE_REVIEW}")
    rc = e.last()
    n_after = len(e.ledger_lines())
    e.shell(base + "; exit $LASTEXITCODE")
    r3 = e.last()
    check("S1 conditional branch, review inside a block: unlisted · node --check: unlisted, not counted · plain call (exit after it): ok",
          st(r1) == ("unlisted", None) and r1.get("form_note") == "unlisted" and st(r2) == ("unlisted", None)
          and n_after == n_before + 1 and st(rc) == ("unlisted", None) and rc.get("form_note") == "unlisted" and st(r3)[0] == "ok",
          f"{st(r1)} {st(r2)} {n_before}->{n_after} {rc.get('form_note')} {st(r3)}")
    e.close()

    e = Env("s2")
    e.shell(f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high; "
            f"node {NODE_REVIEW} --role deep --request '{e.req2}' --targets '{e.tgt}'")
    mixed = e.ledger_lines()
    same = e.hreq("work/r1", [e.target])
    e.shell(f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high; "
            f"node {NODE_REVIEW} --role deep --request '{same}' --targets '{e.tgt}'")
    rows = e.ledger_lines()[len(mixed):]
    expected = [(("unlisted", None), "unlisted")]
    check("S2 two reviews in one input give one unlisted diagnostic, with either different or identical round values",
          all([(st(r), r.get("form_note")) for r in group] == expected for group in (mixed, rows)),
          str([[(st(r), r.get("form_note")) for r in group] for group in (mixed, rows)]))
    e.close()

    e = Env("s3")
    doc = e.make("reviews\\design.md", "Design\n")
    e.shell(f"Get-Content -Raw '{e.req}', $x | {CODEX_CMD}")
    r1 = e.last()
    e.shell(f"Get-Content -Raw '{e.req}','{doc}' | {CODEX_CMD}")
    r2 = e.last()
    e.shell(f"$env:CODEX_HOME='C:\\x'; Get-Content -Raw '{e.req}' | {CODEX_CMD}")
    r3 = e.last()
    check("S3 comma in the operand of the read command (several files, even if one is a variable): multiple_requests · one file: ok",
          st(r1)[0] == "unlisted" and st(r2)[0] == "unlisted" and st(r3) == ("ok", "work/r1"),
          f"{st(r1)} {st(r2)} {st(r3)}")
    e.close()

    e = Env("s4")
    e.shell(f"Get-Content -Raw '{e.req}' |\n  {CODEX_CMD}")
    r1 = e.last()
    e.shell(f"Get-Content -Raw '{e.req}'\n{CODEX_CMD}")
    r2 = e.last()
    check("S4 a newline before Codex, with or without a preceding pipe: unlisted",
          [(st(r), r.get("form_note")) for r in (r1, r2)] == [(("unlisted", None), "unlisted")] * 2,
          str([(st(r), r.get("form_note")) for r in (r1, r2)]))
    e.close()

    e = Env("s5")
    e.shell(f"@'\nreview-round: here/r1\nreview-target: {e.target}\n\nPlease review.\n'@ | {CODEX_CMD}")
    r1 = e.last()
    x = e.shell(f"@'\nPlease review. Target {e.target}\n'@ | {CODEX_CMD}")
    r2 = e.last()
    # Allowed-form version: a here-string is unlisted (the structure blocks the class of bugs where a here-string written adjacent to a word was misread).
    check("S5 here-string before a pipe: unlisted even with a header, plus a notice (allowed-forms hint)",
          st(r1) == ("unlisted", None) and r1.get("form_note") == "unlisted" and st(r2)[0] == "unlisted"
          and "not counted as a round" in text_of(x) and "Counted forms table" in text_of(x), f"{st(r1)} {st(r2)} {text_of(x)[:60]}")
    e.close()

    e = Env("s6")
    x = e.shell(f"CODEX_HOME=/c/x {CODEX_CMD} < '{e.req}'", tool="Bash")
    r1 = e.last()
    e.shell(f"{CODEX_CMD} < '{e.repo}\\reviews\\nope.md'", tool="Bash")
    r2 = e.last()
    # Allowed-form version: Bash shells are not counted.
    check("S6 review in a Bash shell (< redirect, VAR=value): unlisted + notice",
          [st(r) for r in (r1, r2)] == [("unlisted", None)] * 2 and r1.get("form_note") == "unlisted" and kind(x) == "warn",
          f"{st(r1)} {st(r2)}")
    e.close()

    e = Env("s7")
    e.shell(f"Get-Content '{PS_REVIEW}' | Select-Object -First 5; Get-Content '{e.target}'")
    e.shell(f"Select-String -Path '{e.target}' -Pattern 'run-review.mjs'")
    e.shell(f"Get-Content -Raw '{e.req}' | codex exec --model gpt-6.2-worker -")
    e.shell(f"& 'C:\\tools\\codex-wrapper.ps1' -PromptFile '{e.req}' -OutFile x -Task t -Effort high")
    n0 = len(e.ledger_lines())
    e.shell(f"rg 'codex exec --model gpt-6.2-reviewer' '{e.target}'", tool="Bash")
    n1 = [st(r) for r in e.ledger_lines()]
    e.run("review_codex.json")
    check("S7 PowerShell and Bash inputs mentioning wrapper names or the configured model: unlisted · "
          "subscription codex review form: ok",
          n0 == 2 and n1 == [("unlisted", None)] * 3 and st(e.last()) == ("ok", "work/r1"), f"{n0} {n1} {st(e.last())}")
    e.close()

    e = Env("s8")
    e.shell(f"node {NODE_REVIEW} --role red --request reviews\\request.md --targets reviews\\targets-r2.txt", cwd=e.repo)
    r1 = e.last()
    e.shell(f"cd C:\\; node {NODE_REVIEW} --role red --request reviews\\request.md --targets reviews\\targets-r2.txt",
            cwd=e.repo)
    r2 = e.last()
    e.shell(f"$r = '{e.req2}'; & {PS_REVIEW} -Files @('{e.target}') -Requirements $r -Root '{e.repo}' -Effort high")
    r3 = e.last()
    check("S8 relative --request is ok against the working folder · cd and a request path assigned to a variable: unlisted",
          st(r1) == ("ok", "work/r1") and r1["kind"] == "red" and st(r2)[0] == "unlisted" and r2.get("form_note") == "unlisted"
          and st(r3) == ("unlisted", None) and r3.get("form_note") == "unlisted", f"{st(r1)} {st(r2)} {r2.get('form_note')} {st(r3)}")
    e.close()

    e = Env("s9")
    e.run("review_mixed_cmd.json", MIXED=e.target.replace("\\", "/"))
    r1 = e.last()
    msys = "/c/" + e.req2[3:].replace("\\", "/")
    e.shell(f"pwsh -File C:/tools/run-review.ps1 -Files x -Requirements '{msys}' -Effort high",
            tool="Bash")
    r2 = e.last()
    e.shell(f"pwsh -File {PS_REVIEW} -Files x -Requirements '{e.req}' -Root '{e.repo}' -Effort high")
    r3 = e.last()
    # Allowed-form version: Bash shells and the pwsh -File form are unlisted (the allowed form is `& …\run-review.ps1`).
    check("S9 Bash pwsh -File, request file in the /c/ form: unlisted · pwsh -File in PowerShell: unlisted",
          [st(r) for r in (r1, r2, r3)] == [("unlisted", None)] * 3 and r3.get("form_note") == "unlisted",
          f"{st(r1)} {st(r2)} {st(r3)} {r3.get('form_note')}")
    e.close()


def agent_cases():
    e = Env("a1")
    e.agent(f"review-round: inline/r1\nreview-target: {e.target}\n\nPlease review.")
    r1 = e.last()
    e.agent(f"Request file {e.req}를 read. Target {e.target} reference {e.ref}:42")  # Hangul particle directly after the path, kept on purpose
    r2 = e.last()
    e.agent(f"Read {e.req} and the earlier request file {e.req2} please.")
    r3 = e.last()
    n0 = len(e.ledger_lines())
    e.agent(f"Read the request file {e.req} and review it.", subagent="general-purpose")
    n1 = len(e.ledger_lines())
    e.agent(f"Read the request file {e.req} and review it.", subagent="security-reviewer")
    r4 = e.last()
    check("A1 Agent: header at the very start of the prompt ok · request file path with a Korean particle attached ok (target and reference paths have no header and are ignored) · "
          "two files with a header: multiple_requests · general-purpose: ledger not written · security-reviewer: red ok",
          st(r1) == ("ok", "inline/r1") and st(r2) == ("ok", "work/r1") and st(r3)[0] == "multiple_requests"
          and n1 == n0 and r4.get("kind") == "red" and st(r4)[0] == "ok", f"{st(r1)} {st(r2)} {st(r3)} {n0}/{n1} {st(r4)}")
    e.close()

    e = Env("a2")
    e.agent(f"Read the request file `{e.req2} (old).txt` and review it.")
    r1 = e.last()
    e.agent(f"Read the request file `{e.req2}` and review it.")
    r2 = e.last()
    check("A2 if a wrapped path is a missing file, a file matching only its prefix is not picked (no_request) · wrapped real path: ok",
          st(r1)[0] == "no_request" and st(r2) == ("ok", "work/r2"), f"{st(r1)} {st(r2)}")
    e.close()

    #  cwd .dot-dir (blank, dot folder) · absolute path with blanks and Hangul
    e = Env("a3")
    notes_dir = os.path.join(e.tmp, "My Notes 1")
    dotdir = os.path.join(notes_dir, ".dot-dir")
    os.makedirs(dotdir, exist_ok=True)
    note = e.make(os.path.join(notes_dir, "Sub Folder", "References", "한글 노트 파일.md"), "# Note\n")  # Hangul in the file name kept on purpose (non-ASCII path with blanks)
    for r in ("dotdir/r1", "dotdir/r2"):
        rq = e.make(os.path.join(dotdir, f"req-{r[-2:]}.md"), header(r, [note]))
        e.agent(f"Read the request file {rq} and review it.")
    rows = e.ledger_lines()
    w = e.edit(note, cwd=dotdir)
    e.bundle("My Notes 1.md", f"{notes_dir}\n\n## Bundles\n- open-bundle: {note.replace(chr(92), '/')}\n")
    p = e.edit(note, cwd=dotdir)
    check("A3  cwd .dot-dir, path with blanks and Hangul: caught as a header target, so a notice · passes with an 'open-bundle:' line in the / form",
          [st(r)[0] for r in rows] == ["ok", "ok"] and rows[0]["targets"] == [nk(note)] and kind(w) == "warn"
          and kind(p) == "pass", f"{[st(r) for r in rows]} {kind(w)} {kind(p)}")
    e.close()


# ---------- 4. Bundle side ----------

def bundle_cases():
    def case(name, body, expect, list_name="fake.md", raw=None):
        e = Env(name)
        e.two_rounds()
        e.bundle(list_name, body(e) if body else None, raw=raw(e) if raw else None)
        r = e.edit()
        e.close()
        return kind(r) == expect, kind(r)

    t = lambda e: e.target
    goods = [
        ("B1a", lambda e: f"{e.repo}\n\n## Bundles\nopen-bundle: {t(e)}\n"),
        ("B1b", lambda e: f"{e.repo}\n\n## Bundles\n- open-bundle: {t(e)}\n"),
        ("B1c", lambda e: f"{e.repo}\n\n## Bundles\n  * open-bundle: `{t(e)}` (round 2)\n"),
        ("B1d", lambda e: f"{e.repo}\n\n## Bundles\n- open-bundle: {t(e).upper().replace(chr(92), '/')}\n"),
    ]
    bads = [
        ("B1e", lambda e: f"{e.repo}\n\n## Bundles\n- closed-bundle: {t(e)}\n"),
        ("B1f", lambda e: f"{e.repo}\n\n## Bundles\n- open-bundle: src\\target.py\n"),
        ("B1g", lambda e: f"{e.repo}\n\n## Bundles\n- open-bundle: {t(e)} (round 2)\n"),
        ("B1h", lambda e: f"{e.repo}\n\n## Bundles\n- memo: open-bundle: {t(e)}\n"),
        ("B1i", lambda e: f"{e.repo}\n\n## Bundles\n- open-bundle: {t(e)}.bak\n"),
    ]
    res = [case(n, b, "pass") for n, b in goods] + [case(n, b, "warn") for n, b in bads]
    check("B1 'open-bundle: absolute path' (no bullet, - , * , backtick plus trailing text, uppercase and /): pass · closed-bundle, relative path, "
          "unwrapped trailing text, mid-line, .bak: notice", all(ok for ok, _ in res), " ".join(k for _, k in res))

    res = [
        case("B2a", lambda e: f"{e.repo}\n\n## {TODAY} target.py two rounds — open\n- target `{t(e)}`\n- urgency: normal. status: open.\n", "warn"),
        case("B2b", lambda e: f"{e.repo}\n\n## Bundles\n- open-bundle: {e.listonly}\n- status: not closed.\n- target.py status: open\n", "warn"),
        case("B2c", lambda e: f"{e.repo}\n\n## Bundles\n- open-bundle: {t(e)}\n- urgency: normal. status: closed.\n", "pass"),
    ]
    check("B2 old open items without a marker ('status: open', heading '— open'): notice · 'status: not closed' is irrelevant (notice) · "
          "an 'open-bundle:' line passes even if the status text says closed", all(ok for ok, _ in res), " ".join(k for _, k in res))

    res = [case("B3a", lambda e: f"{e.repo}\n- open-bundle: {t(e)}\n", "pass", ".hidden.md"),
           case("B3b", lambda e: f"{e.repo}\n- closed-bundle: {t(e)}\n", "warn", ".hidden.md")]
    check("B3 open-bundle in a dot-named list (.hidden.md): pass · closed-bundle: notice", all(ok for ok, _ in res),
          " ".join(k for _, k in res))

    e = Env("B4")
    e.two_rounds()
    w = e.edit()
    e.bundle("fake.md", f"{e.repo}\n- open-bundle: {e.target}\n")
    p = e.edit()
    e.bundle("fake.md", f"{e.repo}\n- closed-bundle: {e.target}\n")
    w2, d = e.edit(), e.edit()
    e.bundle("fake.md", f"{e.repo}\n- closed-bundle: {e.target}\n\n## New bundle\n- closed-bundle: {e.target}\n")
    w3, d3 = e.edit(), e.edit()
    check("B4 notice → open-bundle pass (count back to 0) → after closing, notice again → denial → new closed marker on the same file (new unit) → notice again → denial",
          [kind(x) for x in (w, p, w2, d, w3, d3)] == ["warn", "pass", "warn", "deny", "warn", "deny"],
          " ".join(kind(x) for x in (w, p, w2, d, w3, d3)))
    e.close()

    res = [
        case("B5a", lambda e: f"{e.repo}\n- [{TODAY}] user-directed: {t(e)}\n", "pass"),
        case("B5b", lambda e: f"{e.repo}\n- [{TODAY}] urgent: `{t(e)}` relaxation patch\n", "pass"),
        case("B5c", lambda e: f"{e.repo}\n- [2026-01-02] user-directed: {t(e)}\n", "warn"),
        case("B5d", lambda e: f"{e.repo}\n- [2026-02-30] user-directed: {t(e)}\n", "warn"),
        case("B5e", lambda e: f"{e.repo}\n- user-directed: {t(e)} ({TODAY})\n", "warn"),
        case("B5f", lambda e: f"{e.repo}\n- [{SHORT}] user-directed: {t(e)}\n", "warn"),
        case("B5g", lambda e: f"{e.repo}\n- [{TODAY}] user-directed: src\\target.py\n", "warn"),
        case("B5h", lambda e: f"{e.repo}\n- [{TODAY}] rush: asap {t(e)}\n", "warn"),
    ]
    check("B5 '- [today] user-directed:' and 'urgent:' + absolute path: pass · date before the first round, nonexistent date (2026-02-30), "
          "no leading date field, short date, relative path, 'rush: asap': notice", all(ok for ok, _ in res), " ".join(k for _, k in res))

    ok1, k1 = case("B6a", None, "pass", raw=lambda e: b"\xff\xfe" + f"{e.repo}\n- open-bundle: {t(e)}\n".encode("utf-16-le"))
    e = Env("B6b")
    e.two_rounds()
    w = e.edit()
    e.bundle("broken.md", None, raw=f"{e.repo}\n- open-bundle: {e.target}\n".encode("utf-8") + b"\xff\xfe broken\n")
    a, b = e.edit(), e.edit()
    os.remove(os.path.join(e.bundles, "broken.md"))
    d = e.edit()
    check("B6 open-bundle in a UTF-16 BOM list: pass · broken UTF-8 list after a notice: both edits pass (unknown) · once removed, denial",
          ok1 and [kind(x) for x in (w, a, b, d)] == ["warn", "pass", "pass", "deny"] and "bundle_unknown" in e.log_events(),
          f"{k1} " + " ".join(kind(x) for x in (w, a, b, d)))
    e.close()

    def open_items_file(text):
        return lambda e: e.make(f"open-items-{YEAR_MONTH}.md", text)

    def case_repo(name, text, expect):
        e = Env(name)
        e.two_rounds()
        open_items_file(text)(e)
        r = e.edit()
        e.close()
        return kind(r) == expect, kind(r)
    res = [case_repo("B7a", f"# Open list\n\n## Open items\n\n- **target.py bundle({SHORT})** — second round\n  continuation line\n\n## Closed items\n", "pass"),
           case_repo("B7b", "# Open list\n\n## Open items\n\n- **another line**\n(→ 11-17: fixing target.py is left as a bundle.)\n\n## Closed items\n", "pass"),
           case_repo("B7c", "# Open list\n\n## Open items\n\n- **another line**\n\n## Closed items\n- target.py old matter\n", "warn"),
           case_repo("B7d", "# Open list\n\n## Other section\n\n- **another line**\n", "pass")]
    check("B7 repo list parsing is kept: 'Open items' bullet, '(→' appended line: pass · only under the closed section: notice · no section: pass (unknown)",
          all(ok for ok, _ in res), " ".join(k for _, k in res))

    e = Env("B8")
    e.two_rounds()
    e.edit()
    lp = e.bundle("locked.md", f"{e.repo}\n- open-bundle: {e.target}\n")
    import msvcrt
    fd = os.open(lp, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, os.path.getsize(lp))
        a, b = e.edit(), e.edit()
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, os.path.getsize(lp))
    finally:
        os.close(fd)
    os.remove(lp)
    c = e.edit()
    check("B8 one list cannot be read after a notice: both edits pass · once it can be read again and there is no evidence, denial",
          [kind(x) for x in (a, b, c)] == ["pass", "pass", "deny"], " ".join(kind(x) for x in (a, b, c)))
    e.close()

    res = [case("B9a", lambda e: f"{e.repo}\n" + ("- filler line " + "a" * 240 + "\n") * 4000 + f"- open-bundle: {t(e)}\n", "pass"),
           case("B9b", lambda e: f"{e.repo}\n" + ("- filler line " + "a" * 240 + "\n") * 4000 + f"- closed-bundle: {t(e)}\n", "warn")]
    check("B9 open-bundle at the end of a list of about 1MB: pass · closed-bundle: notice", all(ok for ok, _ in res), " ".join(k for _, k in res))


# ---------- 5, 6, 7. Messages, storage, counting ----------

def count_cases():
    e = Env("c1")
    e.two_rounds()
    r1, r2, r3 = e.run("edit.json"), e.run("edit.json"), e.run("multiedit.json")
    msg1, reason = text_of(r1), text_of(r2)
    check("C1a first attempt notice (pass, within 1 second) → second denied → third (MultiEdit) also denied",
          [kind(x) for x in (r1, r2, r3)] == ["warn", "deny", "deny"] and fast(r1) and fast(r2),
          " ".join(kind(x) for x in (r1, r2, r3)))
    check("C1b denial text: round value, ledger path, an 'open-bundle: <absolute path of this file>' line, user-directed form and date, "
          "paths of the lists read, copy-restore hint · the notice ends with the 'next attempt will be denied' sentence",
          all(s in reason for s in ("work/r1", "work/r2", e.ledger, f"open-bundle: {e.target}",
                                    f"- [{TODAY}] user-directed: {e.target}", e.bundles, "Restoring a copy with Edit or Write"))
          and msg1.rstrip().endswith("A further attempt to edit this file will be blocked.") and msg1.startswith(reason[:40]), reason[:200])
    check("C1c log has warn 1, deny 2", e.log_events().count("warn") == 1 and e.log_events().count("deny") == 2,
          str(e.log_events()))
    other = e.make("src\\second.py", "y\n")
    e.rounds(other)
    s1 = e.edit(other)
    e.rounds(e.target, ("work/r3",))
    r4, r5 = e.edit(), e.edit()
    check("C1d another file is counted separately (notice) · after a new round (round 3), notice again → denial",
          kind(s1) == "warn" and kind(r4) == "warn" and "3 rounds" in text_of(r4) and kind(r5) == "deny",
          f"{kind(s1)} {kind(r4)} {kind(r5)}")
    e.close()

    e = Env("c2")
    nb = e.make("src\\nb.ipynb", "{}\n")
    e.rounds(nb)
    a = e.call("NotebookEdit", {"notebook_path": nb, "new_source": "x"})
    b = e.call("NotebookEdit", {"notebook_path": nb, "new_source": "x"})
    c = e.call("NotebookEdit", {"notebook_path": e.ref, "new_source": "x"})
    check("C2 NotebookEdit: a two-round target gets a notice → denial · a notebook that was not reviewed passes",
          [kind(x) for x in (a, b, c)] == ["warn", "deny", "pass"], " ".join(kind(x) for x in (a, b, c)))
    e.close()

    e = Env("c3")
    e.two_rounds()
    t = e.edit(extra_env={"FIX_ROUND_GUARD_TEST_SLEEP_OUTPUT": "3"})
    w, d = e.edit(), e.edit()
    check("C3 time limit exceeded just before output: exit 0 within 1.5 seconds with no output · the next is still notice → denial",
          t["code"] == 0 and t["out"] is None and t["secs"] < 1.5 and kind(w) == "warn" and kind(d) == "deny",
          f"{t['secs']:.2f}s {kind(t)} {kind(w)} {kind(d)}")
    e.close()

    def concurrent(e, n, extra=None):
        env = dict(e.env)
        env.update(extra or {})
        data = e.payload("Edit", {"file_path": e.target, "old_string": "x", "new_string": "y"})
        procs = [subprocess.Popen([PY, "-I", "-B", HOOK, "check"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env) for _ in range(n)]
        for p in procs:
            p.stdin.write(data)
            p.stdin.close()
        outs = []
        for p in procs:
            p.wait(timeout=20)
            raw = p.stdout.read().decode("utf-8", "replace").strip()
            outs.append(kind({"code": p.returncode, "out": json.loads(raw) if raw else None}))
        return outs

    e = Env("c4")
    e.two_rounds()
    outs = concurrent(e, 2, {"FIX_ROUND_GUARD_TEST_SLEEP_OUTPUT": "0.15"})
    check("C4 two judgments on the same file at the same time (0.15 s pause before output): one notice, the other a denial or no output",
          outs.count("warn") == 1 and all(o in ("warn", "deny", "pass") for o in outs), str(outs))
    e.close()

    e = Env("c5")
    e.two_rounds()
    outs = concurrent(e, 6)
    nxt = e.edit()
    check("C5 six simultaneous judgments: exactly one notice, the rest denials or no output · the attempt after that is denied",
          outs.count("warn") == 1 and all(o in ("warn", "deny", "pass") for o in outs) and kind(nxt) == "deny",
          f"{outs} {kind(nxt)}")
    e.close()

    e = Env("c6")
    e.two_rounds()
    import msvcrt
    lock = e.state + ".lock"
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        n0 = len(e.ledger_lines())
        a = e.edit()
        e.review(e.req)
        n1 = len(e.ledger_lines())
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)
    b = e.edit()
    e.review(e.req)
    n2 = len(e.ledger_lines())
    check("C6 if the lock cannot be taken: the edit passes with no output and the ledger is not written · after it is free: notice, ledger written",
          kind(a) == "pass" and n1 == n0 and kind(b) == "warn" and n2 == n1 + 1, f"{kind(a)} {n0}->{n1} {kind(b)} {n2}")
    e.close()

    e = Env("c7")
    e.two_rounds()
    old = (json.dumps({"v": 2, "t": 1.0, "round_key": "old/x", "round_key_status": "ok", "targets": ["c:\\old\\x.py"]}) + "\n").encode()
    for _ in range(2):
        with open(e.ledger, "ab") as f:
            f.write(old * (4 * 1024 * 1024 // len(old) + 10))
        e.review(e.hreq("work/r3", [e.listonly]))
    small = os.path.getsize(e.ledger) < 100000
    r = e.edit()
    with open(e.ledger, "ab") as f:
        f.write(old * (4 * 1024 * 1024 // len(old) + 10))
    held = open(e.ledger, "rb")
    try:
        e.review(e.hreq("work/r4", [e.listonly]))
    finally:
        held.close()
    appended = any(x.get("round_key") == "work/r4" for x in e.ledger_lines())
    check("C7 even if the ledger exceeds 4MB twice, rounds within 7 days survive the rewrite (notice) · even if the rewrite is blocked (file open), "
          "it still appends and logs compact_error",
          small and kind(r) == "warn" and appended and "compact_error" in e.log_events(),
          f"small={small} {kind(r)} appended={appended} compact_error_logged={'compact_error' in e.log_events()}")
    e.close()

    e = Env("c8")
    e.two_rounds()
    w = e.edit()
    e.env["FIX_ROUND_GUARD_REPO_LISTS"] = "{broken"
    a, b = e.edit(), e.edit()
    with open(e.state, encoding="utf-8") as f:
        n_after = list(json.load(f)["files"].values())[0]["n"]
    e.env["FIX_ROUND_GUARD_REPO_LISTS"] = "[]"
    d = e.edit()
    check("C8 broken REPO_LISTS after a notice: both edits pass, count unchanged (1) · after fixing: denial",
          [kind(x) for x in (w, a, b, d)] == ["warn", "pass", "pass", "deny"] and n_after == 1
          and "bad_config" in e.log_events(), " ".join(kind(x) for x in (w, a, b, d)) + f" n={n_after}")
    e.close()

    e = Env("c9")
    e.two_rounds()
    u, u2 = e.edit(cwd=e.skipcwd), e.edit(cwd=e.skipcwd)
    n = e.edit()
    check("C9 cwd is the skip_cwd of the config: both edits pass · repository cwd: notice", [kind(x) for x in (u, u2, n)] == ["pass", "pass", "warn"],
          " ".join(kind(x) for x in (u, u2, n)))
    e.close()

    e = Env("c10")
    for i in range(3):
        e.review(e.hreq(f"work/r{i}", [e.target]))
    w = e.edit()
    rows = e.ledger_lines()
    with open(e.ledger, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows[1:]))
    d = e.edit()
    e.review(e.hreq("work/new", [e.target]))
    w2 = e.edit()
    check("C10 notice at three rounds → one drops out of the window: denial → new round: notice again",
          [kind(x) for x in (w, d, w2)] == ["warn", "deny", "warn"], " ".join(kind(x) for x in (w, d, w2)))
    e.close()

    e = Env("c11")
    files = [os.path.join(e.bundles, "fake.md"), e.make(os.path.join(e.reviews, "x", "request.md"), "r\n"),
             e.make(f"open-items-{YEAR_MONTH}.md", "# Open list\n\n## Open items\n"), e.make("open-items-notes.md", "n\n"),
             e.make("pending-notes-11.md", "p\n"), e.make("request-files\\a\\b.md", "b\n")]
    open(files[0], "w").close()
    old_t = time.time() - 3600
    os.utime(files[0], (old_t, old_t))  # an old empty list, not one just emptied (being written) (outside the R4a judgment)
    src = e.make("src\\open-items-parser.py", "p\n")
    sub = os.path.join(e.bundles, "sub", "x.md")
    os.makedirs(os.path.dirname(sub), exist_ok=True)
    open(sub, "w").close()
    for p in files + [src, sub]:
        e.rounds(p)
    ex = [kind(e.edit(p)) for p in files for _ in range(2)]
    a, b = e.edit(src), e.edit(sub)
    check("C11  bundle lists, under the review-record folder, open-items-*.md, pending-notes*.md, under request-files: "
          "both edits pass · src\\open-items-parser.py, a file in a subfolder of the bundle folder: notice",
          ex == ["pass"] * len(ex) and kind(a) == "warn" and kind(b) == "warn", f"{ex} {kind(a)} {kind(b)}")
    e.close()

    e = Env("c12")
    legacy = {"t": round(time.time(), 3), "round_key": nk(e.req), "round_key_status": "ok", "targets": [nk(e.target)]}
    os.makedirs(os.path.dirname(e.ledger), exist_ok=True)
    with open(e.ledger, "w", encoding="utf-8") as f:
        f.write(json.dumps(legacy) + "\n" + json.dumps(dict(legacy, round_key=nk(e.req2))) + "\n")
    a = e.edit()
    e.rounds(e.target)
    b = e.edit()
    check("C12 two old-format ledger lines (no v, request path as key): not counted, so pass · two v2 rounds: notice",
          kind(a) == "pass" and kind(b) == "warn", f"{kind(a)} {kind(b)}")
    e.close()


def failure_cases():
    e = Env("f1")
    r = e.run(None, raw=b"{not json")
    check("F1a broken JSON: exit 0, no output, log bad_input", r["code"] == 0 and r["out"] is None and "bad_input" in e.log_events())
    r = e.run(None, raw=b"[1,2]")
    check("F1b JSON but not an object: pass", r["code"] == 0 and r["out"] is None)
    r = e.run("edit_bad_input.json")
    check("F1c tool_input is a string: pass", r["code"] == 0 and r["out"] is None)
    r = e.run("edit.json")
    check("F1d no ledger: pass", kind(r) == "pass" and not os.path.exists(e.ledger))
    e.two_rounds()
    os.makedirs(os.path.dirname(e.state), exist_ok=True)
    with open(e.state, "wb") as f:
        f.write(b" {broken")
    r = e.run("edit.json")
    check("F1e broken state file: notice (no denial)", kind(r) == "warn")
    r = e.run("edit.json")
    check("F1f next attempt after the broken state is rewritten: denial", kind(r) == "deny")
    nlog = len(e.log_events())
    r = e.run("edit.json", extra_env={"FIX_ROUND_GUARD_TEST_SLEEP": "3"})
    check("F1g time limit exceeded right after start: exit 0 within 1.5 seconds, no output, nothing logged either",
          r["code"] == 0 and r["out"] is None and r["secs"] < 1.5 and len(e.log_events()) == nlog, f"{r['secs']:.2f}s")
    with open(e.ledger, "ab") as f:
        f.write(b"{garbage line\n\xff\xfe\n")
    r = e.run("edit.json")
    check("F1h broken lines mixed into the ledger: the rest is still judged (denial kept)", kind(r) == "deny")
    e.close()

    e = Env("f2")
    e.two_rounds()
    w = e.edit()
    with open(e.state, encoding="utf-8") as f:
        s = json.load(f)
    s["files"]["c:\\broken\\entry.py"] = {"n": 1, "t": "not-a-number"}
    with open(e.state, "w", encoding="utf-8") as f:
        json.dump(s, f)
    d = e.edit()
    with open(e.state, encoding="utf-8") as f:
        after = json.load(f)
    check("F2 even if one state entry is broken this file is denied (count kept), and the broken entry is dropped",
          kind(w) == "warn" and kind(d) == "deny" and "c:\\broken\\entry.py" not in after["files"], f"{kind(w)} {kind(d)}")
    e.close()

    e = Env("f3")
    a, b = e.two_rounds()
    c = e.run("review_agent.json")
    d = e.run("review_codex.json")
    check("F3 review calls (red-team, deep review wrapper, Agent, subscription codex review) are not blocked: no output, exit 0, within 1 second",
          all(kind(x) == "pass" and fast(x) for x in (a, b, c, d)), " ".join(f"{kind(x)}/{x['secs']:.2f}" for x in (a, b, c, d)))
    e.close()


def r3_cases():
    import msvcrt
    fwd = lambda p: p.replace("\\", "/")

    e = Env("r3a")
    n0 = len(e.ledger_lines())
    e.shell(f"<#\nnode {NODE_REVIEW} --role deep --request '{e.req}' --targets x\n#>\nGet-Date")
    e.shell(f"cat <<'EOF'\nnode {fwd(NODE_REVIEW)} --request '{fwd(e.req)}'\nEOF\necho done", tool="Bash")
    e.shell(f"cat <<-END\n\tnode {fwd(NODE_REVIEW)} --request '{fwd(e.req)}'\n\tEND\n", tool="Bash")
    n1 = len(e.ledger_lines())
    e.shell(f"<# e.g.: node … #> node {NODE_REVIEW} --role deep --request '{e.req}'")
    e.shell(f"cat <<'EOF' > x.txt\nbody\nEOF\nnode {fwd(NODE_REVIEW)} --request '{fwd(e.req2)}'", tool="Bash")
    rows = e.ledger_lines()
    # Markers inside comments and heredocs also produce a diagnostic.
    check("R3a block comment and Bash heredoc: all marker-bearing calls are unlisted",
          n0 == 0 and n1 == 3 and len(rows) == 5 and all(st(r) == ("unlisted", None) for r in rows),
          f"{n0}->{n1} {[(st(r), r.get('form_note')) for r in rows]}")
    e.shell(f"Get-Content -Tail 1 '{e.req}' | {CODEX_CMD}")
    r1 = e.last()
    e.shell(f"Get-Content -TotalCount 1 '{e.req}' | {CODEX_CMD}")
    r2 = e.last()
    e.shell(f"cat -n '{fwd(e.req)}' | {CODEX_CMD}", tool="Bash")
    r3 = e.last()
    e.shell(f"Get-Content -Raw -Encoding utf8 -LiteralPath '{e.req}' | {CODEX_CMD}")
    r4 = e.last()
    check("R3b read options that change the content (-Tail, -TotalCount, Bash cat -n): unlisted · -Raw -Encoding -LiteralPath: ok",
          [st(r)[0] for r in (r1, r2, r3)] == ["unlisted"] * 3 and st(r4) == ("ok", "work/r1"),
          f"{st(r1)} {st(r2)} {st(r3)} {st(r4)}")
    e.close()

    e = Env("r3c")
    e.review(e.hreq("/r1", [e.target]))
    e.review(e.hreq("/r2", [e.target]))
    rows = e.ledger_lines()
    a, b = e.edit(), e.edit()
    nt = e.make("reviews\\nt.md", "review-round: work/r2\nreview-target: src\\x.py\n\n")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{{}}' -Root '{e.repo}' -Effort high"
    pairs = []
    for req in (nt, e.hreq("work/r1", [])):
        start = len(e.ledger_lines())
        e.shell(f"{api.format(e.req)}; {api.format(req)}")
        pairs.append([(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]])
    separate = []
    for req in (e.req, nt):
        e.shell(api.format(req))
        separate.append(st(e.last()))
    check("R3c empty work in the round (/r1, /r2): bad_round, edit passes · two reviews in one call: unlisted · "
          "separate calls give ok or an unlisted shell diagnostic",
          [st(r)[0] for r in rows] == ["bad_round"] * 2 and [kind(x) for x in (a, b)] == ["pass", "pass"]
          and pairs == [[(("unlisted", None), "unlisted")]] * 2
          and separate == [("ok", "work/r1"), ("unlisted", None)],
          f"{[st(r) for r in rows]} {kind(a)} {kind(b)} {pairs} {separate}")
    e.close()

    e = Env("r3d", fake_home=True)
    e.shell(f"node --require ./x.js {NODE_REVIEW} --role deep --request '{e.req}'")
    r1 = e.last()
    e.shell(f'node "{NODE_REVIEW}" --role deep --request "{e.req}"', tool="Bash")
    r2 = e.last()
    e.agent(f"Read the request file ({e.req2}) and review it.")
    r3 = e.last()
    rel = os.path.relpath(e.req, e.home)
    e.shell(f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements \"$env:USERPROFILE\\{rel}\" -Root '{e.repo}' -Effort high")
    r4 = e.last()
    paren = e.make("reviews\\req (1).md", header("work/p", [e.target]))
    e.agent(f"Read the request file {paren} and review it.")
    r5 = e.last()
    unc = "\\\\localhost\\" + e.req[0].lower() + "$" + e.req[2:]
    unc_ok = os.path.isfile(unc)
    if unc_ok:
        e.agent(f"Read the request file {unc} and review it.")
        r6 = st(e.last())
    else:
        # If administrative shares cannot be used on this PC, the UNC part is skipped. It is not counted as a pass and is left as a SKIP line.
        r6 = ("ok", "work/r1")
        skip("R3d UNC request file path", f"cannot open {unc}")
    # Allowed-form version: a node option before the script (--require) and Bash shells are unlisted.
    check("R3d script after the value of node --require, Bash double-quoted form: unlisted · request file path in parentheses, "
          "quoted $env:USERPROFILE in a shell request path: unlisted · UNC and parenthesised Agent paths: ok",
          [st(r) for r in (r1, r2, r3, r4, r5)] == [("unlisted", None), ("unlisted", None), ("ok", "work/r2"),
                                                                      ("unlisted", None), ("ok", "work/p")] and r6 == ("ok", "work/r1"),
          f"{[st(r) for r in (r1, r2, r3, r4, r5)]} unc={'checked' if unc_ok else 'SKIP'}:{r6}")
    e.close()

    e = Env("r3e")
    tl = f"review-target: {e.target}\n"
    body = "review-round: big/r1\n"
    while len((body + tl).encode()) <= 65536:
        body += tl
    body = body[:-1] + " " * (65536 - len(body.encode())) + "\n"
    big = e.make("reviews\\big.md", None, raw=(body + "review-round: big/r2\n\n# body\n").encode())
    e.review(big, how="shell")
    r1 = e.last()
    tail = e.make("reviews\\badbody.md", None, raw=header("w/a", [e.target]).encode() + b"\xff\xfe junk\n")
    e.review(tail, how="shell")
    r2 = e.last()
    mid = e.make("reviews\\badmid.md", None, raw=f"review-round: w/a\nreview-target: {e.target}\n".encode() + b"\xff\n\nbody\n")
    e.review(mid, how="shell")
    r3 = e.last()
    check("R3e 64KB boundary is the newline of a header line and another round follows: unlisted · broken byte in the body after the header ended: ok · "
          "broken byte in a shell header: unlisted",
          len(body.encode()) == 65536 and st(r1)[0] == "unlisted" and st(r2) == ("ok", "w/a") and st(r3)[0] == "unlisted",
          f"{st(r1)} {st(r2)} {st(r3)}")
    e.close()

    e = Env("r3f")
    e.rounds(e.target, ("a/r1", "a/r2"))
    w = e.edit()
    e.rounds(e.target, ("b/r1",))
    w2, d = e.edit(), e.edit()
    check("R3f new round of another work (b/r1) after a notice: notice again → denial", [kind(x) for x in (w, w2, d)] == ["warn", "warn", "deny"],
          " ".join(kind(x) for x in (w, w2, d)))
    e.close()

    res = []
    for name, text, expect in (("r3g1", "- **새target.py bundle** — second round", "warn"),  # Hangul kept on purpose: the hook treats a letter before the name as a longer name and a Korean particle after it as a boundary
                               ("r3g2", "- target.py를 left as a bundle", "pass"),
                               ("r3g3", "- 「target.py」 bundle", "pass")):
        e = Env(name)
        e.two_rounds()
        e.make(f"open-items-{YEAR_MONTH}.md", f"# Open list\n\n## Open items\n\n{text}\n\n## Closed items\n")
        res.append((kind(e.edit()), expect))
        e.close()
    check("R3g repo list with only another file that has Hangul attached before the name (새target.py): notice · a particle after it (target.py를) or corner quotes: pass",
          all(k == x for k, x in res), str(res))

    e = Env("r3h")
    e.two_rounds()
    w = e.edit()
    s = json.load(open(e.state, encoding="utf-8"))
    for v in s["files"].values():
        v["rounds"] = 5
    with open(e.state, "w", encoding="utf-8") as f:
        json.dump(s, f)
    a, b = e.edit(), e.edit()
    check("R3h if rounds of a state entry is not a list, only that entry is dropped, then notice again → denial",
          [kind(x) for x in (w, a, b)] == ["warn", "warn", "deny"], " ".join(kind(x) for x in (w, a, b)))
    e.close()

    e = Env("r3i")
    e.review(e.hreq("work/r1", [e.target]))
    with open(e.ledger, "ab") as f:
        f.write(b'{"v": 2, "t": 1')
    e.review(e.hreq("work/r2", [e.target]))
    a = e.edit()
    check("R3i the next round survives even if the ledger ends with half a line: notice", kind(a) == "warn"
          and st(e.last()) == ("ok", "work/r2"), f"{kind(a)} {st(e.last())}")
    e.close()

    e = Env("r3j")
    os.makedirs(os.path.dirname(e.ledger), exist_ok=True)
    old = (json.dumps({"v": 2, "t": 1.0, "round_key": "old/x", "round_key_status": "ok", "targets": ["c:\\old\\x.py"]}) + "\n").encode()
    with open(e.ledger, "wb") as f:
        f.write(old * (65 * 1024 * 1024 // len(old) + 10))
    # Flaky-test fix: opening a 65MB ledger for the first time could miss the 0.68 s deadline, so the ledger was not written. Only the first review, which calls the rewrite,
    # runs with the deadline off (reviews and edits after the rewrite run as usual).
    hook_mode(e, "ledger", e.payload("Agent", {"subagent_type": "deep-reviewer",
                                               "prompt": f"Read the request file {e.hreq('work/r1', [e.target])} and review it."}), NO_DEADLINE)
    e.rounds(e.target, ("work/r2",))
    size = os.path.getsize(e.ledger)
    a = e.edit()
    check("R3j even if the ledger exceeds 64MB, the next review rewrites it from its tail so it shrinks, and two rounds within 7 days give a notice",
          size < 5 * 1024 * 1024 and kind(a) == "warn", f"{size} {kind(a)}")
    e.close()

    e = Env("r3k")
    part = e.make("reviews\\part.md", f"review-round: w/a\nreview-target: {e.target}\nreview-target: src\\x.py\n\n")
    p = e.review(part, how="shell")
    row = e.last()
    c = e.shell(f"if ($true) {{ & '{PS_REVIEW}' -Requirements '{e.req}' }}")
    full = e.review(e.req, how="shell")
    bare = e.review(e.make("reviews\\bare.md", "# Request\n"), how="shell")
    check("R3k some targets rejected: counted as ok and the number of rejected lines is noticed · the shell notices point to the forms table · "
          "header with all targets accepted: no output",
          st(row) == ("ok", "w/a") and kind(p) == "warn" and "not accepted: 1" in text_of(p)
          and kind(c) == "warn" and "Header form" not in text_of(c) and "Counted forms table" in text_of(bare) and kind(full) == "pass",
          f"{st(row)} {kind(p)} | {text_of(c)[-40:]} | {kind(full)}")
    e.close()

    race = race_edit  # run during() after seeing that the child started waiting for the lock (lock_busy) (replaces a fixed 0.3 s wait)

    e = Env("r3l")
    e.two_rounds()
    w = e.edit()
    row = {"v": 2, "t": round(time.time(), 3), "round_key": "work/r3", "round_key_status": "ok", "targets": [nk(e.target)]}

    def add_round():
        with open(e.ledger, "ab") as f:
            f.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
    a = race(e, add_round)
    b = e.edit()
    ev = e.log_events()
    # Flaky-test fix: also check that the child read the ledger (two rounds) before the lock and waited (lock_busy), and that it took the lock.
    check("R3l a new round is appended while waiting for the lock: that edit gets a notice for the new round, the next is denied (the state is not overwritten with the old round)",
          [kind(w), a, kind(b)] == ["warn", "warn", "deny"] and "lock_busy" in ev and "state_lock_failed" not in ev,
          f"{kind(w)} {a} {kind(b)} {ev}")
    e.close()

    e = Env("r3m")
    e.two_rounds()
    w = e.edit()
    a = race(e, lambda: e.bundle("fake.md", f"{e.repo}\n- open-bundle: {e.target}\n"))
    ev = e.log_events()
    # pass can also come from a lock failure. Check that it passed because the bundle lists were re-read after taking the lock (bundle_ok).
    check("R3m an open-bundle line appears while waiting for the lock: re-read after the lock and pass (bundle_ok)",
          [kind(w), a] == ["warn", "pass"] and "lock_busy" in ev and "bundle_ok" in ev and "state_lock_failed" not in ev,
          f"{kind(w)} {a} {ev}")
    e.close()


def wait_busy(e, limit=5.0):
    # Wait until the child hook logs lock_busy (it has read the ledger and bundles before the lock and started waiting for it). Returns the time it was seen.
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            with open(e.log, "rb") as f:
                if b"lock_busy" in f.read():
                    return time.time()
        except OSError:
            pass
        time.sleep(0.005)
    return None


def race_edit(e, during, after_busy=0.0):
    # Start an edit while holding the state lock, and after seeing that the child started waiting for the lock (lock_busy), wait after_busy more seconds,
    # run during(), then release. With a fixed wait, a late child would read data that had already changed and the race would not be tested.
    # The child's lock wait cap is 0.55 s from its own start, so keep after_busy within 0.25 s. Returns: the output shape.
    import msvcrt
    lock = e.state + ".lock"
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        p = subprocess.Popen([PY, "-I", "-B", HOOK, "check"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=e.env)
        p.stdin.write(e.payload("Edit", {"file_path": e.target, "old_string": "x", "new_string": "y"}))
        p.stdin.close()
        if wait_busy(e) is not None and after_busy:
            time.sleep(after_busy)
        during()
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)
    p.wait(timeout=20)
    raw = p.stdout.read().decode("utf-8", "replace").strip()
    return kind({"code": p.returncode, "out": json.loads(raw) if raw else None})


def ledger_row(round_key, targets, t):
    return {"v": 2, "t": t, "round_key": round_key, "round_key_status": "ok", "targets": targets}


def write_ledger(e, rows, mode="w"):
    os.makedirs(os.path.dirname(e.ledger), exist_ok=True)
    with open(e.ledger, mode, encoding="utf-8", newline="\n") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


# ---------- Allowed forms ----------
# The forms that must be ok are the command string forms actually used.

def form_cases():
    e = Env("form", fake_home=True)
    d = os.path.dirname(e.req)
    out = os.path.join(d, "reviewer-out.txt")
    e.make("reviews\\reviewer-prompt.txt", header("work/r1", [e.target], "# Request\n\nYou are a red-team reviewer.\n\n===== FILE: x =====\n"))
    codex = ("codex exec --model gpt-6.2-reviewer -c model_reasoning_effort=high --sandbox read-only --skip-git-repo-check "
             "--cd C:\\work -")
    rel = os.path.relpath(e.req, e.home)
    # The third value is the kind expected when the form is counted.
    goods = [
        ("api, array literal, EXIT statement after it",
         f"& {PS_REVIEW} -Files @('{e.target}','{e.ref}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high; "
         "\"EXIT=$LASTEXITCODE\"", "red"),
        ("api, $f variable, double quotes, 2>&1 | Select-Object",
         f"$f = @(\"{e.target}\",\"{e.ref}\"); & {PS_REVIEW} -Files $f -Requirements \"{e.req}\" -Root \"{e.repo}\" "
         "-Effort xhigh 2>&1 | Select-Object -Last 8; \"EXIT=$LASTEXITCODE\"", "red"),
        ("api, request file with $r prefix and -Root $r",
         f"$r='{e.repo}'; $files=@(\"$r\\src\\target.py\",\"$r\\src\\ref.md\"); & {PS_REVIEW} -Files $files "
         "-Requirements \"$r\\reviews\\request.md\" -Root $r -Effort high; \"exit=$LASTEXITCODE\"", "red"),
        ("api: $f array, -Root C:\\work, 2>&1 | Select-Object -Last 4",
         f"$f = @('{e.target}','{e.ref}'); & {PS_REVIEW} -Files $f -Requirements '{e.req}' -Root 'C:\\work' "
         "-Effort high 2>&1 | Select-Object -Last 4", "red"),
        ("api bare path (no &), -OutRoot",
         f"{PS_REVIEW} -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort low -OutRoot '{d}'", "red"),
        ("api, array assignment split by newlines without commas",
         f"$f = @(\n  '{e.target}'\n  '{e.ref}'\n)\n& {PS_REVIEW} -Files $f -Requirements '{e.req}' -Root '{e.repo}' -Effort max",
         "red"),
        ("headless, single quotes, 2>&1 | Select-Object",
         f"node {NODE_REVIEW} --role deep --root '{e.repo}' --request '{e.req}' --targets '{e.tgt}' --effort medium 2>&1 | "
         "Select-Object -Last 15; \"EXIT=$LASTEXITCODE\"", "deep"),
        ("headless, 2>$null | Select-Object",
         f"node {NODE_REVIEW} --role deep --root \"{e.repo}\" --request \"{e.req}\" --targets \"{e.tgt}\" --effort xhigh 2>$null | "
         "Select-Object -Last 1; \"EXIT=$LASTEXITCODE\"", "deep"),
        ("headless red, | Tee-Object", f"node {NODE_REVIEW} --role red --request '{e.req}' --targets '{e.tgt}' | Tee-Object -FilePath '{out}'",
         "red"),
        ("headless, $sp prefix, > file",
         f"$sp='{d}'; node {NODE_REVIEW} --role deep --root \"$sp\" --request \"$sp\\request.md\" "
         "--targets \"$sp\\targets-r2.txt\" > \"$sp\\deep.out.txt\"; \"exit=$LASTEXITCODE\"", "deep"),
        ("headless --no-opus-retry --call-timeout-min --max-usd, 2> file",
         f"node {NODE_REVIEW} --role red --request '{e.req}' --targets '{e.tgt}' --no-opus-retry --call-timeout-min 30 --max-usd 2 "
         f"2> '{out}.err'", "red"),
        ("relative-path entry point and request file (against the working folder)",
         "node tools/run-review.mjs --role deep --request reviews\\request.md --targets reviews\\targets-r2.txt", "deep"),
        ("reviewer, Get-Content -Raw -Encoding utf8 | codex … - > file 2>&1",
         f"$env:CODEX_HOME='C:\\codex-home'; Get-Content '{e.req}' -Raw -Encoding utf8 | {codex} > \"{out}\" 2>&1; "
         "\"EXIT=$LASTEXITCODE\"", "red"),
        ("reviewer: xhigh, > single-quoted file 2>&1",
         f"$env:CODEX_HOME='C:\\codex-home'; Get-Content '{e.req}' -Raw -Encoding utf8 | codex exec --model "
         "gpt-6.2-reviewer -c model_reasoning_effort=xhigh --sandbox read-only --skip-git-repo-check --cd C:\\work - "
         f"> '{out}' 2>&1", "red"),
        ("reviewer, prompt file made by an earlier command (header on line 1), $d prefix",
         f"$d='{d}'; $env:CODEX_HOME='C:\\codex-home'; Get-Content \"$d\\reviewer-prompt.txt\" -Raw -Encoding utf8 | "
         f"{codex} > \"$d\\reviewer-out.txt\" 2>&1; \"EXIT=$LASTEXITCODE\"", "red"),
        ("reviewer, | Out-File",
         f"$env:CODEX_HOME='C:\\x'; Get-Content -Raw -Encoding utf8 '{e.req}' | {codex} | Out-File -Encoding utf8 \"{out}\"; "
         "\"EXIT=$LASTEXITCODE\"", "red"),
        ("reviewer, codex exec resume",
         f"$env:CODEX_HOME='C:\\x'; Get-Content -Raw -Encoding utf8 '{e.req}' | codex exec resume 0199-abc --model gpt-6.2-reviewer "
         "-c model_reasoning_effort=high -c sandbox_mode=read-only --skip-git-repo-check -", "red"),
        ("reviewer, statements split by newlines", f"$env:CODEX_HOME='C:\\x'\nGet-Content -Raw '{e.req}' |\n  {codex}\n\"exit=$LASTEXITCODE\"", "red"),
        ("reviewer, gc alias, codex --search exec -m, | Out-Null", f"gc '{e.req}' -Raw | codex --search exec -m gpt-6.2-reviewer - | Out-Null",
         "red"),
        ("reviewer, -LiteralPath, -Encoding UTF8 in capitals", f"Get-Content -LiteralPath '{e.req}' -Encoding UTF8 -Raw | {codex}", "red"),
        ("api, request file starting with $HOME",
         f"& {PS_REVIEW} -Files @('{e.target}') -Requirements \"$HOME\\{rel}\" -Root '{e.repo}' -Effort medium", "red"),
    ]
    outside = {
        "api, request file with $r prefix and -Root $r",
        "api, array assignment split by newlines without commas",
        "headless, $sp prefix, > file",
        "reviewer, prompt file made by an earlier command (header on line 1), $d prefix",
        "reviewer, | Out-File",
        "reviewer, codex exec resume",
        "reviewer, statements split by newlines",
        "reviewer, gc alias, codex --search exec -m, | Out-Null",
        "reviewer, -LiteralPath, -Encoding UTF8 in capitals",
        "api, request file starting with $HOME",
    }
    res = []
    for name, cmd, _ in goods:
        start = len(e.ledger_lines())
        r = e.shell(cmd)
        rows = e.ledger_lines()[start:]
        res.append((name, kind(r), [st(row) for row in rows]))
    bad = [x for x in res if x[1:] != (("warn", [("unlisted", None)]) if x[0] in outside else ("pass", [("ok", "work/r1")]))]
    check("F-OK 11 accepted forms each count once, and 10 outside the fixed grammar each give one diagnostic",
          not bad and len(res) == len(goods) == 21 and "error" not in e.log_events(), str(bad))
    kinds = [r.get("kind") for r in e.ledger_lines() if st(r)[0] == "ok"]
    check("F-OK2 counted calls retain their reviewer kinds", kinds == [review_kind for name, _, review_kind in goods if name not in outside],
          str(kinds))
    e.close()

    e = Env("form-agent")
    agents = [
        ("deep-reviewer", f"review-round: work/r1\nreview-target: {e.target}\n\nPlease review. Put REVIEW_MAX_SEVERITY= on the last line."),
        ("deep-reviewer", f"Read the request file `{e.req}` and review it. Put REVIEW_MAX_SEVERITY= on the last line."),
        ("red-team", f"Read the request file {e.req} and look for failure scenarios."),
        ("security-reviewer", f"Read the request file ({e.req}) and review it."),
    ]
    res = []
    for sub, prompt in agents:
        n0 = len(e.ledger_lines())
        r = e.agent(prompt, sub)
        res.append((sub, kind(r), st(e.last()), len(e.ledger_lines()) - n0))
    n0 = len(e.ledger_lines())
    r = e.call("Task", {"subagent_type": "deep-reviewer", "prompt": f"Read the request file {e.req} and review it."}, mode="ledger")
    res.append(("Task", kind(r), st(e.last()), len(e.ledger_lines()) - n0))
    # Check that each call created exactly one new line (so that it does not pass on the same line left by the previous call).
    check("F-OK3 Agent(deep-reviewer, red-team, security-reviewer), Task, header at the very start of the prompt, absolute path of the request file: "
          "one ok line per call",
          all(k == "pass" and s == ("ok", "work/r1") and d == 1 for _, k, s, d in res) and "error" not in e.log_events(), str(res))
    e.close()

    # Form seen in practice: the prompt file is made inside the same command and sent. The hook would read the file before it is written.
    e = Env("form-session")
    d = os.path.dirname(e.req)
    e.make("reviews\\reviewer-prompt.txt", header("old/r9", [e.target]))  # stale prompt file left by the previous run
    session = (f"$d='{d}'; $p = (Get-Content \"$d\\request.md\" -Raw -Encoding utf8) + \"`n`nYou are a red-team reviewer.`n\"; "
               f"foreach($x in '{e.target}','{e.ref}'){{ $p += \"`n===== FILE: $x =====`n\" + (Get-Content $x -Raw -Encoding utf8) }}; "
               "[IO.File]::WriteAllText(\"$d\\reviewer-prompt.txt\",$p,[Text.UTF8Encoding]::new($false)); "
               "$env:CODEX_HOME='C:\\codex-home'; Get-Content \"$d\\reviewer-prompt.txt\" -Raw -Encoding utf8 | "
               "codex exec --model gpt-6.2-reviewer -c model_reasoning_effort=high --sandbox read-only --skip-git-repo-check "
               "--cd C:\\work - > \"$d\\reviewer-out.txt\" 2>&1; \"EXIT=$LASTEXITCODE\"")
    a = e.shell(session)
    ra = e.last()
    no_loop = (f"$d='{d}'; $p = (Get-Content \"$d\\request.md\" -Raw -Encoding utf8) + \"`n`nReview it.`n\"; "
               "[IO.File]::WriteAllText(\"$d\\reviewer-prompt.txt\",$p,[Text.UTF8Encoding]::new($false)); "
               f"Get-Content \"$d\\reviewer-prompt.txt\" -Raw -Encoding utf8 | {codex} > \"$d\\o.txt\" 2>&1")
    b = e.shell(no_loop)
    rb = e.last()
    deep = (f"$d='{d}'; [IO.File]::WriteAllText(\"$d\\deep-request.md\",([IO.File]::ReadAllText(\"$d\\request.md\")),$enc); "
            f"node {NODE_REVIEW} --role deep --root $d --request \"$d\\deep-request.md\" --targets \"$d\\targets-r2.txt\"")
    e.make("reviews\\deep-request.md", header("old/r9", [e.target]))
    c = e.shell(deep)
    rc = e.last()
    check("F-SESSION making and sending a prompt file in the same command (the foreach form seen in practice): unlisted · without foreach, "
          "Get-Content | codex after WriteAllText: unlisted · making the request file and running node in the same command: unlisted · the notice points to the forms table",
          [st(x) for x in (ra, rb, rc)] == [("unlisted", None)] * 3
          and [x.get("form_note") for x in (ra, rb, rc)] == ["unlisted"] * 3
          and all(kind(x) == "warn" and "Counted forms table" in text_of(x) for x in (a, b, c))
          ,
          f"{[(st(x), x.get('form_note')) for x in (ra, rb, rc)]} {text_of(b)[:120]}")
    e.close()

    e = Env("form-out")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    outs = [
        ("flow", f"exit 0; {api}"),
        ("assign", f"$out = node {NODE_REVIEW} --role deep --request '{e.req}' --targets '{e.tgt}'"),
        ("args", f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Effort high"),
        ("args", f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort huge"),
        ("args", f"node {NODE_REVIEW} --role deep --request '{e.req}'"),
        ("args", f"node {NODE_REVIEW} --role=deep --request '{e.req}' --targets '{e.tgt}'"),
        ("args", f"Get-Content -Raw '{e.req}' | codex exec --model gpt-6.2-reviewer --model gpt-6.2-worker -"),
        ("tail", f"{api} | ForEach-Object Trim"),
        ("position", f"Get-Date | {api}"),
        ("source", f"$p = 'x'; $p | {CODEX_CMD}"),
        ("redir", f"{api} > a.txt > b.txt"),
        ("andor", f"Get-Date && {api}"),
        ("comment", f"{api} # red-team"),
        ("subexpr", f"{api}; \"done $(Get-Date)\""),
        ("char", f"$d='{os.path.dirname(e.req)}'; [IO.File]::WriteAllText(\"$d\\targets-x.txt\",\"src/target.py`n\","
                f"[Text.UTF8Encoding]::new($false)); node {NODE_REVIEW} --role deep --root {e.tmp} --request \"$d\\request.md\" "
                "--targets \"$d\\targets-x.txt\" --effort high 2>&1 | Select-Object -Last 6; \"EXIT=$LASTEXITCODE\""),
        ("pre", f"$sp='{os.path.dirname(e.req)}'; Start-Sleep -Seconds 0; node {NODE_REVIEW} --role deep --root \"$sp\" "
                "--request \"$sp\\request.md\" --targets \"$sp\\targets-r2.txt\" > \"$sp\\deep.out.txt\""),
        ("flow", f"return; {api}"),
        ("flow", f"throw 'x'; {api}"),
        ("pre", f"$d = C:\\x; {api}"),  # a bare word on the right is a command execution
        ("pre", f"$global:x = 'a'; {api}"),
    ]
    res = []
    for why, cmd in outs:
        r = e.shell(cmd)
        res.append((why, e.last().get("form_note"), st(e.last()), kind(r)))
    bad = [x for x in res if x[1] != "unlisted" or x[2] != ("unlisted", None) or x[3] != "warn"]
    check(f"F-OUT {len(outs)} forms outside the list (after exit, right of an assignment, missing required argument, wrong effort, no --targets, --role=, two --model, "
          "trailing pipe ForEach-Object, middle of a pipe, variable pipe, two redirects, &&, comment, $( ) inside a string, earlier WriteAllText, earlier Start-Sleep, "
          "earlier return, throw, bare-word assignment, $global: assignment): unlisted + notice",
          not bad, json.dumps(bad, ensure_ascii=False)[:600])
    e.run("not_review.json")
    check("F-OUT2 not_review.json template (only reads the request file): no new line in the ledger", len(e.ledger_lines()) == len(outs),
          str(len(e.ledger_lines())))
    e.close()


# ---------- R4 cases ----------

def r4_cases():
    fwd = lambda p: p.replace("\\", "/")

    e = Env("r4a")
    e.shell(f"cat<<'EOF'\nnode {fwd(NODE_REVIEW)} --role deep --request '{fwd(e.req)}' --targets x\nEOF\necho done", tool="Bash")
    plain = e.make("reviews\\plain.md", "# Request\n")
    e.shell(f"{CODEX_CMD} < '{fwd(e.req2)}' < '{fwd(plain)}'", tool="Bash")
    e.shell(f"type '{fwd(e.req)}' | {CODEX_CMD}", tool="Bash")
    rows = e.ledger_lines()
    check("R4b body of a heredoc written adjacent (cat<<'EOF'), two Bash input redirects, Bash type pipe: no ok line",
          rows and not any(st(r)[0] == "ok" for r in rows), str([st(r) for r in rows]))
    e.close()

    e = Env("r4b")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{{}}' -Root '{e.repo}' -Effort high"
    two = e.make("reviews\\two.md", f"review-round: w/r1\nreview-round: w/r2\nreview-target: {e.target}\n")
    one = e.hreq("w/r1", [e.target])
    e.shell(f"{api.format(one)}; {api.format(two)}")
    rows = [(st(r), r.get("form_note")) for r in e.ledger_lines()]
    e.shell(api.format(two))
    check("R4c two reviews in one call give one unlisted diagnostic even when one header declares two rounds · "
          "the malformed shell header on its own also gives unlisted",
          rows == [(("unlisted", None), "unlisted")] and st(e.last()) == ("unlisted", None), f"{rows} {st(e.last())}")
    e.close()

    res = []
    for bad in (1.5, "1", True):
        e = Env("r4c")
        e.two_rounds()
        w = e.edit()
        s = json.load(open(e.state, encoding="utf-8"))
        for v in s["files"].values():
            v["n"] = bad
        with open(e.state, "w", encoding="utf-8") as f:
            json.dump(s, f)
        a, b = e.edit(), e.edit()
        res.append((repr(bad), kind(w), kind(a), kind(b)))
        e.close()
    check("R4d state n is 1.5, \"1\" or true: only that entry is dropped, then notice again → denial",
          all(x[1:] == ("warn", "warn", "deny") for x in res), str(res))

    e = Env("r4d")
    dup = e.make("reviews\\dup.md", f"review-round: w/a\nreview-round: w/a\nreview-target: {e.target}\n")
    gap = e.make("reviews\\gap1.md", f"review-round:\nreview-round: w/a\nreview-target: {e.target}\n")
    e.review(dup, how="shell")
    r1 = e.last()
    e.review(gap, how="shell")
    r2 = e.last()
    check("R4e two review-round lines in one shell request file: unlisted",
          st(r1)[0] == "unlisted" and st(r2)[0] == "unlisted", f"{st(r1)} {st(r2)}")
    e.close()

    e = Env("r4e")
    note = e.make("reviews\\notes.md", "review-rounding notes\nmemo\n")
    e.agent(f"Read the request file {e.req} and review it. See also {note}")
    r1 = e.last()
    other = e.hreq("work/r2", [e.target])
    filler = " ".join(f"C:\\nope{i}.md" for i in range(450))
    x = e.agent(f"Read the request file {e.req} and review it. {filler} and then {other}")
    r2 = e.last()
    check("R4f a reference file whose first line is 'review-rounding' is not a request file: ok · over the cap of 400 path candidates: too_many_paths + notice",
          st(r1) == ("ok", "work/r1") and st(r2)[0] == "too_many_paths" and "400" in text_of(x) and fast(x),
          f"{st(r1)} {st(r2)} {x['secs']:.2f}s")
    e.close()

    e = Env("r4f")
    raw = f"review-round: w/a\nreview-target: {e.target}\n# bo".encode("utf-8") + b"\xff" + "dy\n".encode("utf-8")
    e.review(e.make("reviews\\m3.md", None, raw=raw), how="shell")
    r1 = e.last()
    check("R4g broken byte inside the '# body' line right after the header (no blank line): ok", st(r1) == ("ok", "w/a"), str(st(r1)))
    e.close()

    e = Env("r4g")
    part = e.make("reviews\\part.md", f"review-round: w/a\nreview-target: {e.target}\nreview-target: src\\x.py\n\n")
    # Flaky-test fix: holding a real lock and waiting depended on the 0.1 s between giving up the lock (0.55 s) and the output deadline (0.68 s).
    # Make taking the lock fail at once and look only at the shape of the 'could not write' notice (the lock wait is tested by R3l and R3m).
    api = lambda req: f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{req}' -Root '{e.repo}' -Effort high"
    no_lock = "m.lock_acquire = lambda until=None: None\n"
    _, _, oa = hook_mode(e, "ledger", e.payload("PowerShell", {"command": api(part)}), no_lock)
    _, _, ob = hook_mode(e, "ledger", e.payload("PowerShell", {"command": api(e.req)}), no_lock)
    a, b = {"out": oa}, {"out": ob}
    fail_text = "could not be written"
    check("R4h ledger could not be written because of a lock failure: the 'could not be written' notice instead of the 'counted' notice (both the request file with some targets rejected and a normal request file) · 0 ledger lines",
          fail_text in text_of(a) and "was counted with the remaining targets" not in text_of(a) and fail_text in text_of(b) and not e.ledger_lines(),
          f"{text_of(a)[:80]} | {text_of(b)[:80]}")
    e.close()

    e = Env("r4h")
    t0 = time.time()
    write_ledger(e, [ledger_row("work/r1", [nk(e.target)], round(t0 - 7 * 86400 + 5, 3)),
                     ledger_row("work/r2", [nk(e.target)], round(t0, 3))])
    # Flaky-test fix: the old version relied on expiry after 0.35 s and the child start time. A later version turned the clock by the number of time.time() calls,
    # so a regression that reads the second time before the lock also passed. Now the clock is tied to the event 'after the lock is taken':
    # wrapping the hook's lock_acquire, time.time() gives a time 10 seconds later from after the real lock is taken. The time before the lock is now, so r1 and r2 are inside the window,
    # and only with the time taken after the lock is r1 outside the window. A mutated hook that reads the time before the lock sees two rounds, gives a notice, and fails.
    clock = ("_after = [False]\n_la = m.lock_acquire\n"
             "def _lock_then_late():\n    fd = _la()\n    if fd is not None:\n        _after[0] = True\n    return fd\n"
             "m.lock_acquire = _lock_then_late\n"
             "T.time = lambda: _base() + (10 if _after[0] else 0)\n")
    a, seen, _ = hook_mode(e, "check", edit_payload(e), clock)
    check("R4i after the first look outside the lock, an old round drops out of the 7-day window: seen again with the time after the lock, so it passes with no output (the clock is tied to taking the lock)",
          a == "pass" and seen == [["work/r1", "work/r2"], ["work/r2"]], f"{a} {seen}")
    e.close()

    e = Env("r4i")
    e.two_rounds()
    w = e.edit()
    p = e.bundle("fake.md", "")
    a = e.edit()
    old_t = time.time() - 3600
    os.utime(p, (old_t, old_t))
    b = e.edit()
    check("R4a a bundle list just emptied after a notice (being written): passes as the judgment is deferred · an old empty list: denial",
          [kind(x) for x in (w, a, b)] == ["warn", "pass", "deny"] and "bundle_unknown" in e.log_events(),
          " ".join(kind(x) for x in (w, a, b)))
    e.close()

    e = Env("r4j")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    bare_api = f"& {PS_REVIEW} -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    e.shell(f"$memo=@'\nit's\n{bare_api}\n'@; Get-Date")  # odd number of single quotes in the body: the old version counted the second line as a real call
    e.shell(f"Set-Content -Path x -Value:@'\nit's\n{bare_api}\n'@")
    e.shell(f"(@'\n{api}\n'@) | Out-Null; Get-Date")  # here-string inside parentheses: the word rules apply inside ( ) too
    rows = e.ledger_lines()
    # A marker inside each here-string produces one diagnostic line.
    check("R4j review inside a here-string body attached to a word (odd number of single quotes in the body): no ok line, unlisted · inside parentheses: unlisted",
          len(rows) == 3 and all(st(r) == ("unlisted", None) for r in rows)
          and [r.get("form_note") for r in rows] == ["unlisted", "unlisted", "unlisted"],
          str([(st(r), r.get("form_note")) for r in rows]))
    e.close()

    # Flaky-test fix: the old version rewrote the line from 6 days ago wholesale, so the name (reused after dropping out of the window) differed. After getting a notice with two rounds from 6.5 days ago,
    # append a new line with the same value (keeping the old line), and push the hook's clock forward a day so the old line becomes 7.5 days old.
    day = 86400
    res = []
    for gap, name in ((day - 20, "dropped"), (0, "kept")):
        e = Env("r4k")
        t0 = time.time()
        write_ledger(e, [ledger_row("work/r1", [nk(e.target)], round(t0 - 6.5 * day, 3)),
                         ledger_row("work/r2", [nk(e.target)], round(t0 - 6.5 * day + 60, 3))])
        w = e.edit()
        # dropped: the new line is right before (pushed) now, so it is more than 7 days from the old line. kept: the new line is 6.5 days from the old line (same round).
        write_ledger(e, [ledger_row("work/r1", [nk(e.target)], round(t0 + gap, 3)),
                         ledger_row("work/r2", [nk(e.target)], round(t0 + gap + 1, 3))], mode="a")
        shift = CLOCK_SHIFT.format(secs=day)
        later = [hook_mode(e, "check", edit_payload(e), shift)[0] for _ in range(2)]
        res.append((name, kind(w), later, len(e.ledger_lines())))
        e.close()
    check("R4k the same round values (work/r1, work/r2) are written again after being empty for more than 7 days (the old lines stay in the ledger): notice again as a new round → denial · "
          "the same values continued within 6.5 days: the same round, so denied at once",
          res == [("dropped", "warn", ["warn", "deny"], 4), ("kept", "warn", ["deny", "deny"], 4)], str(res))

    e = Env("r4l")
    e.review(e.hreq("w / r1", [e.target]))
    e.review(e.hreq("w/r2", [e.target]))
    a = e.edit()
    check("R4l blanks around / in a round value (`w / r1`) are the same work w: two rounds give a notice",
          kind(a) == "warn" and e.ledger_lines()[0].get("round_key") == "w/r1", f"{kind(a)} {e.ledger_lines()[0].get('round_key')}")
    e.close()

    e = Env("r4m")
    t0 = time.time()
    write_ledger(e, [ledger_row("work/r1", [nk(e.target)], round(t0 - 8 * 86400, 3)),
                     ledger_row("work/r2", [nk(e.target)], round(t0, 3))])
    a = e.edit()
    write_ledger(e, [ledger_row("work/r3", [nk(e.target)], round(t0, 3))], mode="a")
    b = e.edit()
    check("R4m one round of the target file is 8 days old: passes as one round · a further round within 7 days gives a notice",
          [kind(x) for x in (a, b)] == ["pass", "warn"] and "error" not in e.log_events(), " ".join(kind(x) for x in (a, b)))
    e.close()

    e = Env("r4n")
    e.two_rounds()
    a, b = e.run("write_new.json"), e.run("write_new.json")
    check("R4n Write template (write_new.json): notice → denial", [kind(x) for x in (a, b)] == ["warn", "deny"],
          " ".join(kind(x) for x in (a, b)))
    e.close()

    e = Env("r4o")
    os.makedirs(os.path.dirname(e.ledger), exist_ok=True)
    old = (json.dumps({"v": 2, "t": 1.0, "round_key": "old/x", "round_key_status": "ok", "targets": ["c:\\old\\x.py"]}) + "\n").encode()
    with open(e.ledger, "wb") as f:
        f.write(old * (65 * 1024 * 1024 // len(old) + 10))
    write_ledger(e, [ledger_row("work/r1", [nk(e.target)], round(time.time(), 3))], mode="a")
    # Flaky-test fix: as in R3j, only the review that calls the rewrite runs with the 0.68 s deadline off.
    hook_mode(e, "ledger", e.payload("Agent", {"subagent_type": "deep-reviewer",
                                               "prompt": f"Read the request file {e.hreq('work/r2', [e.target])} and review it."}), NO_DEADLINE)
    size = os.path.getsize(e.ledger)
    a = e.edit()
    check("R4o r1 within 7 days at the end of a 64MB ledger + one r2 after the rewrite: it shrinks and a notice comes (the recent lines at the end are kept)",
          size < 5 * 1024 * 1024 and kind(a) == "warn", f"{size} {kind(a)}")
    e.close()


# ---------- R5 cases ----------

def hook_func(e, code, *args):
    # Load the hook file as a module (with the environment variables of that Env) and run code. For reproducing at the level of one function, where times or file boundaries must be hit exactly.
    # Inside code, the hook module is m and the argument is A (a list). The last line of the output is JSON.
    prog = ("import importlib.util, json, os, sys, time\n"
            "spec = importlib.util.spec_from_file_location('frg', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(m)\nA = sys.argv[2:]\n" + code)
    p = subprocess.run([PY, "-I", "-B", "-c", prog, HOOK] + list(args), capture_output=True, env=e.env, timeout=120)
    lines = p.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        return json.loads(lines[-1])
    except Exception:
        return {"error": p.stderr.decode("utf-8", "replace")[-300:]}


# The prelude used by hook_mode: reads the config (instead of main), collects the output, and records the rounds of the work 'work' that rounds_for saw.
_HOOK_PRE = ("m.load_config()\nimport time as T\n_base = T.time\nouts = []\nm.emit = outs.append\nseen = []\n_rf = m.rounds_for\n"
             "def _wrap(key, now):\n    w = _rf(key, now)\n    seen.append(sorted(w.get('work', {})))\n    return w\n"
             "m.rounds_for = _wrap\n")
CLOCK_SHIFT = "T.time = lambda: _base() + float({secs})\n"  # push the hook's time.time forward by secs seconds
NO_DEADLINE = "m.elapsed = lambda: 0.0\n"                  # turn off the 0.68 s deadline (regardless of the time of first opening a large file)


def hook_mode(e, mode, payload, setup=""):
    # Load the hook as a module and run one check or ledger. setup is code put in front of it (time, deadline, lock replacement). Purpose:
    # to run deterministically the cases that used to depend on time or on lock waits. Returns: (output shape, lists of the rounds that rounds_for saw).
    code = _HOOK_PRE + setup + f"m.{mode}(json.loads(A[0]))\n" + \
        "print(json.dumps({'out': outs[-1] if outs else None, 'seen': seen}))\n"  # ASCII only (the child's stdout may be cp949)
    res = hook_func(e, code, payload.decode("utf-8"))
    if "error" in res:
        return "error:" + res["error"][-120:], None, None
    return kind({"code": 0, "out": res.get("out")}), res.get("seen"), res.get("out")


def edit_payload(e, path=None):
    return e.payload("Edit", {"file_path": path or e.target, "old_string": "x", "new_string": "y"})


def r5_cases():
    import msvcrt

    e = Env("r5a")
    e.review(e.req)  # the real review is only work/r1
    other = e.hreq("other/r1", [e.ref])
    node = f"node {NODE_REVIEW} --role deep --request $p --targets '{e.tgt}'"
    e.shell(f"$p='{e.req2}'; Set-Variable p '{other}'; {node}")
    r1 = e.last()
    e.shell(f"$p='{e.req2}'; $p='{other}'; {node}")
    r2 = e.last()
    e.shell(f"& Set-Location '{e.other}'; node {NODE_REVIEW} --role deep --request reviews\\request-r2.md --targets x", cwd=e.repo)
    r3 = e.last()
    a = e.edit()
    e.shell(f"$r ='{e.repo}'; & {PS_REVIEW} -Files @('{e.target}') -Requirements \"$r\\reviews\\request-r2.md\" -Root $r -Effort high")
    r4 = e.last()
    check("R5a request variable assignments and Set-Location before the review: unlisted · edit passes · "
          "interpolating an earlier assignment: unlisted",
          [(st(r), r.get("form_note")) for r in (r1, r2, r3)] == [(("unlisted", None), "unlisted")] * 3
          and kind(a) == "pass" and (st(r4), r4.get("form_note")) == (("unlisted", None), "unlisted"),
          f"{[(st(r), r.get('form_note')) for r in (r1, r2, r3, r4)]} {kind(a)}")
    e.close()

    e = Env("r5b")
    old = e.hreq("work/r2", [e.target])
    rel = os.path.relpath(old, e.repo)
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{{}}' -Root '{e.repo}' -Effort high"
    nd = f"node {NODE_REVIEW} --role deep --request '{old}' --targets '{e.tgt}'"
    cmds = [f"Set-Content {rel} 'x'; {api.format(old)}", f"{nd} > '{old}'", f"{nd} | Tee-Object -FilePath '{old}'",
            f"Get-Content '{old}' -Raw | {CODEX_CMD} | Out-File {rel}"]
    got = []
    for c in cmds:
        e.shell(c)
        got.append((st(e.last()), e.last().get("form_note")))
    start = len(e.ledger_lines())
    e.shell(f"{api.format(e.req)} > '{old}'; {nd}")
    cross = [(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]]
    e.shell(f"{nd} > '{old}.out.txt' 2>&1")
    fine = st(e.last())
    check("R5b an earlier statement writes the request file by a relative path: unlisted · a redirect, Tee-Object or Out-File (relative path) destination is that request file: "
          "unlisted · two reviews in one input: unlisted · redirect to another file: ok",
          got == [(("unlisted", None), "unlisted")] + [(("unlisted", None), "unlisted")] * 3
          and cross == [(("unlisted", None), "unlisted")] and fine == ("ok", "work/r2"),
          f"{got} {cross} {fine}")
    e.close()

    e = Env("r5c")
    br = e.make("reviews\\req[1].md", header("work/r2", [e.target]))
    e.make("reviews\\req1.md", header("other/x", [e.ref]))
    res = []
    for c in (f"Get-Content -Path '{br}' -Raw | {CODEX_CMD}", f"Get-Content '{br}' -Raw | {CODEX_CMD}",
              f"Get-Content '{e.req}' -Raw -Encoding Unicode | {CODEX_CMD}", f"Get-Content '{e.req}' -Raw -Tail 1 | {CODEX_CMD}",
              f"Get-Content -LiteralPath '{br}' -Raw -Encoding utf8 | {CODEX_CMD}", f"Get-Content '{e.req}' -Raw -Encoding UTF8 | {CODEX_CMD}"):
        e.shell(c)
        res.append((st(e.last()), e.last().get("form_note")))
    check("R5c Get-Content -Path, [ ] (wildcard) in a positional path, -Encoding Unicode, -Tail and [ ] with -LiteralPath: unlisted · -Encoding UTF8: ok",
          res == [(("unlisted", None), "unlisted")] * 5 + [(("ok", "work/r1"), None)], str(res))
    e.close()

    e = Env("r5d")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    # Narrowed forms: a parenthesis other than a literal array is refused where it stands (group), before the statement is matched.
    cmds = [("group", f"$(exit 0); {api}")]
    cmds += [("args", f"Get-Content -Raw '{e.req}' | codex exec {h} --model gpt-6.2-reviewer -") for h in ("--help", "-h", "--version", "-V")]
    cmds += [("group", f"node {NODE_REVIEW} --role deep --request '{e.req}' --targets '{e.tgt}' --effort $(exit 0)"),
             ("group", f"& '{PS_REVIEW}' -Files (Get-ChildItem x) -Requirements '{e.req}' -Root '{e.repo}' -Effort high")]
    res = []
    for why, c in cmds:
        e.shell(c)
        res.append((why, e.last().get("form_note"), st(e.last())))
    e.shell(api)
    fine = st(e.last())
    check("R5d earlier statement $(exit 0): unlisted · codex --help, -h, --version, -V: unlisted · $( ) or a parenthesis expression in an argument: unlisted · "
          "literal array -Files @('…'): ok",
          all(n == "unlisted" and s == ("unlisted", None) for w, n, s in res) and fine == ("ok", "work/r1"), f"{res} {fine}")
    e.close()

    e = Env("r5e")
    lf = "$f = @(\n" + "".join(f"  '{e.target}'\n" for _ in range(12)) + "  $x\n)\nGet-Date"
    crlf = "$f = @(\r\n" + "".join(f"    '{e.target}'\r\n" for _ in range(9)) + "    $x\r\n)\r\nGet-Date"
    slow = [e.shell(c) for c in (lf, crlf)]
    api = f"& {PS_REVIEW} -Files $f -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    big_comma = "$f = @(" + ",".join(f"'{e.target}'" for _ in range(3000)) + "); " + api
    big_lines = "$f = @(\n" + "".join(f"  \"{e.target}\"\r\n" for _ in range(3000)) + ")\n" + api
    big_word = f"& {PS_REVIEW} -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high; Write-Output {'a' * 100000}"  # $f is not assigned in this command
    big_text = "if (1) { } codex " + "exec " * 6000
    fast_rows = []
    for c in (big_comma, big_lines, big_word):
        start = len(e.ledger_lines())
        r = e.shell(c)
        fast_rows.append((round(r["secs"], 2), kind(r), [st(row) for row in e.ledger_lines()[start:]]))
    t = e.shell(big_text)
    secs = [round(r["secs"], 2) for r in slow]
    check("R5e variable item at the end of a newline-separated array (LF with 2 blanks x 12, CRLF with 4 blanks x 9): exit 0 within 0.8 s, no ledger · arrays of 3000 items: one-line comma array counts and CRLF array is diagnostic · "
          "statement with a word of 100,000 characters: ok within 0.8 s · codex exec 6000 times in text outside the list: within 0.8 s",
          all(r["code"] == 0 and r["secs"] < 0.8 for r in slow) and len(fast_rows) == 3
          and all(t < 0.8 for t, _, _ in fast_rows)
          and [(k, rows) for _, k, rows in fast_rows] == [("pass", [("ok", "work/r1")]), ("warn", [("unlisted", None)]), ("pass", [("ok", "work/r1")])]
          and t["code"] == 0 and t["secs"] < 0.8 and len(e.ledger_lines()) == 3,
          f"slow={secs} big={fast_rows} text={t['secs']:.2f}s rows={len(e.ledger_lines())}")
    e.close()

    e = Env("r5f")
    t0 = time.time()
    write_ledger(e, [ledger_row("work/r1", [nk(e.target)], round(t0 - 6.5 * 86400, 3)),
                     ledger_row("work/r1", [nk(e.target)], round(t0 - 3600, 3)),
                     ledger_row("work/r2", [nk(e.target)], round(t0 - 3600, 3))])
    w = e.edit()
    # Flaky-test fix: the old version waited for a line to drop out while the hook slept 0.8 s, and it passed even when it ran before the drop. Push the hook's clock forward a day
    # so that the work/r1 line from 6.5 days ago becomes 7.5 days old (outside the window) (work/r1 stays inside the window with a line from 1 hour ago).
    shift = CLOCK_SHIFT.format(secs=86400)
    probe = hook_func(e, f"print(json.dumps(m.rounds_for(A[0], time.time() + 86400)))\n", nk(e.target))
    kept = probe.get("work", {}).get("work/r1") == round(t0 - 6.5 * 86400, 3)  # the start time is the old line that is now outside the window (a continued line)
    d1, d2 = (hook_mode(e, "check", edit_payload(e), shift)[0] for _ in range(2))
    check("R5f one old line of the same round drops out of the 7-day window (the rounds stay {r1, r2}): notice → denial → denial",
          [kind(w), d1, d2] == ["warn", "deny", "deny"] and kept, f"{kind(w)} {d1} {d2} {probe}")
    e.close()

    e = Env("r5g")
    spaced = e.make("reviews\\spaced.md", "review-round" + " " * 54 + f": work/r2\nreview-target: {e.target}\n\n# Request\n")
    e.agent(f'Read the request file "{spaced}" and review it.')
    r1 = e.last()
    e.agent(f'Read the request files "{e.req}" and "{spaced}" and review them.')
    r2 = e.last()
    fd = os.open(spaced, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, os.path.getsize(spaced))
        e.agent(f'Read the request files "{e.req}" and "{spaced}" and review them.')
        r3 = e.last()
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, os.path.getsize(spaced))
    finally:
        os.close(fd)
    check("R5g one header with 54 blanks before the colon: ok · together with another request file: multiple_requests · if the file is locked and cannot be read: read_error",
          st(r1) == ("ok", "work/r2") and st(r2)[0] == "multiple_requests" and st(r3)[0] == "read_error",
          f"{st(r1)} {st(r2)} {st(r3)}")
    e.close()

    e = Env("r5h")
    nd = f"{NODE_REVIEW} --role deep --request '{e.req}' --targets '{e.tgt}'"
    nd2 = f"{NODE_REVIEW} --role deep --request {e.req} --targets {e.tgt}"
    cmds = [("hidden", f"pwsh -Command \"node {nd}\""),
            ("hidden", f"powershell -Command \"& '{PS_REVIEW}' -Files x -Requirements '{e.req}' -Root x -Effort high\""),
            ("group", f"( node {nd} )"),  # narrowed forms: the ( is refused first
            ("hidden", f". '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"),
            ("hidden", f"Start-Process node -ArgumentList \"{nd2}\" -Wait"),
            ("hidden", f"cmd /c \"node {nd2}\""),
            ("tick", f"node {NODE_REVIEW} `\n --role deep --request '{e.req}' --targets '{e.tgt}'; if ($x) {{ 1 }}")]
    res = []
    for why, c in cmds:
        n0 = len(e.ledger_lines())
        r = e.shell(c)
        rows = e.ledger_lines()[n0:]
        res.append((why, [(st(x), x.get("form_note")) for x in rows], kind(r), "Counted forms table" in text_of(r)))
    check("R5h entry point text outside the command position (pwsh -Command, powershell -Command, dot sourcing, Start-Process, cmd /c: hidden; inside parentheses: group), "
          "a backtick line continuation (refused at the backtick, before the block after it is reached): one unlisted diagnostic line + forms-table notice",
          all(rows == [(("unlisted", None), "unlisted")] and k == "warn" and h for why, rows, k, h in res), str(res)[:600])
    e.close()

    e = Env("r5i")
    blocker = e.make(os.path.join(e.tmp, "afile"), "x\n")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    r = e.call("PowerShell", {"command": api}, mode="ledger",
               extra_env={"FIX_ROUND_GUARD_LEDGER": os.path.join(blocker, "ledger.jsonl")})
    late = hook_func(e, "vals = [0.67]\nm.elapsed = lambda: vals.pop(0) if vals else 0.70\n"
                        "os.makedirs(os.path.dirname(m.LEDGER), exist_ok=True)\n"
                        "open(m.LEDGER, 'wb').write(b'{\"v\": 2}\\n')\n"
                        "ret = m.append_ledger(b'{\"new\": 1}\\n')\n"
                        "print(json.dumps({'ret': ret, 'data': open(m.LEDGER, 'rb').read().decode()}))\n")
    check("R5i the ledger folder cannot be created: 'could not write' notice · tail read started just before the deadline (0.67 s) and finished at 0.70 s: nothing written, False",
          kind(r) == "warn" and "could not be written" in text_of(r) and late.get("ret") is False and "new" not in late.get("data", "new"),
          f"{kind(r)} {text_of(r)[:60]} {late}")
    e.close()

    e = Env("r5j")
    code = ("key = A[0]\nnow = time.time()\nLM = m.LEDGER_MAX\n"
            "row = lambda rk, t: (json.dumps({'v': 2, 't': round(t, 3), 'round_key': rk, 'round_key_status': 'ok', "
            "'targets': [key]}) + '\\n').encode()\n"
            "r1, r2 = row('work/r1', now), row('work/r2', now + 1)\n"
            "pre, suf = b'{\"v\": 2, \"t\": 1.0, \"p\": \"', b'\"}\\n'\n"
            "tail = r1 + r2 + pre + b'x' * (LM - len(r1) - len(r2) - len(pre) - len(suf)) + suf\n"
            "assert len(tail) == LM\n"
            "os.makedirs(os.path.dirname(m.LEDGER), exist_ok=True)\n"
            "with open(m.LEDGER, 'wb') as f:\n    f.write(b'#' * m.LEDGER_CAP + b'\\n')\n    f.write(tail)\n"
            "m.compact_ledger()\n"
            "print(json.dumps({'size': os.path.getsize(m.LEDGER), 'rounds': sorted(m.rounds_for(key, now + 2).get('work', {}))}))\n")
    res = hook_func(e, code, nk(e.target))
    check("R5j the last 4MB of a ledger over 64MB starts at a line head (recent r1): r1 and r2 remain after the rewrite",
          res.get("rounds") == ["work/r1", "work/r2"] and res.get("size", 1 << 30) < 5 * 1024 * 1024, str(res))
    e.close()

    e = Env("r5k")
    raw = (f"review-round: w/a\nreview-target: {e.target}\nreview-rounding notes ".encode("utf-8") + b"\xff\n"
           + "body\n".encode("utf-8"))
    e.review(e.make("reviews\\rn.md", None, raw=raw), how="shell")
    l1 = st(e.last())
    try:
        odd = e.make("src\\t\u2028x.py", "x\n")
    except OSError:
        odd = None
    l2 = "SKIP"
    if odd:
        e.rounds(odd)
        l2 = kind(e.edit(odd))
    else:
        skip("R5k U+2028 path", "this file system cannot create that name")  # not counted as a pass
    e.two_rounds()
    w = e.edit()
    s = json.load(open(e.state, encoding="utf-8"))
    for v in s["files"].values():
        v["t"] = str(time.time())
    with open(e.state, "w", encoding="utf-8") as f:
        json.dump(s, f)
    a, b = e.edit(), e.edit()
    check("R5k broken byte after a 'review-rounding notes' line following the header: ok · two rounds of a target with U+2028 in its path: notice · "
          "state t is the text \"<current time>\": only that entry is dropped, then notice again → denial",
          l1 == ("ok", "w/a") and l2 in ("warn", "SKIP") and [kind(x) for x in (w, a, b)] == ["warn", "warn", "deny"],
          f"{l1} u2028={l2} {[kind(x) for x in (w, a, b)]}")
    e.close()

    e = Env("r5l")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    d = os.path.dirname(e.req)
    res = []
    # Narrowed forms: % is not a character of the forms (char), and the ( of (Join-Path ...) and the [ of [IO.File] are refused where they stand.
    for why, c in (("char", f"rg x --% foo; {api}"), ("comma", f"Write-Output a,\n{api}"),
                   ("group", f"$d='{d}'; Set-Content -Path (Join-Path $d 'request.md') -Value x; "
                             f"node {NODE_REVIEW} --role deep --request \"$d\\request.md\" --targets '{e.tgt}'"),
                   ("char", f"$d='{d}'; $p = Join-Path $d 'request.md'; [IO.File]::WriteAllText($p, 'x'); "
                            f"node {NODE_REVIEW} --role deep --request \"$d\\request.md\" --targets '{e.tgt}'")):
        e.shell(c)
        res.append((why, e.last().get("form_note"), st(e.last())))
    check("R5l statement after --%: unlisted · next line continued by a comma at the end of a line: unlisted · an earlier statement that builds the request file with Join-Path: unlisted",
          all(n == "unlisted" and s == ("unlisted", None) for w, n, s in res), str(res))
    e.close()


# ---------- R6 cases ----------

def r6_cases():
    e = Env("r6a")
    nd = f"node {NODE_REVIEW} --role deep --request '{e.req}' --targets '{e.tgt}'"
    two = f"Get-Content '{e.req}' '{e.req2}' | {CODEX_CMD}"
    cmds = [f"{nd}; Start-Sleep 1; $out = {nd}", f"{nd}; Start-Sleep 1; pwsh -Command \"{nd}\"",
            f"{two}; {nd}", f"{nd}; $out = {nd}", f"{nd}; pwsh -Command \"{nd}\"",
            f"Get-Content '{e.req}' -Raw | {CODEX_CMD}; {nd}"]
    results = []
    for cmd in cmds:
        start = len(e.ledger_lines())
        response = e.shell(cmd)
        results.append(([(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]], kind(response)))
    check("R6a two visible reviews give one unlisted diagnostic even with an intervening statement, "
          "an assignment, a launcher or a reader with multiple paths",
          results == [([(("unlisted", None), "unlisted")], "warn")] * len(cmds), str(results))
    e.close()

    e = Env("r6b")
    sp = " " * 30000
    x = e.agent(f"review-round: w/a{sp}x\nreview-target: {e.target}\n\nPlease review.")
    r1 = e.last()
    y = e.agent(f"review-round: w/b \t\nreview-target: {e.target}  \t\n\nPlease review.")
    r2 = e.last()
    fl = e.make("reviews\\longspace.md", f"review-round: w/c{sp}y\nreview-target: {e.target}\n\n# Request\n")
    z = e.review(fl, how="shell")
    r3 = e.last()
    check("R6b Agent prompt and request file with 30,000 blanks inside a header value: ok within 1 second (blanks collapse to one) · blanks and tabs around a value: stripped, ok",
          fast(x) and st(r1) == ("ok", "w/a x") and st(r2) == ("ok", "w/b") and r2.get("targets") == [nk(e.target)]
          and fast(z) and st(r3) == ("ok", "w/c y"),
          f"{x['secs']:.2f}s {st(r1)} {st(r2)} {z['secs']:.2f}s {st(r3)}")
    e.close()

    e = Env("r6c")
    e.two_rounds()
    e.bundle("noise.md", f"{e.repo}\n- open-bundle: C:\\x{' ' * 30000}y\n- open-bundle: {e.target}  \t\n")
    a = e.edit()
    check("R6c (same cause) even with a line of 30,000 blanks inside an open-bundle value of a bundle list: within 1 second · an open-bundle line with blanks and a tab at the end: pass",
          fast(a) and kind(a) == "pass" and "bundle_ok" in e.log_events(), f"{a['secs']:.2f}s {kind(a)} {e.log_events()}")
    e.close()

    res = []
    for drop in ("units", "rounds", None):
        e = Env("r6d")
        e.two_rounds()
        w = e.edit()
        if drop:
            s = json.load(open(e.state, encoding="utf-8"))
            for v in s["files"].values():
                v.pop(drop, None)
            with open(e.state, "w", encoding="utf-8") as f:
                json.dump(s, f)
        res.append((drop, [kind(w)] + [kind(e.edit()) for _ in range(2)]))
        e.close()
    check("R6d units or rounds missing from a state entry: only that entry is dropped, then notice again → denial · an intact entry: denial",
          res == [("units", ["warn", "warn", "deny"]), ("rounds", ["warn", "warn", "deny"]), (None, ["warn", "deny", "deny"])],
          str(res))

    e = Env("r6e")
    both = e.make("reviews\\empty2.md", f"review-round:\nreview-round:\nreview-target: {e.target}\n")
    one = e.make("reviews\\empty1.md", f"review-round:\nreview-target: {e.target}\n")
    x = e.review(both, how="shell")
    r1 = e.last()
    e.review(one, how="shell")
    r2 = e.last()
    check("R6e one or two empty shell review-round lines: unlisted",
          st(r1)[0] == "unlisted" and "Counted forms table" in text_of(x) and st(r2)[0] == "unlisted", f"{st(r1)} {st(r2)}")
    e.close()

    e = Env("r6f")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    pre = [f"$y = 'C:\\x'; $x = \"$y\\a\"; $z = \"$q\\a\"; {api}",  # $q is a variable that was not assigned literally earlier
           f"$x = \"a`tb\"; {api}",
           f"$HOME = 'C:\\x'; {api}",
           f"$env:USERPROFILE = 'C:\\x'; {api}",
           f"$x = 'a'; $x += 'b'; {api}",
           f"$x += 'a'; {api}"]
    res = []
    for c in pre:
        e.shell(c)
        res.append((st(e.last()), e.last().get("form_note")))
    e.shell(f"$y = 'C:\\x'; $x = \"$y\\a\"; {api}")
    fine = (st(e.last()), e.last().get("form_note"))
    # Narrowed forms: a backtick (tick) and the + of += (char) are refused where they stand, before the statement is matched.
    check("R6f an earlier statement that is not a literal assignment (\"$q\\a\" starting with an unknown variable, $HOME, $env:USERPROFILE assignment: pre; "
          "\"…\" with a backtick: tick; +=: char): unlisted · interpolation of any earlier assignment: unlisted",
          [n for _, n in res] == ["unlisted", "unlisted", "unlisted", "unlisted", "unlisted", "unlisted"]
          and all(s == ("unlisted", None) for s, _ in res) and fine == (("unlisted", None), "unlisted"), f"{res} {fine}")
    e.close()

    e = Env("r6g")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    got = []
    for tool, ti in (("PowerShell", {"command": api}),
                     ("Agent", {"subagent_type": "deep-reviewer", "prompt": f"Read the request file {e.req} and review it."}),
                     ("Task", {"subagent_type": "red-team", "prompt": f"Read the request file {e.req} and review it."})):
        n0 = len(e.ledger_lines())
        r = e.call(tool, ti, mode="auto")
        rows = e.ledger_lines()[n0:]
        got.append((tool, kind(r), [(st(x), x.get("tool"), x.get("kind")) for x in rows]))
    check("R6g PowerShell, Agent and Task reviews in auto mode: go to ledger, one ok line each in the ledger (no output)",
          got == [("PowerShell", "pass", [(("ok", "work/r1"), "PowerShell", "red")]),
                  ("Agent", "pass", [(("ok", "work/r1"), "Agent", "deep")]),
                  ("Task", "pass", [(("ok", "work/r1"), "Task", "red")])], str(got))
    e.close()


# ---------- Codex apply_patch and check-warn ----------
# The input template inputs/codex_apply_patch.json has the field names of a Codex 0.167.1 PreToolUse input dump. The values are
# placeholders: session_id is the test trace "test-session", turn_id and tool_use_id are made-up ids, transcript_path and model
# are examples, cwd is {{REPO}}, tool_input.command is {{PATCH}}.

def codex_payload(e, patch, cwd=None):
    with open(os.path.join(INPUTS, "codex_apply_patch.json"), encoding="utf-8") as f:
        data = fill(json.load(f), e.subs(PATCH=patch))
    data.pop("_mode", None)
    if cwd is not None:
        data["cwd"] = cwd
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def patch_run(e, patch, mode="check", cwd=None):
    return e._exec(mode, codex_payload(e, patch, cwd))


def upd(rel, a="-v4", b="+v5"):
    return f"*** Update File: {rel}\n@@\n{a}\n{b}\n"


def wrap_patch(*hunks):
    return "*** Begin Patch\n" + "".join(hunks) + "*** End Patch"


def codex_cases():
    e = Env("cx1")
    hello = e.make("hello.txt", "v4\n")
    e.make("note-old.txt", "a\n")
    e.rounds(hello)
    add = patch_run(e, "*** Begin Patch\n*** Add File: note.txt\n+a\n*** End Patch")  # as in the first dump
    other = patch_run(e, wrap_patch(upd("note-old.txt")))
    w = patch_run(e, wrap_patch(upd("hello.txt")))  # shape of the second dump
    d = patch_run(e, wrap_patch(upd("hello.txt")))
    check("CX1 apply_patch in the dump shape: files that were not reviewed (Add File, Update File) pass · a two-round target (relative path resolved against cwd) gets "
          "a first notice (pass, within 1 second) → second denial, with the absolute path of that file in the text",
          [kind(x) for x in (add, other, w, d)] == ["pass", "pass", "warn", "deny"] and fast(w) and fast(d)
          and f"This file ({hello})" in text_of(w) and f"open-bundle: {hello}" in text_of(d)
          and text_of(w).rstrip().endswith("A further attempt to edit this file will be blocked.") and e.log_events().count("deny") == 1,
          " ".join(kind(x) for x in (add, other, w, d)) + " " + text_of(w)[:80])
    e.close()

    e = Env("cx2")
    hello = e.make("hello.txt", "v4\n")
    plain = e.make("src\\plain.py", "p\n")
    e.rounds(hello)
    multi = wrap_patch(upd("src/plain.py", "-p", "+q"), "*** Add File: src/new.py\n+n\n", upd("hello.txt"),
                       "*** Delete File: src/gone.py\n")
    only_plain = wrap_patch(upd("src/plain.py", "-p", "+q"), "*** Add File: src/new2.py\n+n\n")
    p0 = patch_run(e, only_plain)
    w, d = patch_run(e, multi), patch_run(e, multi)
    tw = text_of(w)
    check("CX2 patch with several files: passes if only non-target files · a patch with one target (hello.txt) gets a notice → denial, with only that file in the text",
          [kind(x) for x in (p0, w, d)] == ["pass", "warn", "deny"] and tw.count("[fix-round-guard]") == 1
          and f"This file ({hello})" in tw and plain not in tw and plain not in text_of(d),
          " ".join(kind(x) for x in (p0, w, d)))
    second = e.make("src\\second.py", "s\n")
    e.rounds(second)
    both = wrap_patch(upd("hello.txt"), upd("src/second.py", "-s", "+t"))
    b = patch_run(e, both)
    tb = text_of(b)
    check("CX2b two targets (one already got a notice): the whole patch is denied, with both file paths in the text · the first-time file gets the 'next attempt will be denied' sentence",
          kind(b) == "deny" and tb.count("[fix-round-guard]") == 2 and f"This file ({hello})" in tb and f"This file ({second})" in tb
          and tb.rstrip().endswith("A further attempt to edit this file will be blocked."), kind(b) + " " + tb[-60:])
    e.close()

    e = Env("cx3")
    dest = e.make("dest.txt", "v4\n")
    src = e.make("src.txt", "v4\n")
    e.make("plain-a.txt", "v4\n")
    e.rounds(dest)
    e.rounds(src, ("mv/r1", "mv/r2"))
    to_dest = wrap_patch("*** Update File: plain-a.txt\n*** Move to: dest.txt\n@@\n-v4\n+v5\n")
    from_src = wrap_patch("*** Update File: src.txt\n*** Move to: moved/elsewhere.txt\n@@\n-v4\n+v5\n")
    plain_mv = wrap_patch("*** Update File: plain-a.txt\n*** Move to: plain-b.txt\n@@\n-v4\n+v5\n")
    r = [patch_run(e, x) for x in (plain_mv, to_dest, to_dest, from_src, from_src)]
    check("CX3 Move to: two non-target paths pass · if the destination is a target: notice → denial · if the original file being moved is a target: notice → denial",
          [kind(x) for x in r] == ["pass", "warn", "deny", "warn", "deny"]
          and f"This file ({dest})" in text_of(r[1]) and f"This file ({src})" in text_of(r[3]),
          " ".join(kind(x) for x in r))
    e.close()

    e = Env("cx4")
    hello = e.make("hello.txt", "v4\n")
    e.rounds(hello)
    e.two_rounds()
    pw = [patch_run(e, wrap_patch(upd("hello.txt")), mode="check-warn") for _ in range(3)]
    ew = [e.call("Edit", {"file_path": e.target, "old_string": "x", "new_string": "y"}, mode="check-warn") for _ in range(3)]
    raw_outs = [x["out"] for x in pw + ew]
    no_deny = all("permissionDecision" not in json.dumps(o, ensure_ascii=False) for o in raw_outs)
    after = patch_run(e, wrap_patch(upd("hello.txt")))
    ev = e.log_events()
    check("CX4 check-warn: both apply_patch and Edit give a notice all three times (no permissionDecision), the first notice says a further attempt is not blocked, "
          "the warn-only mode wording from the second time · "
          "running check on the same state denies (judgment and counting are the same as check)",
          [kind(x) for x in pw + ew] == ["warn"] * 6 and no_deny
          and "check-warn" not in text_of(pw[0]) and all("check-warn" in text_of(x) for x in (pw[1], pw[2], ew[1], ew[2]))
          and all("will be blocked" not in text_of(x) and "it is not blocked" in text_of(x) for x in (pw[0], ew[0]))
          and kind(after) == "deny" and ev.count("warn_only") == 4 and ev.count("warn") == 2,
          " ".join(kind(x) for x in pw + ew) + f" after={kind(after)} {ev}")
    e.close()

    e = Env("cx5")
    hello = e.make("hello.txt", "v4\n")
    e.rounds(hello)
    p = codex_payload(e, "")
    shapes = {
        "empty patch": codex_payload(e, "*** Begin Patch\n*** End Patch"),
        "no path after the header": codex_payload(e, "*** Begin Patch\n*** Update File:   \n@@\n-v4\n+v5\n*** End Patch"),
        "not a patch shape": codex_payload(e, "fix hello.txt"),
        "relative path without cwd": codex_payload(e, wrap_patch(upd("hello.txt")), cwd=""),
        "cwd is a relative path": codex_payload(e, wrap_patch(upd("hello.txt")), cwd="fake repo"),
        "command is a list": p.replace(b'"command": ""', b'"command": ["*** Update File: hello.txt"]'),
        "no command": p.replace(b'{"command": ""}', b'{}'),
        "tool_input is a string": p.replace(b'{"command": ""}', b'"*** Update File: hello.txt"'),
        "broken JSON": b'{"tool_name": "apply_patch", "tool_input": {"command": "*** Update File: hello.txt"',
        "JSON array": b'["apply_patch"]',
    }
    res = []
    for name, payload in shapes.items():
        for mode in ("check", "check-warn"):
            r = e._exec(mode, payload)
            res.append((name, mode, kind(r), r["code"]))
    bad = [x for x in res if x[2] != "pass" or x[3] != 0]
    check("CX5 patches from which no path can be taken (empty patch, header with an empty path, not a patch shape, relative path with no cwd or a relative cwd) and broken input (command is "
          "a list or missing, tool_input string, broken JSON, array): both check and check-warn exit 0 with no output",
          not bad and len(res) == 20 and "bad_input" in e.log_events(), str(bad))
    a = patch_run(e, "*** Begin Patch\r\n  *** Update File: hello.txt\r\n@@\r\n-v4\r\n+v5\r\n*** End Patch")
    b = patch_run(e, wrap_patch(upd(hello)))
    check("CX5b (good side) header line with CRLF newlines and leading blanks: notice · absolute path inside the patch: denial (second time for the same file)",
          kind(a) == "warn" and kind(b) == "deny", f"{kind(a)} {kind(b)}")
    e.close()

    e = Env("cx6")
    hello = e.make("hello.txt", "v4\n")
    e.rounds(hello)
    bl = e.bundle("fake.md", f"{e.repo}\n- open-bundle: {hello}\n")
    e.rounds(bl)
    r = [patch_run(e, wrap_patch(upd("hello.txt"))) for _ in range(2)]
    r += [patch_run(e, wrap_patch(f"*** Update File: {bl}\n@@\n-a\n+b\n")) for _ in range(2)]
    check("CX6 apply_patch looks at the bundle side the same way: a file with an open-bundle line, and the bundle list file itself, pass both times (bundle_ok)",
          [kind(x) for x in r[:4]] == ["pass"] * 4 and "bundle_ok" in e.log_events(), " ".join(kind(x) for x in r))
    e.close()

    e = Env("cx7")
    e.two_rounds()
    w, d = e.edit(), e.edit()
    check("CX7 (Claude side unchanged) the Edit text keeps the old opening without a path '[fix-round-guard] This file was a review', notice → denial",
          kind(w) == "warn" and kind(d) == "deny" and text_of(w).startswith("[fix-round-guard] This file was a review")
          and text_of(d).startswith("[fix-round-guard] This file was a review") and "\n\n" not in text_of(d),
          f"{kind(w)} {kind(d)}")
    e.close()


# ---------- configuration: config file, default folder, script names ----------

def config_cases():
    e = Env("cfg1")
    with open(e.config, "w", encoding="utf-8") as f:
        json.dump({}, f)
    r = e.run("review_codex.json")
    n_codex = len(e.ledger_lines())
    ok = e.agent(f"Read the request file {e.req} and review it.", "deep-reviewer")
    n_deep = len(e.ledger_lines())
    e.agent(f"Read the request file {e.req} and review it.", "security-reviewer")
    n_sec = len(e.ledger_lines())
    check("CFG1 if the config is empty: the codex review form is not recognized (0 ledger lines, no output) · deep-reviewer in the default review_agents is counted · "
          "security-reviewer, which is not in the config, is not counted",
          kind(r) == "pass" and n_codex == 0 and kind(ok) == "pass" and n_deep == 1 and n_sec == 1, f"{n_codex} {n_deep} {n_sec}")
    e.close()

    e = Env("cfg2")
    with open(e.config, "w", encoding="utf-8") as f:
        json.dump({"ps_review_script": "my-review.ps1", "node_review_script": "my-review.mjs"}, f)
    mine = f"& 'C:\\x\\my-review.ps1' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    node = f"node C:\\x\\my-review.mjs --role deep --request '{e.req}' --targets '{e.tgt}'"
    default_name = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    e.shell(mine)
    a = (len(e.ledger_lines()), st(e.last()), e.last().get("kind"))
    e.shell(node)
    b = (len(e.ledger_lines()), st(e.last()), e.last().get("kind"))
    x = e.shell(default_name)
    c = len(e.ledger_lines())
    check("CFG2 if ps_review_script and node_review_script are changed, only reviews with those names are counted (red, deep) · the default name run-review.ps1 is no longer counted (no output)",
          a == (1, ("ok", "work/r1"), "red") and b == (2, ("ok", "work/r1"), "deep") and c == 2 and kind(x) == "pass",
          f"{a} {b} {c} {kind(x)}")
    e.close()

    e = Env("cfg3")
    with open(e.config, "w", encoding="utf-8") as f:
        f.write("{not json")
    e.two_rounds()
    rows = len(e.ledger_lines())
    w, d = e.edit(), e.edit()
    with open(e.config, "w", encoding="utf-8") as f:
        json.dump({"codex_review_model": r"gpt-[\w.]*-reviewer"}, f)
    w2, d2 = e.edit(), e.edit()
    check("CFG3 broken config file: reviews are written to the ledger with the defaults (2 lines) and both edits pass (bad_config, count not raised) · after fixing: notice → denial",
          rows == 2 and [kind(x) for x in (w, d, w2, d2)] == ["pass", "pass", "warn", "deny"] and "bad_config" in e.log_events(),
          f"{rows} {[kind(x) for x in (w, d, w2, d2)]} {e.log_events()}")
    e.close()

    e = Env("cfg4")
    home = os.path.join(e.tmp, "app-home")
    os.makedirs(os.path.join(home, "bundles"), exist_ok=True)
    e.env = {k: v for k, v in e.env.items() if not k.startswith("FIX_ROUND_GUARD_")}
    e.env["FIX_ROUND_GUARD_HOME"] = home
    with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"codex_review_model": r"gpt-[\w.]*-reviewer"}, f)
    e.run("review_redteam.json")
    e.run("review_headless.json")
    w, d = e.edit(), e.edit()
    with open(os.path.join(home, "bundles", "mine.md"), "w", encoding="utf-8") as f:
        f.write(f"{e.repo}\n- open-bundle: {e.target}\n")
    ok = e.edit()
    names = sorted(os.listdir(home))
    check("CFG4 with only FIX_ROUND_GUARD_HOME given, the ledger, state, log, config and bundle lists are used from that folder: notice → denial → pass after a bundle line",
          [kind(x) for x in (w, d, ok)] == ["warn", "deny", "pass"]
          and all(n in names for n in ("ledger.jsonl", "state.json", "log.jsonl", "config.json", "bundles")), f"{[kind(x) for x in (w, d, ok)]} {names}")
    e.close()


def fix_cases():
    # One case per later fixed defect; each has the defect side and a good side of the same shape.
    e = Env("p1")
    with open(e.config, "w", encoding="utf-8") as f:
        json.dump({"codex_review_model": r"(?i)gpt-[\w.]*-REVIEWER"}, f)
    e.run("review_codex.json")
    codex_row = st(e.last())
    e.run("review_headless.json")
    w, d = e.edit(), e.edit()
    check("P1 codex_review_model with a global inline flag (?i): the codex review is counted, and edits are still checked (notice → denial), no bad_config",
          codex_row == ("ok", "work/r1") and [kind(x) for x in (w, d)] == ["warn", "deny"] and "bad_config" not in e.log_events(),
          f"{codex_row} {kind(w)} {kind(d)} {e.log_events()}")
    e.close()

    res = []
    for value in (False, 3, ""):
        e = Env("p2")
        with open(e.config, "w", encoding="utf-8") as f:
            json.dump({"codex_review_model": value}, f)
        e.two_rounds()
        res.append(([kind(x) for x in (e.edit(), e.edit())], "bad_config" in e.log_events()))
        e.close()
    check("P2 codex_review_model of a wrong type (false, a number): bad_config, edits pass · an empty string: no codex form, not a broken config (notice → denial)",
          res == [(["pass", "pass"], True), (["pass", "pass"], True), (["warn", "deny"], False)], str(res))

    e = Env("p3")
    patch = ("*** Begin Patch\n*** Update File: guide.md\n@@\n intro\n *** Update File: README.md\n-a\n+b\n"
             "*** Update File: c.md\n*** Move to: c2.md\n@@\n-x\n+y\n*** Add File: d.md\n+z\n  *** Delete File: e.md\n*** End Patch")
    got = hook_func(e, "print(json.dumps([os.path.basename(p) for p in m.patch_paths(A[0], A[1])]))\n", patch, e.repo)
    check("P3 apply_patch: a context line ' *** Update File: README.md' inside an Update File hunk is file text, not a header · "
          "headers at column 0, Move to, and a header with leading blanks after an Add File hunk are judged",
          got == ["guide.md", "c.md", "c2.md", "d.md", "e.md"], str(got))
    e.close()

    e = Env("p4")
    lst = e.make("open-items-x.md", "## Open items\n- P:\\src\\parser.py needs a rewrite\n- C:\\work\\src\\lexer.py\n")
    code = ("m.repo_list_file = lambda spec: A[0]\n"
            "out = []\n"
            "for root, f in (('P:\\\\', 'P:\\\\src\\\\parser.py'), ('C:\\\\work', 'C:\\\\work\\\\src\\\\lexer.py'), ('C:\\\\work', 'C:\\\\workshop\\\\lexer.py')):\n"
            "    m.REPO_LISTS = [{'root': root, 'glob': 'x.md', 'section': 'Open items'}]\n"
            "    out.append(m.bundle_check(m.norm(f), '2000-01-01')[0])\n"
            "m.REVIEWS = 'Q:\\\\'\n"
            "out.append(m.exempt(m.norm('Q:\\\\req.md')))\n"
            "print(json.dumps(out))\n")
    got = hook_func(e, code, lst)
    check("P4 repo list whose root is a drive root (P:\\): a file below it is read and its open item is evidence · a normal root: same · "
          "a folder that only shares the name prefix (C:\\workshop) is not below C:\\work · a reviews folder at a drive root is exempt",
          got == ["yes", "yes", "no", True], str(got))
    e.close()

    e = Env("p5")
    vals = ["//server/share/doc.py", "\\\\server\\share\\doc.py", "C:/x/doc.py", "/home/doc.py", "//server", "doc.py"]
    got = hook_func(e, "print(json.dumps([m.abs_path(v) is not None for v in A]))\n", *vals)
    check("P5 UNC path written with // is an absolute path, like \\\\server\\share and C:/ · a POSIX path /home/..., //server without a share, and a relative path are not",
          got == [True, True, True, False, False, False], str(got))
    e.close()

    e = Env("p6")
    big = (f"review-round: w/a\nreview-target: {e.target}\n" + ("review-target: " + "\uac00" * 1000 + "\n") * 23 + "\n# body\n")
    small = f"review-round: w/a\nreview-target: {e.target}\n\n# body\n"
    pb, ps = e.make("reviews\\big-ko.md", big), e.make("reviews\\small.md", small)
    code = ("out = []\n"
            "for v in A:\n"
            "    out.append(m.call_header({'src': ('text', open(v, encoding='utf-8').read()), 'how': 'agent'})[0]['status'])\n"
            "    out.append(m.call_header({'src': ('file', v), 'how': 'agent'})[0]['status'])\n"
            "print(json.dumps(out))\n")
    got = hook_func(e, code, pb, ps)
    check(f"P6 a Korean header of {len(big.encode('utf-8'))} bytes ({len(big)} characters): header_too_long both inline in an Agent prompt and in a file "
          "(the 64KB cap is in bytes for both) · a short header: ok both ways",
          got == ["header_too_long", "header_too_long", "ok", "ok"], str(got))
    e.close()

    e = Env("p7")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    rows = []
    for cmd in (api + "; Write-Output done # finished", api + "; Write-Output done"):
        r = e.shell(cmd)
        rows.append((st(e.last()), e.last().get("form_note"), kind(r)))
    hint = text_of(e.shell(api + " # note"))
    check("P7 (README word rules) a # comment after the review makes the whole command uncounted: unlisted plus a notice that says so · "
          "the same command without the comment: ok",
          rows == [(("unlisted", None), "unlisted", "warn"), (("ok", "work/r1"), None, "pass")] and "Counted forms table" in hint,
          f"{rows} {hint[-160:]}")
    e.close()

    e = Env("p8")
    seq = []
    for r in ("work/r1", "work/r2", "work/r3", "work/r4"):
        e.review(e.hreq(r, [e.target]))
        seq.append(kind(e.edit()))
    seq.append(kind(e.edit()))
    check("P8 (README counting contract) one edit per round: no judgement after one round, then a notice after each new round "
          "(the counter starts again on a new round) · a second edit inside the same round is denied",
          seq == ["pass", "warn", "warn", "warn", "deny"], str(seq))
    e.close()

    e = Env("p9")
    texts = ["- `C:\\work\\archive\\old parser.py` is obsolete", "- \"C:\\work\\archive\\old parser.py\" is obsolete",
             "- \u300cold parser.py\u300d is gone",
             "- `src\\parser.py` needs a rewrite", "- fix parser.py later", "- `C:\\work\\src\\parser.py`", "- `parser.py`",
             "- don't touch `src\\parser.py`, it's broken", "- `src\\parser.py:12` crashes"]
    code = ("key, root = m.norm(A[0]), m.norm(A[1])\n"
            "out = [m.mentions(t, key, root) for t in A[3:]]\n"
            "m.repo_list_file = lambda spec: A[2]\n"
            "m.REPO_LISTS = [{'root': A[1], 'glob': 'x.md', 'section': 'Open items'}]\n"
            "out.append(m.bundle_check(key, '2000-01-01')[0])\n"
            "print(json.dumps(out))\n")
    lst = e.make("open-items-p9.md", "## Open items\n- `C:\\work\\archive\\old parser.py` is obsolete\n")
    got = hook_func(e, code, "C:\\work\\src\\parser.py", "C:\\work", lst, *texts)
    check("P9 repo list item: a path wrapped in backticks, double quotes or corner quotes is one value, so `C:\\work\\archive\\old parser.py` "
          "does not name C:\\work\\src\\parser.py (also through bundle_check: no) · a wrapped full path, relative path, file name or path:line, "
          "and an unwrapped file name in prose (apostrophes around it included) still name it",
          got == [False, False, False, True, True, True, True, True, True, "no"], str(got))
    e.close()

    e = Env("p10")
    unc_b = "\\\\localhost\\" + e.req[0].lower() + "$" + e.req[2:]
    unc_s = unc_b.replace("\\", "/")
    if os.path.isfile(unc_b):
        rows = []
        for p in (unc_s, f'"{unc_s}"', f"`{unc_s}`", unc_b):
            e.agent(f"Read the request file {p} and review it.")
            rows.append(st(e.last()))
        ok_rows = rows == [("ok", "work/r1")] * 4
    else:
        rows, ok_rows = "SKIP", True
        skip("P10 UNC request file path written with //", f"cannot open {unc_b}")
    code = ("calls = []\nm.is_file = lambda p: calls.append(p) or False\nm.prompt_files(A[0])\n"
            "print(json.dumps(calls))\n")
    calls = hook_func(e, code, "see https://host-a/share/x.md and //host-b/share/y.md, then C:/z.md")
    check("P10 Agent prompt: a request file written as //server/share/... (bare, in double quotes, in backticks) is found like \\\\server\\share\\... "
          "· https://host/share/... is not a path candidate, while //host-b/share/... and C:/... are",
          ok_rows and not any("host-a" in c for c in calls) and any(c.startswith("//host-b/share/y.md") for c in calls)
          and any(c.startswith("C:/z.md") for c in calls), f"{rows} {calls}")
    e.close()

    e = Env("p11", fake_home=True)
    rel = os.path.relpath(e.req, e.tmp)
    rows = []
    for cmd in (f"Get-Content -Raw '~/{rel.replace(chr(92), '/')}' | {CODEX_CMD}",
                f"Get-Content -LiteralPath '~\\{rel}' -Raw | {CODEX_CMD}",
                f"node {NODE_REVIEW} --role deep --request '~/{rel.replace(chr(92), '/')}' --targets '{e.tgt}'",
                f"Get-Content -Raw '{e.req}' | {CODEX_CMD} | Out-File '~/{rel.replace(chr(92), '/')}'"):
        e.shell(cmd)
        rows.append((st(e.last()), e.last().get("form_note")))
    check("P11 tilde paths are outside the literal path grammar for reader, Node and output",
          rows == [(("unlisted", None), "unlisted")] * 2 + [(("unlisted", None), "unlisted"), (("unlisted", None), "unlisted")],
          str(rows))
    e.close()

    e = Env("p12")
    patch = ("*** Begin Patch\n*** Add File:  notes.md\n+a\n*** Add File:plain.md\n+b\n*** Add File: c.md\n+c\n"
             "*** Update File: d.md\n*** Move to:  e.md\n@@\n-x\n+y\n*** End Patch")
    got = hook_func(e, "print(json.dumps([os.path.basename(p) for p in m.patch_paths(A[0], A[1])]))\n", patch, e.repo)
    check("P12 apply_patch header as in Codex 0.167.1: the marker ends with one blank and the rest of the line is the path "
          "('*** Add File:  notes.md' is ' notes.md', '*** Move to:  e.md' is ' e.md') · '*** Add File:plain.md' (no blank) is not a header",
          got == [" notes.md", "c.md", "d.md", " e.md"], str(got))
    e.close()

    e = Env("p13")
    with open(e.config, "w", encoding="utf-8") as f:
        json.dump({"codex_review_model": r"(?i)^gpt-6\.2-reviewer$"}, f)
    cmd = f"Get-Content -Raw '{e.req}' | {CODEX_CMD}"
    e.shell(cmd)
    a = st(e.last())
    n0 = len(e.ledger_lines())
    r = e.shell(cmd + " # complete")
    rows = e.ledger_lines()
    b = (st(rows[-1]), rows[-1].get("form_note")) if len(rows) > n0 else None
    check("P13 codex_review_model anchored with ^ and $: the codex review is counted · the same review with a # comment: "
          "a diagnostic line (unlisted) and a notice, as with an unanchored pattern",
          a == ("ok", "work/r1") and b == (("unlisted", None), "unlisted") and kind(r) == "warn", f"{a} {b} {kind(r)}")
    e.close()

    e = Env("p14")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    rows = []
    for tail in ("; Write-Output (1 # note\n)", "; Write-Output ({1})", '; Write-Output ("$(1)")', "; Write-Output (1 <# x #>)",
                 "; Write-Output a`b", "; Write-Output ('a # b')", "; Write-Output (1)", '; Write-Output "a`tb"'):
        e.shell(api + tail)
        rows.append((st(e.last())[0], e.last().get("form_note")))
    # Narrowed forms: a parenthesis other than a literal array is refused where it stands (group), so its contents are never read; a backtick
    # is refused inside double quotes too.
    check("P14 (README word rules) after the review: a parenthesis expression (with a # comment, a block { }, $( ), <# #> inside, or plain) "
          "makes the whole command uncounted (group), and so does a backtick outside quotes and inside double quotes (tick)",
          rows == [("unlisted", "unlisted")] * 4 + [("unlisted", "unlisted"), ("unlisted", "unlisted"), ("unlisted", "unlisted"), ("unlisted", "unlisted")], str(rows))
    e.close()

    e = Env("p15")
    a_dir, b_dir = os.path.join(e.tmp, "rl-a"), os.path.join(e.tmp, "rl-b")
    for d, names in ((a_dir, ("open-items-9.md", "open-items-10.md")), (b_dir, ("open-items-2026-09.md", "open-items-2026-10.md"))):
        for n in names:
            e.make(os.path.join(d, n), "## Open items\n")
    code = "print(json.dumps([os.path.basename(m.repo_list_file({'root': r, 'glob': 'open-items-*.md'})) for r in A]))\n"
    got = hook_func(e, code, a_dir, b_dir)
    check("P15 (README repo lists) the list file is the last name in text order, not the newest: open-items-9.md wins over open-items-10.md · "
          "with fixed-width dates the last name is the newest month",
          got == ["open-items-9.md", "open-items-2026-10.md"], str(got))
    e.close()

    e = Env("p16")
    rows = []
    for reader in (f"-Raw -Raw '{e.req}'", f"-Encoding utf8 -Encoding utf8 '{e.req}'",
                   f"-Raw -Encoding utf8 '{e.req}'", f"'{e.req}' -Encoding utf8"):
        e.shell(f"Get-Content {reader} | {CODEX_CMD}")
        rows.append((st(e.last())[0], e.last().get("form_note")))
    check("P16 Get-Content with -Raw or -Encoding given twice (PowerShell stops with ParameterAlreadyBound, so the review gets no prompt): "
          "unlisted · each once: ok",
          rows == [("unlisted", "unlisted"), ("unlisted", "unlisted"), ("ok", None), ("ok", None)], str(rows))
    e.close()

    e = Env("p17", fake_home=True)
    vals = ["C:/\uc791\uc5c5/a/x.py", "C:/x-/a/y.py", "C:/x)/a/y.py", "/c/Users/x.py", "see /c/Users/x.py", "'/c/x.py'",
            "C:/\uc791\uc5c5~/x.py", "~/x.py"]
    got = hook_func(e, "print(json.dumps([m.expand_home(v) for v in A], ensure_ascii=True))\n", *vals)
    deep = e.make("src\\\uc791\uc5c5\\a\\x.py", "x\n")
    e.review(e.hreq("work/r1", [deep.replace("\\", "/")]))
    row = st(e.last())
    check("P17 home and /c/ expansion only at the start of a word: C:/<Hangul>/a/x.py, C:/x-/a/..., C:/x)/a/... stay as they are, and so does "
          "~ right after Hangul · /c/Users/... at the start, after a blank or a quote becomes C:/Users/... · ~/ at the start is the home folder · "
          "a review-target written C:/<Hangul folder>/a/x.py is accepted",
          got == [vals[0], vals[1], vals[2], "C:/Users/x.py", "see C:/Users/x.py", "'C:/x.py'", vals[6], e.tmp + "/x.py"]
          and row == ("ok", "work/r1"), f"{got} {row}")
    e.close()

    e = Env("p18")
    rows = []
    for cmd in (f"& '{PS_REVIEW}' -Files '{e.target}', '{e.ref}' -Requirements '{e.req}' -Root '{e.repo}' -Effort high",
                f"& '{PS_REVIEW}' -Files src\\target.py, src\\ref.md -Requirements '{e.req}' -Root '{e.repo}' -Effort high",
                f"node {NODE_REVIEW} --role deep --request '{e.req}' --targets '{e.tgt}' , 'x.txt'",
                f"& '{PS_REVIEW}' -Files @('{e.target}', '{e.ref}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"):
        e.shell(cmd)
        rows.append(st(e.last()))
    check("P18 an array argument written with commas and blanks for -Files of the PowerShell review script (-Files 'a', 'b'; -Files a, b) is outside the form · "
          "@('a', 'b'): ok · --targets 'x' , 'y' of node: node receives two arguments, unlisted",
          rows == [("unlisted", None)] * 3 + [("ok", "work/r1")], str(rows))
    e.close()

    e = Env("p19")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    bad = ["; Write-Output 'done'# x", "; Write-Output (1)# x", "; Write-Output (1,# x\n)", "; Write-Output (where.exe --% x\n)",
           "; Write-Output C#x", "; Write-Output (1)", "; Write-Output $(Get-Date)"]
    good = ["; Write-Output done", "; Write-Output 'a # b'", '; "EXIT=$LASTEXITCODE"']
    rows = []
    for tail in bad + good + ["; Write-Output @('a', 'b')"]:
        e.shell(api + tail)
        rows.append((st(e.last())[0], e.last().get("form_note")))
    check("P19 (README word rules) after the review: a # outside quotes anywhere (after a quote, a parenthesis, a comma, inside a word) and any "
          "parenthesis expression make the whole command uncounted · plain words, '#' inside quotes and a double-quoted string are fine · "
          "Write-Output @('a', 'b') is not one literal: unlisted",
          [r[0] for r in rows] == ["unlisted"] * len(bad) + ["ok"] * len(good) + ["unlisted"]
          and all(r[1] == "unlisted" for r in rows[:len(bad)]) and rows[-1][1] == "unlisted", str(rows))
    e.close()

    e = Env("p20")
    other = e.make("reviews\\out.txt", "o\n")
    rows = []
    for tail in (f" | Out-File -FilePath:'{e.req}'", f" | Tee-Object -FilePath:'{e.req}'", f" | Out-File -FilePath:'{other}'"):
        e.shell(f"Get-Content -Raw '{e.req}' | {CODEX_CMD}{tail}")
        rows.append((st(e.last())[0], e.last().get("form_note")))
    # Narrowed forms: a parameter with its value attached by a colon is not one of the tail forms, so all three are unlisted.
    check("P20 Out-File -FilePath:'<request file>' and Tee-Object -FilePath:'<request file>' (value attached with a colon) are not counted · "
          "the same form to another file is not counted either (tail)",
          rows == [("unlisted", "unlisted")] * 3, str(rows))
    e.close()

    e = Env("p21")
    e.make("reviews\\one", "plain one\n")
    e.make("reviews\\two", "plain two\n")
    e.make("reviews\\one,two", header("unrelated/r3", [e.target]))
    rows = []
    for src in ("-Path one,two", "-Path one, two", "one , two", "-LiteralPath 'one,two'"):
        e.shell(f"Get-Content {src} | {CODEX_CMD}", cwd=os.path.join(e.repo, "reviews"))
        rows.append(st(e.last()))
    check("P21 Get-Content -Path a,b (after -Path too, with or without blanks around the comma) reads two files: multiple_requests, not the file 'a,b' · "
          "-LiteralPath 'a,b' (one quoted name): that file is the request file",
          [r[0] for r in rows] == ["unlisted"] * 3 + ["ok"] and rows[3] == ("ok", "unrelated/r3"), str(rows))
    e.close()

    e = Env("p22")
    got = hook_func(e, "print(json.dumps([os.path.basename(p) for p in m.patch_paths(A[0], A[1])]))\n",
                    "*** Begin Patch\n*** Add File: notes.md \n+x\n*** Add File:  lead.md\t\n+y\n*** End Patch", e.repo)
    check("P22 (README patch headers) the header line is trimmed at both ends first, as Codex does (line.trim()): a trailing blank is not part of the path, "
          "a second leading blank is",
          got == ["notes.md", " lead.md"], str(got))
    e.close()

    e = Env("p25")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    nd = f"node {NODE_REVIEW} --role deep --request '{e.req}' --targets "
    rows = []
    for cmd in (nd + f"'{e.tgt}',\n'x.txt'", api + "; Write-Output a,\nb", api + "; Write-Output a,; Write-Output b",
                api + " -Effort high,\nlow", nd + f"'{e.tgt}', 'x.txt'", api + "; Write-Output a, b"):
        r = e.shell(cmd)
        rows.append((st(e.last())[0], e.last().get("form_note"), kind(r)))
    check("P25 (README word rules) a word that ends with a comma before a line break, ; or | (the array goes on in the next line; PowerShell reads one command) "
          "makes the whole command uncounted: unlisted plus a notice · the array on one line is not counted either: as --targets of node (args) "
          "and as Write-Output a, b after the review (post)",
          rows == [("unlisted", "unlisted", "warn")] * 4 + [("unlisted", "unlisted", "warn"), ("unlisted", "unlisted", "warn")], str(rows))
    e.close()

    e = Env("p26")
    rows = []
    for cmd in (f"Get-Content -Raw '{e.req}' | codex`\nexec --model gpt-6.2-reviewer -",
                f"node {NODE_REVIEW} `\n --role deep --request '{e.req}' --targets '{e.tgt}'",
                f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high; Write-Output a`\n b",
                f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high; Write-Output \"a`tb\""):
        r = e.shell(cmd)
        rows.append((st(e.last())[0], e.last().get("form_note"), kind(r)))
    check("P26 (README word rules) a backtick outside quotes makes the whole command uncounted, a line-end backtick too (PowerShell joins `codex`<newline>`exec` "
          "into one word, so the hook must not put a blank there): unlisted plus a notice · a backtick inside a double-quoted string too",
          rows == [("unlisted", "unlisted", "warn")] * 4, str(rows))
    e.close()

    e = Env("p27")
    api = f"& '{PS_REVIEW}' -Files @('{e.target}') -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    rows = []
    for cmd in (f"Get-Content -Raw '{e.req}' | codex exec --model gpt-6.2-reviewer @('--help') -",
                f"Get-Content -Raw '{e.req}' | codex exec --model gpt-6.2-reviewer -c @('model_reasoning_effort=high') -",
                f"node {NODE_REVIEW} --role deep --request '{e.req}' --targets @('{e.tgt}')",
                api, f"$f = @('{e.target}'); & '{PS_REVIEW}' -Files @f -Requirements '{e.req}' -Root '{e.repo}' -Effort high",
                api + "; Write-Output @('a', 'b')"):
        e.shell(cmd)
        rows.append((st(e.last())[0], e.last().get("form_note")))
    check("P27 (README word rules) an @('...') array as an argument of codex or node makes the whole command uncounted (PowerShell passes the elements as "
          "separate arguments: @('--help') is --help): unlisted · an inline -Files array counts, while @f splatting is diagnostic · "
          "Write-Output @('a', 'b') after the review: unlisted",
          rows == [("unlisted", "unlisted")] * 3 + [("ok", None), ("unlisted", "unlisted"), ("unlisted", "unlisted")], str(rows))
    e.close()

    e = Env("p28")
    other = e.make("reviews\\out.txt", "o\n")
    rc = f"Get-Content -Raw '{e.req}' | {CODEX_CMD}"
    bad = [rc + f" | Out-File -File:'{e.req}'", rc + f" | Out-File -Fi:'{e.req}'", rc + f" | Tee-Object -PSPath:'{e.req}'",
           rc + f" | Tee-Object -LP:'{e.req}'", "$n = 'request.md'; " + rc + " | Out-File -FilePath:\".\\$n\"",
           rc + " > \"$unknown\"", rc + " | Out-File $unknown", rc + f" | Out-File -File:'{other}'"]
    good = [rc + f" | Out-File -FilePath:'{other}'", rc + f" | Tee-Object -LiteralPath:'{other}'", rc + f" | Out-File -Encoding:utf8 '{other}'",
            rc + f" | Out-File -Encoding utf8 -FilePath '{other}'", rc + " 2>$null", rc + " > $null", rc + f" > \"{other}\""]
    rows = []
    for cmd in bad + good + ["$x = '" + e.req + "'; " + rc + " > \"$x\"", "$x = '" + other + "'; " + rc + " > \"$x\""]:
        e.shell(cmd, cwd=os.path.join(e.repo, "reviews"))
        rows.append((st(e.last())[0], e.last().get("form_note")))
    check("P28 output flags with attached values or in the wrong order: unlisted · unknown output path: unlisted · "
          "arbitrary variable preparation: unlisted · literal redirects to another file or to null: ok",
          rows == [("unlisted", "unlisted")] * 4 + [("unlisted", "unlisted")] + [("unlisted", "unlisted")] * 2
          + [("unlisted", "unlisted")] * 5 + [("ok", None)] * 3 + [("unlisted", "unlisted")] * 2, str(rows))
    e.close()

    e = Env("p29")
    rows = []
    for cmd in (f"& '{PS_REVIEW}' <# note #> -Files x -Requirements '{e.req}' -Root . -Effort high",
                f"& '{PS_REVIEW}'<# note #> -Files x -Requirements '{e.req}' -Root . -Effort high",
                f"node {NODE_REVIEW} <# note #> --role deep --request '{e.req}' --targets '{e.tgt}'",
                f"& '{PS_REVIEW}' -Files x -Requirements '{e.req}' -Root . -Effort high <# note #>",
                f"& '{PS_REVIEW}' -Files x -Requirements '{e.req}' -Root . -Effort high"):
        n0 = len(e.ledger_lines())
        r = e.shell(cmd)
        new = e.ledger_lines()[n0:]
        rows.append((len(new), st(new[-1])[0] if new else None, new[-1].get("form_note") if new else None, kind(r)))
    check("P29 (README word rules) a block comment <# #> outside quotes (between the script name and its options, too) makes the command uncounted and the "
          "notice shows, also when the comment sits between the script name and its options: one diagnostic line + a notice · the same command without the comment: ok",
          rows == [(1, "unlisted", "unlisted", "warn")] * 4 + [(1, "ok", None, "pass")], str(rows))
    e.close()

    e = Env("p30")
    rc = f"| {CODEX_CMD}"
    rows = []
    for name in ("null", "pid", "true", "args", "PSScriptRoot", "Error", "myreq"):
        e.shell(f"${name} = '{e.req}'; Get-Content -LiteralPath ${name} {rc}")
        rows.append((name, st(e.last())[0], e.last().get("form_note")))
    check("P30 arbitrary scalar assignments, including automatic variables, cannot prepare a review: unlisted",
          rows == [(n, "unlisted", "unlisted") for n in ("null", "pid", "true", "args", "PSScriptRoot", "Error", "myreq")], str(rows))
    e.close()

    e = Env("p31")
    lead = e.make("reviews\\ lead.md", header("work/r3", [e.target]))
    rdir = os.path.join(e.repo, "reviews")
    rows = []
    for cmd in (f"Get-Content -LiteralPath ' request.md' | {CODEX_CMD}", f"Get-Content -LiteralPath ' {e.req}' | {CODEX_CMD}",
                f"node {NODE_REVIEW} --role deep --request ' {e.req}' --targets '{e.tgt}'", f"Get-Content -LiteralPath ' lead.md' | {CODEX_CMD}",
                f"Get-Content -LiteralPath 'request.md' | {CODEX_CMD}"):
        e.shell(cmd, cwd=rdir)
        rows.append(st(e.last()))
    check("P31 quoted leading spaces are preserved: missing ' request.md' is unlisted and existing ' lead.md' counts · "
          "prefixing a drive-absolute path with a space makes it invalid",
          rows == [("unlisted", None), ("unlisted", None), ("unlisted", None), ("ok", "work/r3"), ("ok", "work/r1")], str(rows))
    e.close()

    narrowed_cases()
    oracle_cases()


def narrowed_cases():
    e = Env("narrowed")
    rdir = os.path.dirname(e.req)
    req = e.make("reviews\\req.md", header("work/r1", [e.target]))
    reader = f"Get-Content -Raw -LiteralPath '{req}'"
    review = f"{reader} | codex exec --model gpt-6.2-reviewer -"
    api = f"& '{PS_REVIEW}' -Files {{files}} -Requirements '{e.req}' -Root '{e.repo}' -Effort high"
    node = f"node '{NODE_REVIEW}' --role deep --request '{e.req}' --targets '{e.tgt}'"
    e.make("reviews\\-req.md", header("work/r1", [e.target]))
    dash_review = review.replace(f"'{req}'", "'-req.md'")

    def result(cmd, cwd=rdir):
        start = len(e.ledger_lines())
        response = e.shell(cmd, cwd=cwd)
        return [(st(row), row.get("form_note"), row["targets"]) for row in e.ledger_lines()[start:]], kind(response)

    def unlisted(why):
        return [(("unlisted", None), "unlisted", [])], "warn"

    counted = [(("ok", "work/r1"), None, [nk(e.target)])], "pass"
    try:
        arrays = [
            f"$f = @('--help'); {reader} | codex exec --model gpt-6.2-reviewer $f -",
            f"$f = @('--help'); {reader} | codex exec --model gpt-6.2-reviewer @f -",
            f"{reader} | codex exec --model gpt-6.2-reviewer 'a', 'b' -",
            f"$f = @('{e.tgt}'); node '{NODE_REVIEW}' --role deep --request '{e.req}' --targets $f",
            f"$f = @('{e.tgt}'); node '{NODE_REVIEW}' --role deep --request '{e.req}' --targets @f",
            f"node '{NODE_REVIEW}' --role deep --request '{e.req}' --targets '{e.tgt}', '--request', 'C:\\o.md'",
        ]
        rows = [result(cmd) for cmd in arrays]
        check("P32 codex and node array variables, splats and comma lists: one unlisted row and a notice each",
              rows == [unlisted("args")] * len(arrays), str(rows))

        outs = [
            (review + " | Out-File \u2013Fi:req.md", rdir, "char"),
            (dash_review + " | Out-File -FilePath:'-req.md'", rdir, "tail"),
            (review + " | Out-File -FilePath:''", rdir, "tail"),
            (review + " | Out-File out.txt", "", "target"),
            (review + " > out,\nnext.txt", rdir, "comma"),
            (review + " | Out-File -FilePath:'req.md\u3000'", rdir, "tail"),
            (review + " | Out-File -FilePath 'req.md\u3000'", rdir, "target"),
            (review + r" > $env:TEMP\o.txt", rdir, "target"),
            (review + " | Out-File -FilePath: 'other.txt'", rdir, "tail"),
            (review + " | Out-File -Width $PID -FilePath other.txt", rdir, "tail"),
            (dash_review + " | Out-File -FilePath '-req.md'", rdir, "touched"),
        ]
        rows = [result(cmd, cwd) for cmd, cwd, _ in outs]
        expected = [unlisted(why) for _, _, why in outs]
        check("P33 output targets outside the listed forms or unresolved, and a known path that is the request: diagnostic only",
              rows == expected, str([(i + 1, got) for i, (got, want) in enumerate(zip(rows, expected)) if got != want]))
        good_outs = [review + " | Out-File -FilePath other.txt", review + " 2>&1 | Tee-Object -FilePath out.txt",
                     review + " *> $null"]
        rows = [result(cmd) for cmd in good_outs]
        check("P34 known output files in the listed forms, 2>&1 with Tee-Object, and *> $null: counted",
              rows == [counted] * len(good_outs), str(rows))

        rows = [result(review + "; node --version @('x')"), result(review + " `\n"),
                result("Write-Output 'run-review.ps1<#'")]
        check("P35 unsupported trailing command or line-end backtick is diagnostic, and a quoted script-name fragment are diagnostic",
              rows == [unlisted("post"), unlisted("tick"), unlisted("unlisted")], str(rows))

        files = "@('a','b')"
        good_calls = [api.format(files=files), f"$f={files}; " + api.format(files="$f"), node,
                      f"$env:CODEX_HOME='C:\\codex-home'; Get-Content '{e.req}' -Raw | {CODEX_CMD}"]
        rows = [result(cmd) for cmd in good_calls]
        outside = [result(f"$f={files}; " + api.format(files="@f")),
                   result(f"node '{NODE_REVIEW}' --role deep --targets '{e.tgt}' --request '{e.req}'")]
        check("P36 documented API array calls, Node in fixed order and CODEX_HOME with stdin: counted · "
              "@f splatting or moving --targets before --request: diagnostic",
              rows == [counted] * len(good_calls) and outside == [unlisted("args")] * 2, str((rows, outside)))

        unsupported = ("--unknown", "unexpected-prompt", "-c other=value", "--sandbox workspace-write",
                       "--cd C:\\work --cd C:\\other")
        rows = [result(f"{reader} | codex exec --model gpt-6.2-reviewer {extra} -") for extra in unsupported]
        with open(e.config, "w", encoding="utf-8") as f:
            json.dump({"codex_review_model": ".*"}, f)
        rows.append(result(f"{reader} | codex exec -"))
        check("P37 codex arguments outside the listed forms, including a missing model with a permissive model pattern: diagnostic only",
              rows == [unlisted("args")] * (len(unsupported) + 1), str(rows))
    finally:
        e.close()


def single_review_cases():
    e = Env("single-review")
    try:
        with open(e.config, "w", encoding="utf-8") as f:
            json.dump({"codex_review_model": "review-model"}, f)
        for name in ("frg-r6.diff", "req.md", "other.md"):
            e.make(name, header("work/r1", [e.target]))
        e.make("files.txt", "src/target.py\n")
        c = "Get-Content frg-r6.diff | codex exec --model review-model -"
        n = r"node .\run-review.mjs --role deep --request req.md --targets files.txt"
        a = r"& .\run-review.ps1 -Files {} -Requirements req.md -Root . -Effort high"
        array = a.format("@('a.py','b.py')")
        os.link(os.path.join(e.repo, "req.md"), os.path.join(e.repo, "alias.md"))

        cases = [
            ("leading redirect", "> out.txt " + n, "unlisted"),
            ("stream 3 in a required argument", n.replace("--targets files.txt", "--targets 3> out.txt"), "unlisted"),
            ("array comma before a newline", a.format("@('a.py',\n'b.py')"), "unlisted"),
            ("output statement between two reviews", f"{c}; Write-Output done; {n}", "unlisted"),
            ("bare literal with a hyphen", c + "; Write-Output review-done", None),
            ("quoted UTF-8 output encoding", c + " | Out-File out.txt -Encoding 'utf8'", None),
            ("array reader followed by another review",
             f"$f = @('req.md','other.md'); Get-Content -LiteralPath $f | codex exec --model review-model -; {n}",
             "multiple_reviews"),
            ("unknown output on the second review", f"{c}; {n} > $unknown", "unlisted"),
            ("en dash on the API option", array.replace("-Files", "\u2013Files"), "unlisted"),
            ("en dashes on the Node option", n.replace("--role", "\u2013\u2013role"), "unlisted"),
            ("stdout to a file", n + " > out.txt", None),
            ("stderr to null", n + " 2>$null", None),
            ("one-line literal array", array, None),
            ("bare UTF-8 output encoding", c + " | Out-File out.txt -Encoding utf8", None),
            ("unknown output on one review", n + " > $unknown", "unlisted"),
            ("output is the request", n + " > ./req.md", "unlisted"),
            ("output is a hard link to the request", n + " > alias.md", "unlisted"),
            ("forbidden statement after an allowed suffix", c + "; Write-Output done; Get-Date", "unlisted"),
        ]
        for i, (name, cmd, reason) in enumerate(cases, 1):
            start = len(e.ledger_lines())
            response = e.shell(cmd)
            rows = [(st(r), r.get("form_note"), r.get("targets")) for r in e.ledger_lines()[start:]]
            expected = [(("unlisted", None), "unlisted", [])] if reason else [(("ok", "work/r1"), None, [nk(e.target)])]
            check(f"SR{i:02d} {name}", rows == expected and kind(response) == ("warn" if reason else "pass"),
                  f"{rows} {kind(response)}")

        start = len(e.ledger_lines())
        responses = [e.shell(cmd) for cmd in (c, n)]
        rows = e.ledger_lines()[start:]
        rounds = hook_func(e, "print(json.dumps(m.rounds_for(A[0], time.time())))\n", nk(e.target))
        check("SR19 separate review calls produce two rows and one round for the file",
              [st(r) for r in rows] == [("ok", "work/r1")] * 2 and all(kind(r) == "pass" for r in responses)
              and isinstance(rounds, dict) and list(rounds) == ["work"] and list(rounds["work"]) == ["work/r1"], f"{[st(r) for r in rows]} {rounds}")

        e.make(" req.md", header("work/r1", [e.target]))
        start = len(e.ledger_lines())
        response = e.shell(n.replace("--request req.md", "--request ' req.md'") + " > ' req.md'")
        rows = [(st(r), r.get("form_note"), r.get("targets")) for r in e.ledger_lines()[start:]]
        check("SR20 quoted leading spaces are preserved when comparing the output and request",
              rows == [(("unlisted", None), "unlisted", [])] and kind(response) == "warn", f"{rows} {kind(response)}")
    finally:
        e.close()


def oracle_cases():
    # The expected command elements and redirections come from the test data.
    # PowerShell parses the source but does not run any of the sample commands.
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        skip("P24 PowerShell parser cross-check", "neither powershell.exe nor pwsh found")
        return
    e = Env("p24")
    try:
        def stage(first, *elements):
            return {"elements": [first, *elements], "redirects": []}

        files = f"@('{e.target}', '{e.ref}')"
        api_args = f"-Requirements '{e.req}' -Root '{e.repo}' -Effort high"
        api = f"& '{PS_REVIEW}' -Files {files} {api_args}"
        node = f"node {NODE_REVIEW} --role deep --request '{e.req}' --targets '{e.tgt}'"
        codex = f"Get-Content -Raw -Encoding utf8 -LiteralPath '{e.req}' | {CODEX_CMD}"
        def api_stage(files_value):
            return stage(PS_REVIEW, "-Files", files_value, "-Requirements", e.req, "-Root", e.repo, "-Effort", "high")

        codex_stage = stage("codex", "exec", "--model", "gpt-6.2-reviewer", "-c", "model_reasoning_effort=high",
                            "--sandbox", "read-only", "-")
        heads = [
            (api, [api_stage(files)], False),
            (f"$f = {files}; & '{PS_REVIEW}' -Files $f {api_args}", [api_stage("$f")], True),
            (node, [stage("node", NODE_REVIEW, "--role", "deep", "--request", e.req, "--targets", e.tgt)], False),
            (codex, [stage("Get-Content", "-Raw", "-Encoding", "utf8", "-LiteralPath", e.req), codex_stage], False),
            (f"$env:CODEX_HOME='C:\\codex-home'; Get-Content '{e.req}' -Raw | {CODEX_CMD}",
             [stage("Get-Content", e.req, "-Raw"), codex_stage], True),
        ]
        # Suffix components describe which stage owns each stream and its destination.
        good = [
            ("", (), None, None),
            (" > out.txt", ((1, "out.txt"),), None, None),
            (" > out.txt 2>&1", ((1, "out.txt"), (2, "&1")), None, None),
            (" 2> out.txt", ((2, "out.txt"),), None, None),
            (" > $null", ((1, "$null"),), None, None),
            (" 2>$null | Out-Null", ((2, "$null"),), stage("Out-Null"), None),
            (" *> $null", ((0, "$null"),), None, None),
            (" 2>&1 | Tee-Object -FilePath out.txt", ((2, "&1"),), stage("Tee-Object", "-FilePath", "out.txt"), None),
            (" | Select-Object -First 1", (), stage("Select-Object", "-First", "1"), None),
            (" | Select-Object -Last 8", (), stage("Select-Object", "-Last", "8"), None),
            (" | Out-File -FilePath out.txt -Encoding 'utf8'", (), stage("Out-File", "-FilePath", "out.txt", "-Encoding", "utf8"), None),
            ("; Write-Output review-done", (), None, stage("Write-Output", "review-done")),
            ("; Write-Output 'it''s'", (), None, stage("Write-Output", "it's")),
            ('; Write-Output "a""b"', (), None, stage("Write-Output", 'a"b')),
            ('; "EXIT=$LASTEXITCODE"', (), None, "expression"),
            ("; exit $LASTEXITCODE", (), None, "exit"),
            ("  \t\r\n", (), None, None),
        ]
        bad_tails = [
            "; Write-Output 'done'# x", "; Write-Output (1)# x", "; Write-Output (1,# x\n)",
            "; Write-Output (where.exe --% x\n)", " # c", "; Write-Output C#x", "\n# c",
            "; Write-Output @('a', 'b')", " | Out-File -FilePath:'out.txt'", "; Write-Output a, b",
            "; Write-Output 'a',# x\n'b'", "; Write-Output ({1})", "; Write-Output (1)", "; $x = 1",
            "; Write-Output --% x # y", "; Get-Date <# c #>", "; Write-Output a`\n b", "; Write-Output a,,b",
            "; Write-Output -x:1", "\n\n; Write-Output x", "; Write-Output a,\nb",
            " 2>>&1", " 1> out.txt", " > out.txt | Out-Null", " | Out-Null > out.txt",
            " 2> out.txt 2>&1", " > out.txt; Write-Output done; Get-Date", ";", " | Out-Null | Out-Null",
            " | Out-File -Encoding utf8 out.txt", " | Tee-Object out.txt", " | Select-Object -Last 0",
        ]
        bad_heads = [
            "> out.txt " + node, node.replace(f"--targets '{e.tgt}'", "--targets 3> out.txt"),
            node + "; " + api, f"& '{PS_REVIEW}' -Files '{e.target}', '{e.ref}' {api_args}",
            f"$d = '{e.repo}'; $f = @('{e.target}'); " + api,
            f"& '{PS_REVIEW}' -Files '{e.target}'# x\n {api_args}",
            f"& '{PS_REVIEW}' -Files @('{e.target}',\n'{e.ref}') {api_args}",
            f"& '{PS_REVIEW}' -Files:'{e.target}' {api_args}",
            f"Get-Content -Raw '{e.req}' | codex`\nexec --model gpt-6.2-reviewer -",
            f"Get-Content -Raw '{e.req}' | codex exec --model gpt-6.2-reviewer @('--help') -",
            node + ",\n'x.txt'", f"node {NODE_REVIEW} --role deep --request '{e.req}' --targets @('{e.tgt}')",
            node.replace("--targets", "--targets 2> out.txt"),
        ]
        cmds, expected = [], []
        for command, stages, prep in heads:
            for suffix, redirects, tail, final in good:
                cmds.append(command + suffix)
                review_stages = stages[:-1] + [dict(stages[-1], redirects=[
                    {"stream": stream, "destination": destination} for stream, destination in redirects])]
                statements = (["assignment"] if prep else []) + [{"stages": review_stages + ([tail] if tail else [])}]
                if final:
                    statements.append({"stages": [final]} if isinstance(final, dict) else final)
                expected.append(statements)
            for suffix in bad_tails:
                cmds.append(command + suffix)
                expected.append(None)
        cmds.extend(bad_heads)
        expected.extend([None] * len(bad_heads))

        src = os.path.join(e.tmp, "oracle-in.json")
        dst = os.path.join(e.tmp, "oracle-out.json")
        with open(src, "w", encoding="utf-8") as f:
            json.dump(cmds, f, ensure_ascii=False)
        hook = hook_func(e, "m.load_config()\ncmds = json.loads(open(A[0], encoding='utf-8').read())\n"
                            "print(json.dumps([(m.shell_review(cmd, 'PowerShell', A[1]) or {}).get('status') == 'ok' for cmd in cmds]))\n",
                         src, e.repo)
        script = r"""
function ElementValue($element) {
    if ($element -is [System.Management.Automation.Language.StringConstantExpressionAst]) {
        return $element.Value
    }
    return $element.Extent.Text
}

$cmds = Get-Content -LiteralPath $args[0] -Raw -Encoding UTF8 | ConvertFrom-Json
$res = foreach ($c in $cmds) {
    $tok = $null; $err = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($c, [ref]$tok, [ref]$err)
    $bad = @($tok | Where-Object { $_.Kind -in 'Comment','HereStringLiteral','HereStringExpandable','LCurly' -or $_.Text -eq '--%' }).Count
    $statements = foreach ($s in $ast.EndBlock.Statements) {
        if ($s -is [System.Management.Automation.Language.AssignmentStatementAst]) { 'assignment' }
        elseif ($s -is [System.Management.Automation.Language.ExitStatementAst]) { 'exit' }
        elseif ($s -is [System.Management.Automation.Language.PipelineAst]) {
            if ($s.PipelineElements.Count -eq 1 -and $s.PipelineElements[0] -is [System.Management.Automation.Language.CommandExpressionAst]) {
                'expression'
                continue
            }
            $stages = foreach ($stage in $s.PipelineElements) {
                if ($stage -isnot [System.Management.Automation.Language.CommandAst]) {
                    'unexpected pipeline element'
                    continue
                }
                $elements = @($stage.GetCommandName())
                for ($i = 1; $i -lt $stage.CommandElements.Count; $i++) {
                    $elements += ElementValue $stage.CommandElements[$i]
                }
                $redirects = foreach ($r in $stage.Redirections) {
                    if ($r -is [System.Management.Automation.Language.FileRedirectionAst]) {
                        [pscustomobject]@{ stream = [int]$r.FromStream; destination = (ElementValue $r.Location) }
                    } elseif ($r -is [System.Management.Automation.Language.MergingRedirectionAst]) {
                        [pscustomobject]@{ stream = [int]$r.FromStream; destination = ('&' + [int]$r.ToStream) }
                    } else {
                        'unexpected redirect'
                    }
                }
                [pscustomobject]@{ elements = $elements; redirects = @($redirects) }
            }
            [pscustomobject]@{ stages = @($stages) }
        } else { 'unexpected statement' }
    }
    [pscustomobject]@{ errors = $err.Count; bad = $bad; statements = @($statements) }
}
ConvertTo-Json -InputObject @($res) -Depth 10 -Compress | Out-File -LiteralPath $args[1] -Encoding utf8
"""
        sp = os.path.join(e.tmp, "oracle.ps1")
        with open(sp, "w", encoding="utf-8-sig") as f:
            f.write(script)
        p = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", sp, src, dst],
                           capture_output=True, timeout=120)
        try:
            with open(dst, encoding="utf-8-sig") as f:
                psr = json.load(f)
        except (OSError, ValueError) as ex:
            check("P24 PowerShell parser cross-check ran", False, f"{repr(ex)[:120]} {p.stderr[-300:]!r}")
            return
        wrong = []
        for cmd, counted, ast, want in zip(cmds, hook if isinstance(hook, list) else [], psr, expected):
            if counted != (want is not None) or (counted and (ast["errors"] or ast["bad"] or ast["statements"] != want)):
                wrong.append((cmd[-100:], counted, ast, want))
        n = sum(want is not None for want in expected)
        check(f"P24 PowerShell parser cross-check: {n} counted out of {len(cmds)} with matching statements, stages, "
              "command elements and values, redirect streams and destinations",
              p.returncode == 0 and isinstance(hook, list) and len(hook) == len(cmds) == len(psr) and not wrong,
              str(wrong[:2]) if wrong else f"hook={'list' if isinstance(hook, list) else hook}")
    finally:
        e.close()


def scan_cases():
    # Use temp files to check that the real-file trace check (scan_appended) does not miss a write without traces (bad_input).
    # No real file is written. Lines before the start position, lines outside the test time, lines with traces and lines without traces (log time form, ledger t form) are mixed in one file.
    d = tempfile.mkdtemp(prefix="frg-scan-")
    try:
        p = os.path.join(d, "log.jsonl")
        t0 = time.time()
        fmt = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t))
        old = json.dumps({"time": fmt(t0), "event": "bad_input", "error": "old"}) + "\n"
        rows = [json.dumps({"time": fmt(t0), "event": "bad_input", "error": "JSONDecodeError('x')"}),
                json.dumps({"time": fmt(t0), "event": "state_lock_failed", "session_id": "test-session"}),
                json.dumps({"time": fmt(t0 - 3600), "event": "ledger_unknown", "error": "other time"}),
                json.dumps({"time": fmt(t0 - 3600), "event": "x", "session_id": "test-session"}),
                json.dumps({"t": t0 + 0.5, "round_key": "w/r1", "targets": ["c:\\users\\x\\temp\\frg-ab\\fake repo\\a.py"]}),
                json.dumps({"t": t0 + 0.5, "round_key": "w/r2", "targets": ["c:\\other\\b.py"]})]
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(old + "\n".join(rows) + "\n")
        hit, unmarked = scan_appended(p, len(old.encode("utf-8")), t0, t0 + 2)
        check("R7a sorting new lines of the real log: only the 2 lines with traces inside the test time (session, frg- path) are on the failure side, the 2 lines without traces (bad_input, ledger line) are on the NOTE side · "
              "lines before the start position and lines outside the test time are on neither side",
              hit == 2 and len(unmarked) == 2 and "JSONDecodeError" in unmarked[0], f"{hit} {unmarked}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def r7_regression_cases():
    e = Env("r7-regressions")
    try:
        e.make("req.md", header("work/r1", [e.target]))
        e.make("req+v2.md", header("work/r1", [e.target]))
        e.make("1usd", header("work/r1", [e.target]))
        e.make("req=v2.md", header("work/r1", [e.target]))
        bracket = os.path.join(e.repo, "[r7]")
        os.makedirs(bracket)
        e.make(os.path.join(bracket, "req.md"), header("work/r1", [e.target]))
        n = r"node .\run-review.mjs --role red --request req.md --targets files.txt"
        a = r"& .\run-review.ps1 -Files {} -Requirements req.md -Root . -Effort high"
        cases = [
            ("node trailing backslash", n.replace(".mjs ", ".mjs\\ "), None, "args", None),
            ("node trailing slash", n.replace(".mjs ", ".mjs/ "), None, "args", None),
            ("ps trailing backslash", a.format("a.py").replace(".ps1 ", ".ps1\\ "), None, "args", None),
            ("ps trailing slash", a.format("a.py").replace(".ps1 ", ".ps1/ "), None, "args", None),
            ("bracket working directory", n, bracket, None, None),
            ("plus path requires quoting", a.format("src\\C++\\main.cpp"), None, "char", None),
            ("plus path quoted", a.format("'src\\C++\\main.cpp'"), None, None, None),
            ("equals path requires quoting", a.format("=notes.md"), None, "args", None),
            ("equals path quoted", a.format("'=notes.md'"), None, None, None),
            ("plus request requires quoting", n.replace("req.md", "req+v2.md"), None, "char", None),
            ("plus request quoted", n.replace("req.md", "'req+v2.md'"), None, None, None),
            ("positional wrapper", r"& .\run-review.ps1 req.md", None, "args", None),
            ("wrapper only", r"& .\run-review.ps1", None, "args", None),
            ("wrapper redirect", a.format("a.py").replace("-Files", "2> errors.txt -Files"), None, "redir", None),
            ("wrapper redirect and review", a.format("a.py").replace("-Files", "2> errors.txt -Files") + "; " + n, None, "multiple_reviews", None),
            ("help is not another review", n + r"; Get-Help .\run-review.ps1 -Full", None, "post", None),
            ("comment is not another review", n + " # old; " + n, None, "comment", None),
            ("output is not a review", "Write-Output node run-review.mjs", None, "silent", None),
            ("bash two reviews", n + "; " + n, None, "multiple_reviews", "Bash"),
            ("encoding comma", "Get-Content req.md -Encoding utf8,ascii | codex exec --model gpt-6.2-reviewer -", None, "reader", None),
            ("extra output argument", n + " > out.txt extra", None, "args", None),
            ("quoted codex hyphen request", "Get-Content '-req.md' | codex exec --model gpt-6.2-reviewer -", None, None, None),
            ("numeric-looking request", n.replace("req.md", "1usd"), None, "args", None),
            ("numeric-looking target", n.replace("files.txt", "2nd"), None, "args", None),
            ("middle equals request", n.replace("req.md", "req=v2.md"), None, None, None),
            ("middle equals target", n.replace("files.txt", "a=b.md"), None, None, None),
            ("quoted bracket rejected", n.replace("files.txt", "'a[2].md'"), None, "args", None),
            ("assignment invocation", "$result = " + a.format("a.py").replace("& ", ""), None, "assign", None),
            ("hash in wrapper path", a.format("a.py").replace(".\\run-review", ".\\build#1\\run-review"), None, "comment", None),
            ("hash in output word", "Write-Output C#; " + a.format("a.py"), None, "comment", None),
            ("review inside block comment", n + " <# old; " + n + " #>", None, "lt", None),
            ("output pwsh", r"Write-Output pwsh -File .\run-review.ps1", None, "silent", None),
            ("output pwsh node", "Write-Output pwsh run-review.mjs", None, "silent", None),
            ("encoding before path array", "Get-Content -Raw -Encoding utf8 -LiteralPath a.md,b.md | codex exec --model gpt-6.2-reviewer -", None, "multiple_requests", None),
        ]
        e.make("-req.md", header("work/r1", [e.target]))
        for name, cmd, cwd, reason, tool in cases:
            start = len(e.ledger_lines())
            response = e.shell(cmd, tool=tool or "PowerShell", cwd=cwd)
            rows = e.ledger_lines()[start:]
            expected = [("unlisted", "unlisted")] if reason else [("ok", None)]
            got = [(r.get("round_key_status"), r.get("form_note")) for r in rows]
            check("R7 " + name, got == expected and kind(response) == ("warn" if reason else "pass"), str(got))
    finally:
        e.close()


def r9_regression_cases():
    e = Env("r9-regressions")
    try:
        e.make("req.md", header("work/r1", [e.target]))
        n = r"node .\run-review.mjs --role red --request req.md --targets files.txt"
        c = "codex exec --model gpt-6.2-reviewer -"
        forms = "README's Counted forms table"
        failed = [
            ("return before node", f"return {n}", "PowerShell"),
            ("assignment with +=", f"$result += {n}", "PowerShell"),
            ("Bash environment prefix", "CI=1 " + n.replace(".\\", "./"), "Bash"),
            ("joined model option", f"Get-Content req.md | {c.replace('--model ', '--model=')}", "PowerShell"),
            ("quoted redirect before node", f'> "out file.txt" {n}', "PowerShell"),
            ("comment adjacent to quoted output", f'{n}; Write-Output "done"# old; {n}', "PowerShell"),
            ("Codex text in Write-Output", f"{n}; Write-Output {c}", "PowerShell"),
            ("three encoding values", f"Get-Content req.md -Encoding utf8,ascii,unicode | {c}", "PowerShell"),
            ("hash in wrapper path", r".\build#1\run-review.ps1 -Files a.py -Requirements req.md -Root . -Effort high", "PowerShell"),
        ]
        for name, cmd, tool in failed:
            start = len(e.ledger_lines())
            response = e.shell(cmd, tool=tool)
            rows = [(st(r), r.get("form_note"), r["targets"]) for r in e.ledger_lines()[start:]]
            check("R9 " + name, rows == [(("unlisted", None), "unlisted", [])]
                  and kind(response) == "warn" and text_of(response).count(forms) == 1, f"{rows} {text_of(response)}")

        start = len(e.ledger_lines())
        response = e.shell(n.replace("files.txt", "1u"))
        rows = [(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]]
        check("R9 bare 1u requires quotes", rows == [(("unlisted", None), "unlisted")] and kind(response) == "warn", str(rows))
    finally:
        e.close()


def r11_regression_cases():
    e = Env("r11-regressions")
    try:
        e.make("req.md", header("work/r1", [e.target]))
        cases = [
            ("extended anchor", r"(?x) ^review-model$", "Get-Content missing.md | codex exec --model review-model -"),
            ("extended comment", r"(?x) ^gpt-review$", "Get-Content req.md | codex exec --model GPT-REVIEW - # checked"),
            ("alternation first", r"^gpt-review$|^other-review$", "Get-Content req.md | codex exec --model GPT-REVIEW - # checked"),
            ("alternation second", r"^gpt-review$|^other-review$", "# OTHER-REVIEW"),
            ("inline case lower", r"(?-i:gpt-review)", "# gpt-review"),
            ("short extended anchor", r"(?x) ^m$", "# M"),
            ("short alternation a", r"^a$|^b$", "# A"),
            ("short alternation b", r"^a$|^b$", "# B"),
        ]
        for name, pattern, cmd in cases:
            with open(e.config, "w", encoding="utf-8") as f:
                json.dump({"codex_review_model": pattern}, f)
            start = len(e.ledger_lines())
            response = e.shell(cmd)
            rows = [(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]]
            check("R11 " + name, rows == [(("unlisted", None), "unlisted")] and kind(response) == "warn"
                  and text_of(response).count("README's Counted forms table") == 1, str((rows, response)))
        with open(e.config, "w", encoding="utf-8") as f:
            json.dump({"codex_review_model": r"(?x) ^gpt-review$"}, f)
        start = len(e.ledger_lines())
        response = e.shell("Get-Content req.md | codex exec --model GPT-REVIEW -")
        rows = [(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]]
        check("R11 model normal form still counts", rows == [(("ok", "work/r1"), None)]
              and kind(response) == "pass", str(rows))
        with open(e.config, "w", encoding="utf-8") as f:
            json.dump({"ps_review_script": "team's-review.ps1"}, f)
        cmd = r"& '.\team''s-review.ps1' -Files a.py -Requirements req.md -Root . -Effort high"
        start = len(e.ledger_lines())
        response = e.shell(cmd)
        rows = [(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]]
        check("R11 escaped wrapper normal header", rows == [(("ok", "work/r1"), None)] and kind(response) == "pass", str(rows))
        e.make("req.md", "review-round: work/r1\n\n")
        start = len(e.ledger_lines())
        response = e.shell(cmd)
        check("R11 escaped wrapper header without raw marker", len(e.ledger_lines()) == start and kind(response) == "pass", str(response))
        e.make("req.md", header("work/r1", [e.target]))
        # Reproduce the reviewer mutation: a stale comment reason must fail P19's predicate.
        import ast
        source = ast.parse(open(__file__, encoding="utf-8").read())
        call = next(node for node in ast.walk(source) if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name) and node.func.id == "check" and node.args
                    and isinstance(node.args[0], ast.Constant) and str(node.args[0].value).startswith("P19 "))
        predicate = compile(ast.Expression(call.args[1]), "P19 predicate", "eval")
        rows = [("unlisted", "unlisted")] * 7 + [("ok", None)] * 3 + [("unlisted", "unlisted")]
        good_result = eval(predicate, {"bad": [None] * 7, "good": [None] * 3, "rows": rows})
        rows[4] = ("unlisted", "comment")
        bad_result = eval(predicate, {"bad": [None] * 7, "good": [None] * 3, "rows": rows})
        check("R11 P19 rejects stale comment reason", good_result and not bad_result, str((good_result, bad_result)))
        n = r"node .\run-review.mjs --role red --request req.md --targets {}"
        for value in ("1e999", "1e9999", "1u", "1", "2nd"):
            for quote in (False, True):
                token = "'" + value + "'" if quote else value
                start = len(e.ledger_lines())
                response = e.shell(n.format(token))
                rows = [(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]]
                expected = [(("ok", "work/r1"), None)] if quote else [(("unlisted", None), "unlisted")]
                check("R11 path " + token, rows == expected and kind(response) == ("pass" if quote else "warn"), str(rows))
    finally:
        e.close()


def r12_regression_cases():
    import ast
    e = Env("r12-regressions")
    try:
        tree = ast.parse(open(HOOK, encoding="utf-8").read())
        private = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "re"
                   and any(a.name in ("_parser", "_compiler", "_constants") for a in n.names)]
        private += [n for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                    and isinstance(n.value, ast.Name) and n.value.id == "re"
                    and n.attr in ("_parser", "_compiler", "_constants")]
        check("R12 no private re imports or attributes", not private, str(len(private)))
        e.make("req.md", header("work/r1", [e.target]))
        e.make("0.5", header("work/r1", [e.target]))
        def config(**values):
            with open(e.config, "w", encoding="utf-8") as f:
                json.dump(values, f)
        def result(command):
            start = len(e.ledger_lines())
            response = e.shell(command)
            return [(st(r), r.get("form_note")) for r in e.ledger_lines()[start:]], kind(response)
        diagnostic = ([(("unlisted", None), "unlisted")], "warn")
        counted = ([(("ok", "work/r1"), None)], "pass")
        config(codex_review_model="^m$")
        for name, cmd in (("simple model", "# M"), ("ASCII fragment", "# M\u00bd"), ("punctuation control", "# M!")):
            got = result(cmd)
            check("R12 " + name, got == diagnostic, str(got))
        config(codex_review_model="(?i:" * 275 + "m" + ")?" * 275)
        got = result("# M")
        check("R12 deeply nested valid model", got == diagnostic and "bad_config" not in e.log_events(), str(got))
        for round_name in ("work/r1", "work/r2"):
            e.agent(header(round_name, [e.target]))
        first, second = e.edit(e.target), e.edit(e.target)
        check("R12 deep model leaves edit guard active", kind(first) == "warn" and kind(second) == "deny", str((first, second)))
        config(codex_review_model="(?-i:gpt-review)")
        got_lower, got_upper = result("# gpt-review"), result("# GPT-REVIEW")
        check("R12 inline case flag takes precedence", got_lower == diagnostic and got_upper == ([], "pass"), str((got_lower, got_upper)))
        config()
        cmd = r"node .\run-review.mjs --role red --request '0.5' --targets a.py > {}"
        for value, expected in ((".50", diagnostic), ("'.50'", counted), ("'0.5'", diagnostic)):
            got = result(cmd.format(value))
            check("R12 output " + value, got == expected, str(got))
        config(ps_review_script=".5")
        cmd = ".5 -Files a.py -Requirements req.md -Root . -Effort high"
        got = result(cmd)
        check("R12 digit after dot in command", got == diagnostic, str(got))
        config()
        cmd = r"node .\run-review.mjs --role red --request req.md --targets {}"
        for value, expected in ((".5file", diagnostic), ("'.5file'", counted), (".word", counted)):
            got = result(cmd.format(value))
            check("R12 path " + value, got == expected, str(got))
    finally:
        e.close()


def r13_regression_cases():
    e = Env("r13-ledger-isolation")
    real_run = subprocess.run
    try:
        write_ledger(e, [ledger_row("work/r1", [nk(e.target)], time.time())])
        previous = st(e.ledger_lines()[-1])
        def simulate(event=None, row=None):
            def fake_run(*args, **kwargs):
                if event:
                    os.makedirs(os.path.dirname(e.log), exist_ok=True)
                    with open(e.log, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"event": event}) + "\n")
                if row:
                    current = dict(row, session_id=json.loads(kwargs["input"])["session_id"])
                    write_ledger(e, [current], mode="a")
                return subprocess.CompletedProcess(args[0], 0, b"", b"")
            subprocess.run = fake_run
            e.agent("test")
            return st(e.last())
        late = simulate("ledger_late")
        locked = simulate("ledger_lock_failed")
        absent = simulate()
        read_error = simulate(row={"round_key_status": "read_error", "round_key": None})
        check("R13 new ledger rows distinguish late, lock failure, absence and read_error",
              previous == ("ok", "work/r1") and late == ("ledger_late", None)
              and locked == ("ledger_lock_failed", None) and absent == ("no_new_ledger_row", None)
              and read_error == ("read_error", None), str((previous, late, locked, absent, read_error)))
    finally:
        subprocess.run = real_run
        e.close()


def r14_regression_cases(config_delay=0):
    import msvcrt
    e = Env("r14-ledger-replacement")
    real_run = subprocess.run
    driver = ("import importlib.util,json,sys,time; "
              "s=importlib.util.spec_from_file_location('guard',sys.argv[1]); "
              "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
              "time.sleep(float(sys.argv[2])); m.load_config(); "
              "m.CTX['mode']='ledger'; m.CTX['tool']='Agent'; "
              "m.elapsed=lambda:float(sys.argv[3]); m.ledger(json.loads(sys.stdin.buffer.read()))")
    clock_value = 0.0
    def fixed_clock(args, **kwargs):
        return real_run([PY, "-I", "-B", "-c", driver, HOOK, str(config_delay), str(clock_value)], **kwargs)
    subprocess.run = fixed_clock
    try:
        old = {"v": 2, "t": 1.0, "round_key": "old/x", "round_key_status": "ok", "padding": "x" * (4 * 1024 * 1024)}
        write_ledger(e, [old])
        e.agent(header("work/r3", [e.target]))
        actual = st(e.last())
        check("R14 new row survives ledger compaction", actual == ("ok", "work/r3")
              and os.path.getsize(e.ledger) < 100000, str(actual))

        def fill_log():
            os.makedirs(os.path.dirname(e.log), exist_ok=True)
            line = json.dumps({"event": "old", "padding": "x" * 200}) + "\n"
            with open(e.log, "w", encoding="utf-8") as f:
                f.write(line * (1024 * 1024 // len(line) + 2))

        fill_log()
        os.makedirs(os.path.dirname(e.state), exist_ok=True)
        fd = os.open(e.state + ".lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            clock_value = 1.0
            e.agent(header("work/r4", [e.target]))
            locked = st(e.last())
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)
        lock_rotated = e.log_events()[0] != "old" and os.path.exists(e.log + ".1")
        check("R14 lock failure after log replacement", locked == ("ledger_lock_failed", None) and lock_rotated,
              str((locked, lock_rotated)))

        fill_log()
        clock_value = 1.0
        e.agent(header("work/r5", [e.target]))
        late = st(e.last())
        late_rotated = e.log_events()[0] == "ledger_late" and os.path.exists(e.log + ".1")
        check("R14 late write after log replacement", late == ("ledger_late", None) and late_rotated,
              str((late, late_rotated)))
    finally:
        subprocess.run = real_run
        e.close()


def r15_regression_cases():
    e = Env("r15-input-and-ledger")
    try:
        e.agent(header("work/r1", [e.target]))
        good = st(e.last())
        results = []
        for mode in ("ledger", "auto"):
            for raw in (b"[]", b"null"):
                e.agent(header("work/r1", [e.target]))
                before = e.ledger_lines()
                response = e._exec(mode, raw)
                results.append((st(e.last()), response["code"], e.ledger_lines() == before))
        check("R15 non-object input clears previous result", good == ("ok", "work/r1")
              and results == [(("no_new_ledger_row", None), 0, True)] * 4, str((good, results)))
        write_ledger(e, [None])
        filtered = e.ledger_lines()
        e.agent(header("work/r2", [e.target]))
        row = st(e.last())
        check("R15 null ledger row does not hide current row", filtered == [] and row == ("ok", "work/r2"), str((filtered, row)))
        e.make("req.md", header("work/r3", [e.target]))
        command = r"node .\run-review.mjs --role red --request req.md --targets a.py"
        result = e.shell(command + '; Write-Output "it\u2019s done"')
        smart = (st(e.last()), kind(result))
        result = e.shell(command + '; Write-Output "its done"')
        plain = (st(e.last()), kind(result))
        check("R15 smart quote in output literal is unlisted", smart == (("unlisted", None), "warn")
              and plain == (("ok", "work/r3"), "pass"), str((smart, plain)))
    finally:
        e.close()


def r16_mutation_cases():
    # These mutations must make the underlying checks fail; their failures are expected here.
    real_run, real_check = subprocess.run, globals()["check"]
    captured = []
    def capture(case, cond, detail=""):
        captured.append((case, bool(cond), detail))
    def bad_child(args, **kwargs):
        try:
            data = json.loads(kwargs.get("input", b"{}"))
        except (ValueError, TypeError):
            data = {}
        if not isinstance(data, dict):
            path = kwargs["env"]["FIX_ROUND_GUARD_LEDGER"]
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"round_key_status": "ok", "round_key": "bad/injected"}) + "\n")
            return subprocess.CompletedProcess(args, 17, b"", b"")
        return real_run(args, **kwargs)
    try:
        globals()["check"] = capture
        subprocess.run = bad_child
        r15_regression_cases()
    finally:
        subprocess.run, globals()["check"] = real_run, real_check
    bad = next(ok for name, ok, _ in captured if name.startswith("R15 non-object"))
    check("R16 wrong child exit and added row are detected", not bad, str(bad))

    captured.clear()
    def deny_log_replace(args, **kwargs):
        if len(args) > 4 and args[3] == "-c" and "m.CTX['mode']='ledger';" in args[4]:
            args = list(args)
            mutation = ("_replace=m.os.replace; m.os.replace=lambda a,b: "
                        "(_ for _ in ()).throw(PermissionError('injected')) if a==m.LOG else _replace(a,b); ")
            args[4] = args[4].replace("m.CTX['mode']='ledger';", mutation + "m.CTX['mode']='ledger';")
        return real_run(args, **kwargs)
    try:
        globals()["check"] = capture
        subprocess.run = deny_log_replace
        r14_regression_cases()
    finally:
        subprocess.run, globals()["check"] = real_run, real_check
    rotated = [(name, ok) for name, ok, _ in captured if name in
               ("R14 lock failure after log replacement", "R14 late write after log replacement")]
    check("R16 failed log replacements are detected", len(rotated) == 2 and not any(ok for _, ok in rotated), str(rotated))


def main():
    before = snapshot_real()
    print(f"HOOK {HOOK}")
    for group in (header_cases, shell_cases, agent_cases, bundle_cases, count_cases, failure_cases, r3_cases, form_cases,
                  r4_cases, r5_cases, r6_cases, codex_cases, config_cases, fix_cases, single_review_cases, r7_regression_cases,
                  r9_regression_cases, r11_regression_cases, r12_regression_cases, r13_regression_cases, r14_regression_cases,
                  r15_regression_cases, r16_mutation_cases):
        try:
            group()
        except Exception as ex:  # even if one group stops in the test code, the other groups still run (counted as a failure)
            check(f"{group.__name__} stopped midway", False, repr(ex)[:200])
    notes = []
    found, changed = real_traces(before, notes)
    if changed:
        print("NOTE a real bundle list changed during the tests (may be a write by another process, so not counted as a failure): " + ", ".join(changed))
    for p, line in notes:
        print(f"NOTE a new line without traces in the real {os.path.basename(p)} during the tests (cannot be told apart from a write by another process, so not counted as a failure): {line}")
    scan_cases()
    check("0 no trace of the test process (test-session, frg- temp folder) in the real ledger, bundle lists, state and log", not found, ", ".join(found))
    fails = [c for c, ok, _ in RESULTS if not ok]
    for c in fails:  # so that, when a test is flaky, the failing test can be identified just above RESULT
        print(f"FAILED {c}")
    for c, why in SKIPS:
        print(f"SKIPPED {c}  [{why}]")
    print(f"RESULT pass={len(RESULTS) - len(fails)} fail={len(fails)}" + (f" skip={len(SKIPS)}" if SKIPS else ""))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    main()
