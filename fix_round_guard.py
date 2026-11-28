# fix-round-guard: stops an agent from repairing the same file again and again, in place, while that file keeps
# coming back as a review target.
#
# Idea: every review round of a piece of work names the files it reviewed. When a file has been a review target in
# two or more different rounds of the same work within the last 7 days, a further in-place edit is probably the same
# defect being patched round after round. The hook then asks for a written "bundle" declaration (the fix is planned
# as one change set) before it lets the edit through.
#
# Modes (first command-line argument), used as PreToolUse hooks. Input is the hook JSON on stdin.
#  ledger      tools PowerShell, Bash, Agent, Task. If the call starts a review, append one line to the ledger. Never
#              blocks. A review call that cannot be counted (see "Diagnostic" below) gets a non-blocking one-line
#              notice (additionalContext) instead.
#  check       tools Edit, Write, MultiEdit, NotebookEdit, and Codex apply_patch (tool_input.command holds the whole
#              patch). If the file to edit was a review target in two or more different rounds of the same work within
#              the last 7 days and has no bundle evidence (below), the first attempt on that file passes with a
#              notice and the second attempt is denied. Attempts are counted per file in the state file; evidence
#              resets the count to 0. A new round (a round value that is new for that file, or the same value used again
#              after it left the 7-day window) or a new bundle unit pointing at the file starts again at "notice once".
#              So one edit per round always gets a notice and passes; a second edit inside the same round is denied.
#              The time of a round is the first time of that round value's run of ledger lines in which no gap is
#              longer than 7 days. For apply_patch, every path on the `*** Update File: `, `*** Add File: `,
#              `*** Delete File: ` and `*** Move to: ` lines is judged, as Codex 0.167.1 reads them: the line is trimmed
#              at both ends, the marker ends with one blank, and the rest is the path as it is (a second leading blank
#              stays, a trailing blank does not; relative paths against cwd; dropped when cwd is not absolute; inside
#              an Update File hunk only a line starting at column 0 is a header). One file to deny denies the whole patch. No path found: pass.
#  check-warn  same judgment and counting as check, but never denies: it only warns where check would deny.
#  auto        picks ledger or check from the tool name (apply_patch is not picked).
#
# Review request header (first lines of the request file, or of an Agent prompt): only the lines from line 1 on that
# look like `name: value` with name review-round or review-target are the header. The first other line (an empty
# line too) ends it.
#   review-round: <work>/<round>   one line. The value is trimmed, runs of blanks become one blank, blanks around the
#                                  "/" are dropped, compared case-insensitively. With a "/", work and round must both be
#                                  non-empty (`/r2`, `work/` are diagnostic). Two or more review-round lines are
#                                  diagnostic.
#   review-target: <absolute path> several. Only the absolute path of an existing file is accepted (~, %USERPROFILE%,
#                                  $env:USERPROFILE are expanded, ~ and /c/ only at the start of a word, see
#                                  expand_home; one pair of ` ' " is stripped, text after the
#                                  closing quote is dropped). Relative paths and missing files are not accepted. If only
#                                  some lines are rejected the round is still counted and a notice names how many.
#   BOM: UTF-8, UTF-16 LE and BE are told apart. A decoding failure inside the header means "unknown" (diagnostic);
#   a broken byte after the header has ended is ignored. The header must end within the first 64KB of the file (of an
#   Agent prompt encoded as UTF-8).
# Round counting: the round key is the review-round value. The same value counts as one round even if the request
# files differ. Everything before the last "/" is the work; only different values inside the same work are counted
# against each other (reviews of different works are never merged). A value without "/" is its own work with one round.
# Diagnostic (written to the ledger with round_key null, not counted, one notice line): no header, no review-round
#   line, zero accepted targets, two or more review-round lines, empty work or round, an unreadable request file,
#   more than one request file, an Agent prompt with more than 400 path candidates, undecodable header, header
#   longer than 64KB, or a failed shell call with a review marker (unlisted). If the ledger cannot be written (lock wait 0.55s, 0.68s
#   deadline, write error) a "could not write" notice replaces the "counted" notice.
# Recognized review forms (PowerShell tool only):
#   The fixed grammar in match_review_form and match_review_suffix accepts one review on one line.
#   Resolve the request and any output files only after the grammar consumes the entire input.
#   On failure, search the raw shell input for a configured wrapper name or model pattern.
#   See README "Counted forms" for the complete syntax.
#   Agent and Task calls whose subagent_type is a key of review_agents (config). The header is taken from the very
#   beginning of the prompt, or else from the one absolute path in the prompt (drive, \\server\share or //server/share,
#   the same forms as ABS; an existing file, wrapped in ` ' " or a corner quote as a whole, a closing parenthesis also
#   ends a candidate) whose first line is a header line. Each ASCII name end within 400 characters after an unwrapped
#   path start is one candidate; more than 400 candidates in a prompt is diagnostic (too_many_paths).
# Bundle evidence (pass): in every file `*.md` under the bundles folder (names starting with a dot included), a line
#   that starts (after blanks and an optional list bullet - * +) with `open-bundle: <absolute path>`. One path per line,
#   up to the end of the line (wrapped: the wrapped text). `closed-bundle:` lines are not evidence but count as bundle
#   units. A unit id is list file + marker line + occurrence number of that line.
#   `- [YYYY-MM-DD] user-directed: <absolute path>` and `- [YYYY-MM-DD] urgent: <absolute path>` count as evidence when
#   the date is a real calendar date on or after the day of the first round.
#   Optional repo lists (config repo_lists): of the files matching a glob inside a repository root, the last name in text
#   order (not the newest), with a named `## section`; each top-level "- " bullet (with its indented continuation lines)
#   or line starting with "(" is an open item. An item that names the file (full path, or the repository-relative path or
#   a tail of it) is evidence. Text wrapped in ` " or corner quotes is one value: it names the file only from its start.
# Not compared: `*.md` directly inside the bundles folder, every file under the reviews folder (request files and result
#   records), files exempted by a repo list, and sessions whose working directory is listed in skip_cwd.
# Failure direction: "when in doubt, pass". In check, errors, read failures, config errors, lock failure and the 0.8s
#   limit exit 0 without output. ledger never blocks; when its lock or deadline fails it prints the "could not write"
#   notice if time remains (see "Diagnostic"). In check the output comes before the state write: if saving the attempt counter fails afterwards (logged as
#   state_error), the decision already printed stands and that attempt is not counted (with saving failing every time, the
#   notice repeats and nothing is denied). Saving first could deny without a notice ever having been seen. If the bundle lists cannot be read completely (enumeration, read, decoding failure, over 8MB, repo list
#   section missing, an empty list changed within 3 seconds) the count is not raised and the edit passes.
# Storage: one lock file (state file + .lock) serializes everything. check filters by the ledger outside the lock, then
#   re-reads ledger and bundle lists inside the lock; reading state, judging, printing and updating state are one critical
#   section. The ledger is appended only while holding the lock; above 4MB, lines older than 8 days are dropped. State is
#   written to a temp file and swapped in. A broken state file counts as empty. Only ledger lines with "v": 2 are counted.
# What the hook cannot see: see README ("Limits").
# Configuration: JSON file (default <home>/config.json; see load_config) and environment variables FIX_ROUND_GUARD_HOME,
#   _CONFIG, _LEDGER, _BUNDLES, _REVIEWS, _LOG, _STATE, _REPO_LISTS (JSON, overrides the config's repo_lists). Test-only:
#   _TEST_SLEEP (pause right after start), _TEST_SLEEP_OUTPUT (pause inside the lock before printing).
from collections import namedtuple

import codecs, datetime, fnmatch, hashlib, json, os, re, sys, threading, time

WARN_TIMES = 1           # Times to warn and pass on the same file. The attempt after that is denied.
WINDOW_DAYS = 7          # Window for counting rounds
KEEP_DAYS = 8            # Retention when rewriting the ledger (one day longer than the window)
IGNORE_DAYS = 30         # Lifetime of a state-file entry
ROUNDS_AT = 2            # Compare from this many rounds in the same work
TIME_LIMIT = 0.8         # Pass once this long has passed since script start (inside 1 second, Python startup included)
LOCK_UNTIL = 0.55        # Wait for the lock only until this time (seconds from start)
EMIT_BY = 0.68           # No output after this time (so that output and the state write finish within the time limit)
LEDGER_MAX = 4 * 1024 * 1024
LOG_MAX = 1024 * 1024
READ_CAP = 8 * 1024 * 1024   # Cap for reading bundle lists and the ledger. Over it counts as "cannot be confirmed".
LEDGER_CAP = 64 * 1024 * 1024
HEAD_CAP = 64 * 1024     # Cap for reading the request header. If the header does not end here, it is diagnostic.
FRESH_EMPTY = 3          # An empty bundle list changed within this many seconds is taken as being written, and the judgment is deferred

HOME = os.path.expanduser("~")
ENV = os.environ.get
APP_HOME = ENV("FIX_ROUND_GUARD_HOME") or os.path.join(HOME, ".config", "fix-round-guard")
LEDGER = ENV("FIX_ROUND_GUARD_LEDGER") or os.path.join(APP_HOME, "ledger.jsonl")
BUNDLES = ENV("FIX_ROUND_GUARD_BUNDLES") or os.path.join(APP_HOME, "bundles")
REVIEWS = ENV("FIX_ROUND_GUARD_REVIEWS") or os.path.join(APP_HOME, "reviews")  # request files and result records live here
LOG = ENV("FIX_ROUND_GUARD_LOG") or os.path.join(APP_HOME, "log.jsonl")
STATE = ENV("FIX_ROUND_GUARD_STATE") or os.path.join(APP_HOME, "state.json")
LOCK = STATE + ".lock"
CONFIG_FILE = ENV("FIX_ROUND_GUARD_CONFIG") or os.path.join(APP_HOME, "config.json")
# Settings below are the defaults. load_config() replaces them from CONFIG_FILE (see README, "Configuration").
# REPO_LISTS: optional extra places where a repository keeps its list of open bundles (a Markdown section).
#   {"root": repo folder, "glob": file pattern relative to root, "section": "## heading text",
#    "exempt": [folder\\name-pattern (fnmatch) or folder\\** (everything below), ...] files never compared}
REPO_LISTS = []
CONFIG_BAD = False
SKIP_CWD = []  # working directories whose sessions are never checked (for example an unattended maintenance job)
SHELL = {"PowerShell", "Bash"}
AGENTS = {"Agent", "Task"}
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
PATCH_TOOLS = {"apply_patch"}  # Codex (0.167.1). tool_input.command is the whole patch as one string.
# As in Codex 0.167.1 (apply-patch/src/parser.rs) each marker ends with one blank; the rest of the line is the path as it is.
PATCH_MARKS = ("*** Update File: ", "*** Add File: ", "*** Delete File: ", "*** Move to: ")
REVIEW_AGENTS = {"deep-reviewer": "deep", "red-team": "red"}  # subagent_type -> kind; the config may replace it
PS_SCRIPT = "run-review.ps1"     # file name of the PowerShell review script (config: ps_review_script)
NODE_SCRIPT = "run-review.mjs"   # file name of the node review script (config: node_review_script)
CODEX_FULL = None                # compiled codex_review_model, matched against the whole model value


def set_review_forms(ps, node, model):
    global PS_SCRIPT, NODE_SCRIPT, CODEX_FULL
    compiled = re.compile(model, re.I) if model else None
    PS_SCRIPT, NODE_SCRIPT = ps, node
    CODEX_FULL = compiled



# The value part is taken to the end with (.*), and the user of the match strips blanks at both ends with .strip(" \t"). `[ \t]*(.*?)[ \t]*$` grew with the square of the length on long runs of blanks inside the value
# (1 second for 16,000 blanks, and the regex holds the GIL so even the 0.8s timer cannot interrupt it).
HDR = re.compile(r"^(review-round|review-target)[ \t]*:(.*)$", re.I)
MARK = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?(open|closed)-bundle[ \t]*:(.*)$", re.I)
ESCAPE = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\[(\d{4}-\d{2}-\d{2})\][ \t]*(user-directed|urgent)[ \t]*:(.*)$", re.I)
WRAP = {"`": "`", "'": "'", '"': '"', "「": "」"}

STATUS_TEXT = {
    "no_header": "the request file has no review-round header, so this review is not counted as a round",
    "no_round": "the request header has no review-round line, so this review is not counted as a round",
    "bad_round": "the work or the round in the review-round value is empty (`/r2`, `work/`), so this review is not counted as a round",
    "no_targets": "the request header has no review-target line that names an existing file by absolute path, so this review is not counted as a round",
    "multiple_rounds": "the request header has more than one review-round line, so this review is not counted as a round",
    "undecodable": "the request header could not be read as text (encoding), so this review is not counted as a round",
    "header_too_long": "the request header does not end within 64KB, so this review is not counted as a round",
    "read_error": "the request file could not be read, so this review is not counted as a round",
    "no_request": "no request file with a header was found, so this review is not counted as a round",
    "multiple_requests": "more than one request file with a header was found, so this review is not counted as a round",
    "too_many_paths": "the prompt has more than 400 path candidates, so the request file could not be searched, and this review is not counted as a round "
                      "(put the request header at the very beginning of the prompt)",
}
UNLISTED_TEXT = "this shell call was not counted as a round. See the README's Counted forms table"
LEDGER_FAIL_TEXT = "the ledger could not be written (lock or time limit), so this review was not counted as a round"
FORM_HINT = (" Header form: from line 1, one `review-round: <work>/<round>` line and one "
             "`review-target: <absolute path>` line per target file.")
HEADER_STATUSES = {"no_header", "no_round", "bad_round", "no_targets", "multiple_rounds", "header_too_long"}  # these get the header-form hint
PARTIAL_TEXT = "request header review-target lines not accepted: {n} (absolute path of an existing file only). The round was counted with the remaining targets"

T0 = time.monotonic()
CTX = {"mode": "", "tool": "", "emitted": False}


class TooLarge(Exception):
    pass


class Undecodable(Exception):
    def __init__(self, msg, prefix=None):
        super().__init__(msg)
        self.prefix = prefix  # text decoded up to the broken position (None if that was not possible)


# ---------- Common ----------

def elapsed():
    return time.monotonic() - T0


def log(event, **kw):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        try:
            if os.path.getsize(LOG) > LOG_MAX:
                os.replace(LOG, LOG + ".1")
        except OSError:
            pass
        rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, "mode": CTX["mode"],
               "tool": CTX["tool"], "ms": int(elapsed() * 1000)}
        rec.update(kw)
        line = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0))
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except Exception:
        pass


def on_timeout():
    # Finish without file I/O (so that the time limit holds even if the log storage stalls).
    os._exit(0)


def emit(out):
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    CTX["emitted"] = True


def norm(p):
    # Comparison key: absolute path, with short names (8.3) and links resolved, and case and / \ unified.
    p = os.path.expanduser(str(p).strip())
    try:
        p = os.path.realpath(p)
    except Exception:
        p = os.path.abspath(p)
    return os.path.normcase(os.path.normpath(p))


def under(key, folder):
    # Is the comparison key inside the normalized folder? A drive or share root keeps its trailing \ after norm ("p:\"), so it is stripped first.
    return key.startswith(folder.rstrip("\\") + "\\")


def is_file(p):
    try:
        return os.path.isfile(p)
    except Exception:
        return False


def is_dir(p):
    try:
        return os.path.isdir(p)
    except Exception:
        return False


def h8(s):
    return hashlib.sha1(str(s).encode("utf-8", "replace")).hexdigest()[:8]


# ~ and the Bash form /c/ are rewritten only at the start of a word: at the start of the text, or after a blank, a quote, or one of ( = , ; | < > [ 「
# (~ also after a colon, as in "path:~/x"). Inside a word ("C:/<folder>/a/x.py", "C:/x-/a/y") the text is a path element and stays as it is.
WORD_START = "\\s'\"`(=,;|<>\\[\u300c"
HOME_FORMS = re.compile(r"\$\{env:USERPROFILE\}|\$env:USERPROFILE|%USERPROFILE%|\$\{?HOME\}?(?=[\\/])"
                        r"|(?<![^" + WORD_START + r":])~(?=[\\/])", re.I)
MSYS_DRIVE = re.compile(r"(?<![^" + WORD_START + r"])/([A-Za-z])/(?=[A-Za-z0-9_.])")
# The start of an absolute path is defined once here; ABS (one value) and PATH_START (search inside a text) are both built from it,
# so that a path form accepted in a header line is also found in an Agent prompt.
DRIVE_HEAD = r"[A-Za-z]:[\\/]"
UNC_HEAD = r"[\\/]{2}[^\\/\s]+[\\/][^\\/\s]"  # \\server\share or //server/share
ABS = re.compile(r"^(?:" + DRIVE_HEAD + "|" + UNC_HEAD + ")")
# In a text, a drive must not follow a name character, and a UNC start must not follow a name character, a slash or a colon
# (so the // of https://host/... is not a path).
PATH_START = re.compile(r"(?<![A-Za-z0-9_])(?=" + DRIVE_HEAD + r")|(?<![\\/:A-Za-z0-9_])(?=" + UNC_HEAD + ")")


def expand_home(text):
    text = HOME_FORMS.sub(lambda m: HOME, text)
    return MSYS_DRIVE.sub(lambda m: m.group(1).upper() + ":/", text)


def unwrap(s):
    # Strip one pair of wrapping characters. None if there is only an opening character. Text after the wrapper is dropped ("open bundle: `path` (memo)").
    s = s.strip()
    if s and s[0] in WRAP:
        close = s.find(WRAP[s[0]], 1)
        return s[1:close].strip() if close > 0 else None
    return s


def abs_path(value):
    # One absolute path value (only home expansion and unwrapping). None if it is not an absolute path. Existence is not checked.
    v = unwrap(value or "")
    if not v:
        return None
    v = expand_home(v)
    return v if ABS.match(v) else None


def decode(raw, final=True):
    # Decode strictly, telling BOMs apart. Failure is Undecodable. With final=False, a character cut off at the end is dropped.
    if raw.startswith(b"\xef\xbb\xbf"):
        enc, raw = "utf-8", raw[3:]
    elif raw.startswith(b"\xff\xfe"):
        enc, raw = "utf-16-le", raw[2:]
    elif raw.startswith(b"\xfe\xff"):
        enc, raw = "utf-16-be", raw[2:]
    else:
        enc = "utf-8"
    try:
        return codecs.getincrementaldecoder(enc)("strict").decode(raw, final)
    except UnicodeDecodeError as e:
        try:
            prefix = codecs.getincrementaldecoder(enc)("strict").decode(raw[:e.start], False)
        except UnicodeDecodeError:
            prefix = None
        raise Undecodable(str(e)[:100], prefix)


def read_full(p, cap=READ_CAP):
    with open(p, "rb") as f:
        raw = f.read(cap + 1)
    if len(raw) > cap:
        raise TooLarge(p)
    return decode(raw)


def base(word):
    return str(word).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()


# ---------- Request header ----------

def round_norm(v):
    # Collapse blanks to one and drop blanks around / (`w / r1` and `w/r1` are the same value).
    return re.sub(r" ?/ ?", "/", " ".join(str(v).split())).casefold()


def may_be_header(frag):
    # Could the cut-off last fragment be the start of a header line? (If not, the header ended before it.)
    # If text other than blanks and a colon follows the name, as in "review-rounding notes", it cannot be a header line.
    f = frag.rstrip("\r").lower()
    return (not f or any(p.startswith(f) for p in ("review-round", "review-target"))
            or HEAD_START.match(f) is not None)


def work_of(rk):
    return rk.rsplit("/", 1)[0] if "/" in rk else rk


def round_ok(rk):
    # In the <work>/<round> form, both work and round must be non-empty (a value without / is all work).
    if "/" not in rk:
        return bool(rk.strip())
    w, r = rk.rsplit("/", 1)
    return bool(w.strip()) and bool(r.strip())


def parse_header(text, truncated=False):
    # Returns: {status, round, targets, rejected, ended}. With status ok, round and targets are present.
    # ended says whether the header ended because a non-header line was met.
    text = text.lstrip("﻿")
    lines = text.split("\n")
    tail = lines.pop() if truncated else None  # last fragment cut off at the cap or at a broken position
    rounds, round_lines, targets, rejected, ended, seen = [], 0, [], 0, False, False
    for ln in lines:
        ln = ln.rstrip("\r")
        m = HDR.match(ln)
        if not m:
            ended = True
            break
        seen = True
        k, v = m.group(1).lower(), m.group(2).strip(" \t")
        if k == "review-round":
            round_lines += 1
            if v.strip():
                rounds.append(round_norm(v))
        else:
            p = abs_path(v)
            if p and is_file(p):
                key = norm(p)
                if key not in targets:
                    targets.append(key)
            else:
                rejected += 1
    if not ended and tail is not None and not may_be_header(tail):
        ended = True  # if the cut-off fragment cannot be a header line ("# body"), the header ended before it
    res = {"round": None, "targets": targets, "rejected": rejected, "ended": ended}
    if not seen:
        res["status"] = "no_header"
    elif truncated and not ended:
        res["status"] = "header_too_long"
    elif round_lines > 1:
        res["status"] = "multiple_rounds"  # the contract is one review-round line (two lines with the same value, a line with an empty value included; two empty values also land here)
    elif not rounds:
        res["status"] = "no_round"
    elif not round_ok(rounds[0]):
        res["status"] = "bad_round"
    elif not targets:
        res["status"] = "no_targets"
    else:
        res["status"], res["round"] = "ok", rounds[0]
    return res


def header_from_file(p):
    try:
        with open(p, "rb") as f:
            raw = f.read(HEAD_CAP + 1)
    except OSError:
        return {"status": "read_error", "round": None, "targets": [], "rejected": 0}
    return header_from_bytes(raw)


def header_from_bytes(raw):
    # Header from the first bytes of a request (a file, or an Agent prompt encoded as UTF-8). The 64KB cap is in bytes for both.
    truncated = len(raw) > HEAD_CAP
    bad = {"status": "undecodable", "round": None, "targets": [], "rejected": 0}
    try:
        text = decode(raw[:HEAD_CAP], final=not truncated)
    except Undecodable as ex:
        # Broken bytes in the body after the header ended are not used to judge the header. The header is used only when it ended before the broken position.
        if ex.prefix is None:
            return bad
        res = parse_header(ex.prefix, truncated=True)
        return res if res["ended"] else bad
    return parse_header(text, truncated)


HEAD_START = re.compile(r"(?:review-round|review-target)[ \t]*(?::|$)", re.I)  # start of a header line (up to the colon), or cut off before the colon
HEAD_COLON = re.compile(r"(?:review-round|review-target)[ \t]*:", re.I)


def _loose_text(raw):
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", "ignore")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", "ignore")
    return raw[3:].decode("utf-8", "ignore") if raw.startswith(b"\xef\xbb\xbf") else raw.decode("utf-8", "ignore")


def looks_header(p):
    # Is this a file whose line 1 starts with a header line (the same form as the real header: the name, any number of blanks, a colon)? Used to pick the request file among the paths in a prompt.
    # Target files (images and the like) drop out here. Returns True, False, or None if unreadable (not known whether it is a request file).
    try:
        with open(p, "rb") as f:
            raw = f.read(4096)
            s = _loose_text(raw)
            if "\n" not in s and HEAD_START.match(s.rstrip("\r")) and not HEAD_COLON.match(s):
                raw += f.read(HEAD_CAP - len(raw))  # the blanks before the colon are long; look up to 64KB like the real header
                s = _loose_text(raw)
    except OSError:
        return None
    return HEAD_COLON.match(s) is not None


ENDCH = set("abcdefghijklmnopqrstuvwxyz0123456789_-)")


def prompt_files(text, max_stats=400):
    # Among the absolute paths in a prompt (drive, UNC), the files that really exist. A wrapped path is tried only as the whole wrapped text; otherwise, at each ASCII name end,
    # the text up to there is tried as it is (no folder listing and no prefix matching). The position just before a closing parenthesis is also an end candidate
    # (so that both "request(C:\...\req.md)" and "name (1).md" are accepted).
    # Returns: (file list, whether all were examined). If candidate checks exceed max_stats (which protects the time limit), not everything was examined.
    text = expand_home(text)
    out, stats = [], 0
    for m in PATH_START.finditer(text):
        s = m.start()
        opener = text[s - 1] if s > 0 else ""
        if opener in WRAP:
            close = text.find(WRAP[opener], s)
            if close > s:
                cand = text[s:close]
                stats += 1
                if stats > max_stats:
                    return out, False
                if is_file(cand):
                    out.append(cand)
            continue
        for e in range(s + 3, min(len(text), s + 400) + 1):
            prev, nxt = text[e - 1].lower(), text[e:e + 1].lower()
            if prev not in ENDCH:
                continue
            if nxt != ")" and nxt and (nxt in ENDCH or nxt in "\\/" or (nxt == "." and text[e + 1:e + 2].lower() in ENDCH)):
                continue
            stats += 1
            if stats > max_stats:
                return out, False
            cand = text[s:e]
            if is_file(cand):
                out.append(cand)
            if nxt in ("\n", "\r", "`", "'", '"', "|", "<", ">", "*", "?"):
                break
    return out, True


# ---------- PowerShell review forms ----------

SMART_QUOTES = re.compile("[‘’‚‛“”„‟]")
BARE_WORD = re.compile(r"[A-Za-z0-9_.\\/:=~$@-]+")
PREP_NAME = re.compile(r"\$(?:f|env:codex_home)(?==)", re.I)
REDIRECT = re.compile(r"(?:[0-9]+|\*)?>+(?:&[0-9]*)?")
SINGLE_QUOTED = re.compile(r"'(?:[^'\r\n]|'')*'")
DOUBLE_QUOTED = re.compile(r'"(?:[^"\r\n]|"")*"')
PATH_CHARS = re.compile(r'[\x00-\x1f<>:"|?*\[\]]')
# Windows PowerShell 5.1 takes bare numbers as values and preserves words like 1u as strings.
# Hexadecimal digits include d, so of the type suffixes only l can follow a hex literal.
NUMERIC_PATH = re.compile(
    r"(?:0x[0-9a-f]+l?|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e-?[0-9]+)?[ld]?)(?:kb|mb|gb|tb|pb)?", re.I
)
RESERVED_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])$", re.I)
DRIVE = re.compile(DRIVE_HEAD)
DECIMAL = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
POSITIVE_INT = re.compile(r"0*[1-9][0-9]*")
OUTPUT_WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*")
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
ReviewToken = namedtuple("ReviewToken", "kind value start end")
ReviewForm = namedtuple("ReviewForm", "kind how request outputs")


class Unlisted(Exception):
    pass


def scan_review_tokens(cmd):
    """Read the entire input, keeping punctuation and redirects distinct from values."""
    if SMART_QUOTES.search(cmd):
        raise Unlisted
    tokens = []
    i = 0
    in_array = False
    while i < len(cmd):
        c = cmd[i]
        if c in " \t":
            i += 1
            continue
        if c in "\r\n":
            if tokens and tokens[-1].kind == ",":
                raise Unlisted
            if cmd[i:] not in ("\n", "\r\n") or in_array:
                raise Unlisted
            i = len(cmd)
            break
        start = i
        pair = cmd[i:i + 2]
        if pair in ("&&", "||", "@'", '@"') or c in "{}#<`":
            raise Unlisted

        redirect = REDIRECT.match(cmd, i)
        if redirect:
            kind, value, i = "redir", redirect[0], redirect.end()
            if value not in (">", "2>", "2>&1", "*>") or not tokens:
                raise Unlisted
            if value == "2>&1" and i < len(cmd) and cmd[i] not in " \t\r\n|;":
                raise Unlisted
        elif c in "'\"":
            match = (SINGLE_QUOTED if c == "'" else DOUBLE_QUOTED).match(cmd, i)
            if not match:
                raise Unlisted
            kind, value, i = ("single" if c == "'" else "double"), match[0][1:-1].replace(c * 2, c), match.end()
            if kind == "double" and ("`" in value or "$(" in value):
                raise Unlisted
        elif pair == "@(":
            if in_array:
                raise Unlisted
            kind, value, i = pair, pair, i + 2
            in_array = True
        elif c == "(":
            raise Unlisted
        elif c == ")" and not in_array:
            raise Unlisted
        elif c in "&|;,)=":
            if c in ";|" and tokens and tokens[-1].kind == ",":
                raise Unlisted
            if c == ")":
                in_array = False
            kind, value, i = c, c, i + 1
        else:
            match = PREP_NAME.match(cmd, i) or BARE_WORD.match(cmd, i)
            if not match:
                raise Unlisted
            kind, value, i = "bare", match[0], match.end()
            if value.endswith("@") and cmd[i:i + 1] in ("'", '"'):
                raise Unlisted
        tokens.append(ReviewToken(kind, value, start, i))
    if in_array:
        raise Unlisted
    tokens.append(ReviewToken("end", "", i, i))
    return tokens


class ReviewMatch:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos]

    def take(self, kind):
        token = self.peek()
        if token.kind != kind:
            raise Unlisted
        # Adjacent pieces of an argument can have different semantics in PowerShell.
        if self.pos and token.start == self.tokens[self.pos - 1].end:
            prev = self.tokens[self.pos - 1].kind
            if kind in ("bare", "single", "double", "@(", "redir") and prev in ("bare", "single", "double", ")"):
                raise Unlisted
        self.pos += 1
        return token

    def at(self, value):
        token = self.peek()
        return token.kind == "bare" and token.value.lower() == value

    def word(self, value, *, exact=False):
        token = self.take("bare")
        if (token.value if exact else token.value.lower()) != value:
            raise Unlisted

    def optional(self, value, *, exact=False):
        if not self.at(value):
            return False
        self.word(value, exact=exact)
        return True

    def literal(self):
        token = self.peek()
        if token.kind not in ("bare", "single", "double"):
            raise Unlisted
        self.take(token.kind)
        if token.kind != "single" and "$" in token.value:
            raise Unlisted
        return token.value

    def path(self, *, quoted=False):
        token = self.peek()
        text = self.literal()
        if token.kind == "bare" and (quoted or text.startswith(("-", "@"))
                                     or re.match(r"(?:[0-9]|\.[0-9])", text)):
            # PowerShell can parse digit-leading and dot-digit-leading words as numbers.
            raise Unlisted
        if not review_path(text):
            raise Unlisted
        return text

    def array(self):
        self.take("@(")
        self.path(quoted=True)
        while self.peek().kind == ",":
            self.take(",")
            self.path(quoted=True)
        self.take(")")

    def effort(self):
        if self.literal().lower() not in EFFORTS:
            raise Unlisted

    def encoding(self):
        if self.literal().lower() != "utf8":
            raise Unlisted

    def positive_int(self):
        if not POSITIVE_INT.fullmatch(self.literal()):
            raise Unlisted


def review_path(text):
    """Allow drive-absolute paths and ordinary relative Windows paths."""
    rest = text[3:] if DRIVE.match(text) else text
    if not text or text.startswith(("\\", "/", "~\\", "~/")) or text == "~" or PATH_CHARS.search(rest):
        return False
    for part in re.split(r"[\\/]", rest):
        if part in ("", ".", ".."):
            continue
        # Win32 can strip trailing spaces and periods or treat a device name as a stream.
        if part.endswith((" ", ".")) or RESERVED_NAME.fullmatch(part.partition(".")[0].rstrip(" ")):
            return False
    return True


def script_file(path, name):
    return not path.endswith(("\\", "/")) and base(path) == name.lower()


def match_review_form(tokens):
    """Match one prepared or unprepared review and its complete suffix."""
    m = ReviewMatch(tokens)
    assigned_files = m.at("$f")
    codex_home = m.at("$env:codex_home")
    if assigned_files or codex_home:
        m.word("$f" if assigned_files else "$env:codex_home")
        m.take("=")
        if assigned_files:
            m.array()
        elif m.peek().kind != "single" or not DRIVE.match(m.path(quoted=True)):
            raise Unlisted
        m.take(";")

    kind = "red"
    if m.at("get-content") and not assigned_files:
        how = "codex"
        m.word("get-content")
        raw_first = m.optional("-raw")
        if raw_first and m.optional("-encoding"):
            m.encoding()
        m.optional("-literalpath")
        request = m.path()
        if not raw_first:
            m.optional("-raw")
            if m.optional("-encoding"):
                m.encoding()
        m.take("|")
        m.word("codex")
        m.word("exec", exact=True)
        m.word("--model", exact=True)
        model_token = m.peek()
        model = m.literal()
        if (not model or model.startswith(("-", "@")) or '"' in model or not CODEX_FULL or not CODEX_FULL.fullmatch(model)
                or (model_token.kind == "bare" and NUMERIC_PATH.fullmatch(model))):
            raise Unlisted
        if m.optional("-c", exact=True):
            key, _, value = m.literal().partition("=")
            if key != "model_reasoning_effort" or value not in EFFORTS:
                raise Unlisted
        if m.optional("--sandbox", exact=True) and m.literal() != "read-only":
            raise Unlisted
        m.optional("--skip-git-repo-check", exact=True)
        if m.optional("--cd", exact=True) and m.path().startswith("-"):
            raise Unlisted
        m.word("-", exact=True)
    elif m.at("node") and not assigned_files and not codex_home:
        how = NODE_SCRIPT
        m.word("node")
        script = m.path()
        if script.startswith("-") or script.endswith(("\\", "/")) or base(script) != NODE_SCRIPT.lower():
            raise Unlisted
        m.word("--role", exact=True)
        kind = m.literal()
        if kind not in ("deep", "red"):
            raise Unlisted
        if m.optional("--root", exact=True) and m.path().startswith("-"):
            raise Unlisted
        m.word("--request", exact=True)
        request = m.path()
        m.word("--targets", exact=True)
        if request.startswith("-") or m.path().startswith("-"):
            raise Unlisted
        if m.optional("--effort", exact=True) and m.literal() not in EFFORTS:
            raise Unlisted
        m.optional("--no-opus-retry", exact=True)
        if m.optional("--call-timeout-min", exact=True):
            m.positive_int()
        if m.optional("--max-usd", exact=True):
            amount = m.literal()
            if not DECIMAL.fullmatch(amount) or not 0 < float(amount) < float("inf"):
                raise Unlisted
    else:
        how = PS_SCRIPT
        called = m.peek().kind == "&"
        if called:
            m.take("&")
        if codex_home or (not called and m.peek().kind != "bare") or not script_file(m.path(), PS_SCRIPT):
            raise Unlisted
        m.word("-files")
        if assigned_files:
            m.word("$f")
        elif m.peek().kind == "@(":
            m.array()
        else:
            m.path()
        m.word("-requirements")
        request = m.path()
        m.word("-root")
        m.path()
        m.word("-effort")
        m.effort()
        if m.optional("-outroot"):
            m.path()
    return ReviewForm(kind, how, request, match_review_suffix(m))


def match_review_suffix(m):
    outputs = []
    stdout = False
    if m.peek().kind == "redir":
        op = m.take("redir").value
        stdout = op in (">", "*>")
        if op != "2>&1":
            if m.at("$null"):
                m.word("$null")
            elif op == "*>" or m.peek().kind not in ("bare", "single", "double"):
                raise Unlisted
            else:
                outputs.append(m.path())
                if op == ">" and m.peek().kind == "redir" and m.peek().value == "2>&1":
                    m.take("redir")
        if m.peek().kind == "redir":
            raise Unlisted

    if m.peek().kind == "|":
        if stdout:
            raise Unlisted
        m.take("|")
        if m.optional("select-object"):
            if not m.optional("-first"):
                m.word("-last")
            m.positive_int()
        elif m.optional("out-null"):
            pass
        elif m.at("out-file") or m.at("tee-object"):
            out_file = m.optional("out-file")
            if out_file:
                m.optional("-filepath")
            else:
                m.word("tee-object")
                m.word("-filepath")
            token = m.peek()
            if token.kind not in ("bare", "single", "double") or (token.kind == "bare" and token.value.startswith("-")):
                raise Unlisted
            outputs.append(m.path())
            if out_file and m.optional("-encoding"):
                m.encoding()
        else:
            raise Unlisted

    if m.peek().kind == ";":
        m.take(";")
        if m.optional("write-output"):
            token = m.peek()
            value = m.literal()
            if token.kind == "bare" and not OUTPUT_WORD.fullmatch(value):
                raise Unlisted
        elif m.optional("exit"):
            m.word("$lastexitcode")
        else:
            token = m.take("double")
            if token.value.lower() != "exit=$lastexitcode":
                raise Unlisted
    m.take("end")
    return outputs


def resolve_review_paths(form, cwd):
    # Resolve relative file values against the tool's working directory. Existing
    # links need an identity check as well as a comparison of normalised paths.
    if not ABS.match(cwd) or "\x00" in cwd:
        cwd = ""
    outputs = []
    for value in form.outputs:
        if value != value.rstrip() or (not DRIVE.match(value) and not cwd):
            raise Unlisted
        path = os.path.join(cwd, value)
        if value.endswith(("\\", "/")) or is_dir(path):
            raise Unlisted
        outputs.append(path)
    if not DRIVE.match(form.request) and not cwd:
        return None
    request = os.path.join(cwd, form.request)
    if not is_file(request):
        return None
    key = os.path.normcase(os.path.realpath(request)) if outputs else None
    for path in outputs:
        try:
            same = key == os.path.normcase(os.path.realpath(path)) or os.path.samefile(request, path)
        except FileNotFoundError:
            continue
        except OSError:
            raise Unlisted
        if same:
            raise Unlisted
    return request


def mentions_review(cmd):
    low = cmd.casefold()
    if PS_SCRIPT.casefold() in low or NODE_SCRIPT.casefold() in low:
        return True
    if not CODEX_FULL:
        return False
    # Model-name characters form fragments; anchors are evaluated against each whole fragment.
    return any(CODEX_FULL.fullmatch(word) for word in re.findall(r"[A-Za-z0-9._-]+", cmd))



def shell_review(cmd, tool, cwd):
    if tool != "PowerShell":
        return None
    try:
        form = match_review_form(scan_review_tokens(cmd))
        request = resolve_review_paths(form, cwd)
    except Unlisted:
        return None
    return {"kind": form.kind, "how": form.how, "src": ("file", request) if request else None,
            "status": "ok" if request else "unlisted"}


def agent_call(ti):
    kind = REVIEW_AGENTS.get(str(ti.get("subagent_type") or ""))
    if not kind:
        return None
    prompt = str(ti.get("prompt") or "")
    call = {"kind": kind, "how": "agent", "src": None, "status": "no_request"}
    if HDR.match(prompt.lstrip("﻿").split("\n", 1)[0].rstrip("\r")):
        call["src"] = ("text", prompt)
        return call
    found, seen, unreadable = [], set(), False
    files, complete = prompt_files(prompt)
    for p in files:
        k = norm(p)
        if k in seen:
            continue
        seen.add(k)
        h = looks_header(p)
        if h is None:
            unreadable = True  # that file may be the second request file
        elif h:
            found.append(k)
    if len(found) > 1:
        call["status"] = "multiple_requests"
    elif unreadable:
        call["status"] = "read_error"
    elif not complete:
        call["status"] = "too_many_paths"  # there may be another request file among the paths not examined
    elif found:
        call["src"] = ("file", found[0])
    return call


# ---------- Lock and storage ----------

def lock_acquire(until=LOCK_UNTIL):
    try:
        import msvcrt
        os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    except Exception:
        return None
    busy = False
    while True:
        fd = None
        try:
            fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return fd
        except OSError:
            if fd is not None:
                os.close(fd)
            if not busy:
                busy = True
                log("lock_busy")  # another judgment holds the lock, so wait (recorded only when they overlap. The tests check that a wait happened)
        if elapsed() >= until:
            return None
        time.sleep(0.01)


def lock_release(fd):
    if fd is None:
        return
    try:
        import msvcrt
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except Exception:
        pass
    finally:
        os.close(fd)


T_FIELD = re.compile(rb'"t":\s*(-?[0-9.]+)')


def compact_ledger():
    # When the ledger is over the cap, drop only lines older than KEEP_DAYS and lines without a time, and rewrite it. Called only while holding the lock.
    # If it is also over the read cap (LEDGER_CAP), read only the last LEDGER_MAX (new lines are at the end). Lines within 7 days before that are lost, but
    # left alone, check could not read the ledger, every edit would pass, and the ledger would not shrink again.
    try:
        size = os.path.getsize(LEDGER)
    except FileNotFoundError:
        return
    if size <= LEDGER_MAX:
        return
    cutoff = time.time() - KEEP_DAYS * 86400
    with open(LEDGER, "rb") as f:
        if size > LEDGER_CAP:
            f.seek(size - LEDGER_MAX - 1)
            raw = f.read()
            # Read one byte more before it: if the last LEDGER_MAX starts at the head of a line, keep the first line; if it starts in the middle of a line, drop it.
            raw = raw[1:] if raw[:1] == b"\n" else (raw.split(b"\n", 1)[1] if b"\n" in raw else b"")
            log("compact_tail", size=size)
        else:
            raw = f.read(LEDGER_CAP + 1)
    keep = []
    for line in raw.split(b"\n"):
        m = T_FIELD.search(line)
        try:
            if m and float(m.group(1)) >= cutoff:
                keep.append(line + b"\n")
        except ValueError:
            pass
    tmp = LEDGER + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(b"".join(keep))
        os.replace(tmp, LEDGER)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def append_ledger(data):
    # Returns: whether it was written to the ledger. False if it could not be (the caller emits the "could not write" notice).
    try:
        os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    except OSError as e:
        log("ledger_error", error=repr(e)[:200])
        return False
    fd = lock_acquire()
    if fd is None:
        log("ledger_lock_failed")
        return False
    try:
        if elapsed() >= EMIT_BY:
            log("ledger_late")
            return False
        try:
            with open(LEDGER, "rb") as f:
                f.seek(-1, 2)
                if f.read(1) != b"\n":
                    data = b"\n" + data  # if the end is half a line, the new line would stick to it and both would break, so break the line first
        except OSError:
            pass  # no ledger yet, or an empty ledger
        if elapsed() >= EMIT_BY:
            log("ledger_late")  # the deadline passed between the reads of the end (look once more just before writing)
            return False
        try:
            with open(LEDGER, "ab") as f:
                f.write(data)
        except OSError as e:
            log("ledger_error", error=repr(e)[:200])
            return False
        # The rewrite is done after the append (even if it is slow and hits the time limit, the new line is already in the ledger. The rewrite swaps in a temp file).
        try:
            compact_ledger()
        except OSError as e:
            log("compact_error", error=repr(e)[:200])
        return True
    finally:
        lock_release(fd)


def read_state():
    # Returns: (state, memo). A broken file becomes an empty state, and a broken entry drops only that entry. Entries older than 30 days are also dropped.
    # Broken entry: t is not a number, n is not a JSON integer >= 0 (1.5, "1" and true included), or rounds or units is missing or is not a list of strings.
    try:
        with open(STATE, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return {"files": {}}, "ok"
    try:
        st = json.loads(raw.decode("utf-8")) if raw.strip() else {"files": {}}
        if not isinstance(st, dict) or not isinstance(st.get("files"), dict):
            raise ValueError("shape")
    except Exception:
        return {"files": {}}, "state_broken"
    now, files = time.time(), {}
    for k, v in st["files"].items():
        try:
            t = v.get("t") if isinstance(v, dict) else None
            if type(t) in (int, float) and now - t <= IGNORE_DAYS * 86400:  # the text "123.4" and true are not numbers
                n = v.get("n")
                # An entry without rounds or units is also a broken entry (filling it with an empty list would make a file with no bundle units get denied without a notice).
                if type(n) is int and n >= 0 and all(isinstance(v.get(x), list) and all(isinstance(y, str) for y in v[x])
                       for x in ("rounds", "units")):
                    files[k] = v
        except Exception:
            pass
    return {"files": files}, "ok"


def write_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(json.dumps(st, ensure_ascii=False).encode("utf-8"))
        os.replace(tmp, STATE)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


# ---------- ledger ----------

def call_header(call):
    if not call["src"]:
        return {"status": call["status"], "round": None, "targets": [], "rejected": 0}, None
    typ, v = call["src"]
    if typ == "file":
        return header_from_file(v), norm(v)
    # Same bytes rule as a file. Cutting to HEAD_CAP + 1 characters first keeps the encoding short (a character is at least one byte).
    return header_from_bytes(v[:HEAD_CAP + 1].encode("utf-8", "surrogatepass")), "inline:" + call["how"]


def capital(text):
    return text[:1].upper() + text[1:]


def ledger(data):
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    if not isinstance(ti, dict):
        return
    cwd = str(data.get("cwd") or "")
    if tool in SHELL:
        cmd = str(ti.get("command") or "")
        call = shell_review(cmd, tool, cwd) or {"kind": "unknown", "how": "unknown", "src": None, "status": "unlisted"}
        h, req = call_header(call)
        if h["status"] != "ok":
            if not mentions_review(cmd):
                return
            h["status"] = "unlisted"
    elif tool in AGENTS:
        call = agent_call(ti)
        if not call:
            return
        h, req = call_header(call)
    else:
        return

    status = h["status"]
    ok = status == "ok"
    rec = {"v": 2, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "t": round(time.time(), 3),
           "session_id": str(data.get("session_id") or ""), "cwd": cwd, "kind": call["kind"], "tool": tool,
           "how": call["how"], "request": req, "round_key": h["round"] if ok else None,
           "round_work": work_of(h["round"]) if ok else None, "round_key_status": status,
           "targets": h["targets"] if ok else [], "rejected_targets": h.get("rejected", 0)}
    if status == "unlisted":
        rec["form_note"] = "unlisted"
    if data.get("agent_id"):
        rec["agent_id"] = str(data.get("agent_id"))

    notice, hint = "", False
    if status == "unlisted":
        notice = UNLISTED_TEXT
    elif not ok:
        notice = STATUS_TEXT.get(status, "this review is not counted as a round")
        hint = status in HEADER_STATUSES
    elif h.get("rejected"):
        notice, hint = PARTIAL_TEXT.format(n=h["rejected"]), True
    if not append_ledger((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")):
        notice = f"{notice}. {LEDGER_FAIL_TEXT}" if notice and not ok else LEDGER_FAIL_TEXT
    if notice and elapsed() < EMIT_BY:
        emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                     "additionalContext": "[fix-round-guard] " + capital(notice) + "." + (FORM_HINT if hint else "")}})


# ---------- check ----------

def rounds_for(key, now):
    # {work: {round: start time}} of the reviews that contain the file. Only rounds with a line within the last 7 days are included. Only lines with v 2 and round_key_status ok
    # are counted. The start time is the time of the first line of the run of lines of that round value in which neighbouring lines are 7 days apart or less (there was always a line inside the window meanwhile).
    # A value that was empty for more than 7 days and then written again starts from the first line after that. This is used instead of the first line inside the window so that when one old line leaves the window,
    # the same round is not taken as a new round (the state key uses this time).
    needle = json.dumps(key, ensure_ascii=False)[1:-1]
    try:
        with open(LEDGER, "rb") as f:
            raw = f.read(LEDGER_CAP + 1)
    except FileNotFoundError:
        return {}
    if len(raw) > LEDGER_CAP:
        raise TooLarge(LEDGER)
    times = {}
    # Lines are split only on \n (splitlines also splits on characters like U+2028 inside JSON strings).
    for line in raw.decode("utf-8", "replace").split("\n"):
        if needle not in line:
            continue
        try:
            r = json.loads(line)
            t = float(r.get("t") or 0)
        except Exception:
            continue
        if not isinstance(r, dict) or r.get("v") != 2 or r.get("round_key_status") != "ok":
            continue
        if now - t < -60:
            continue  # a line with a future time
        rk = r.get("round_key")
        if not isinstance(rk, str) or not rk:
            continue
        rk = round_norm(rk)
        if key not in [str(x) for x in (r.get("targets") or [])]:
            continue
        times.setdefault(rk, []).append(t)
    works, win = {}, WINDOW_DAYS * 86400
    for rk, ts in times.items():
        ts.sort()
        if now - ts[-1] > win:
            continue  # no line inside the window
        i = len(ts) - 1
        while i > 0 and ts[i] - ts[i - 1] <= win:
            i -= 1
        works.setdefault(work_of(rk), {})[rk] = ts[i]
    return works


PATHCH = set("abcdefghijklmnopqrstuvwxyz0123456789_-")


SPAN_OPEN = {"`": "`", '"': '"', "「": "」"}  # wrappers of one value in a repo list item (not ', which is also an apostrophe in prose)


def wrapped_spans(low):
    # (repo lists only) [(start, end)] of the text inside each pair of wrappers on one line, read from left to right.
    out, i, n = [], 0, len(low)
    while i < n:
        c = low[i]
        if c in SPAN_OPEN:
            k = low.find(SPAN_OPEN[c], i + 1)
            nl = low.find("\n", i + 1)
            if k > i and (nl < 0 or k < nl):
                out.append((i + 1, k))
                i = k + 1
                continue
        i += 1
    return out


def bounded(low, needle, after_backslash_ok, spans=()):
    # (repo lists only) Does the needle appear at a path element boundary? If a letter or digit (Hangul included), _, - or . comes before it, it is a longer name, so no
    # ("newconfig.md" is not "config.md"). After it, ASCII rules: alphanumerics, _, -, \ or ".alphanumeric" make it no; Hangul is taken as a postposition.
    # Inside a wrapped span (spans) the text is one value: the needle counts only at the start of the span ("`C:\a\old parser.py`" does not name parser.py).
    start = 0
    while True:
        i = low.find(needle, start)
        if i < 0:
            return False
        j = i + len(needle)
        b = low[i - 1] if i > 0 else ""
        a = low[j] if j < len(low) else ""
        inside = next(((s, e) for s, e in spans if s <= i < e), None)
        ok_b = not b or (b not in PATHCH and not b.isalnum() and b != "." and (after_backslash_ok or b != "\\"))
        if inside and (i != inside[0] or j > inside[1]):
            ok_b = False
        if a in PATHCH and a:
            ok_a = False
        elif a == ".":
            nxt = low[j + 1] if j + 1 < len(low) else ""
            ok_a = not (nxt and nxt in PATHCH)
        else:
            ok_a = a != "\\"
        if ok_b and ok_a:
            return True
        start = i + 1


def mentions(text, key, root):
    # (repo lists only) Does the item point at the file? By full path, or, for a file inside root, by the repository-relative path or a trailing part of it (file name included).
    low = expand_home(text).lower().replace("/", "\\")
    spans = wrapped_spans(low)
    if bounded(low, key, True, spans):
        return True
    if not root:
        return False
    if not under(key, root):
        return False
    b = root.rstrip("\\") + "\\"
    parts = [p for p in key[len(b):].split("\\") if p]
    for k in range(len(parts), 0, -1):
        if bounded(low, "\\".join(parts[-k:]), False, spans):
            return True
    return False


class SectionMissing(Exception):
    pass


def repo_list_file(spec):
    # The list file chosen by the repository (last by name). None if the folder or file is missing; other enumeration errors are raised as they are.
    d, pat = os.path.split(str(spec["glob"]).replace("/", "\\"))
    folder = os.path.join(spec["root"], d)
    try:
        names = sorted(n for n in os.listdir(folder) if fnmatch.fnmatch(n, pat))
    except FileNotFoundError:
        return None
    return os.path.join(folder, names[-1]) if names else None


def parse_repo(spec, path):
    # The named section of a repository list. Each top-level "- " bullet with its indented continuation lines, and each line starting with "(" (an appended line), is an item, and all are open.
    lines = read_full(path).splitlines()
    inside, found, items, cur = False, False, [], None
    for ln in lines:
        if ln.startswith("## "):
            if inside:
                break
            inside = ln[3:].strip() == spec["section"]
            found = found or inside
            continue
        if not inside:
            continue
        if ln.startswith("- ") or (ln.startswith("(") and ln.strip()):
            cur = [ln]
            items.append(cur)
        elif cur is not None and ln.startswith((" ", "\t")) and ln.strip():
            cur.append(ln)
        else:
            cur = None
    if not found:
        raise SectionMissing(spec["section"])
    name = os.path.basename(path)
    return [{"id": h8(name + "\n" + it[0]), "head": it[0][:80], "text": "\n".join(it)} for it in items]


def valid_date(s):
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def parse_bundle_lines(path, text, key, first_date):
    # One bundle list -> (evidence line or None, list of bundle unit IDs that point at the file).
    yes, units, occ = None, [], {}
    lp = norm(path)
    for ln in text.splitlines():
        m = MARK.match(ln)
        if m:
            p = abs_path(m.group(2).strip(" \t"))
            if p and norm(p) == key:
                line = ln.strip()
                c = occ.get(line, 0)
                occ[line] = c + 1
                units.append(h8(lp + "\n" + line + "\n" + str(c)))
                if m.group(1).lower() == "open" and not yes:
                    yes = ("open", line[:120])
            continue
        m = ESCAPE.match(ln)
        if m and valid_date(m.group(1)) and m.group(1) >= first_date:
            p = abs_path(m.group(3).strip(" \t"))
            if p and norm(p) == key and not yes:
                yes = ("escape", ln.strip()[:120])
    return yes, units


def bundle_check(key, first_date):
    # Check the pass evidence. Returns: (result yes|no|unknown, evidence or reason, list of unit IDs that point at the file, info on the lists read).
    unknown, units_hit = [], []
    places = {"bundles": 0, "repo": []}
    if CONFIG_BAD:
        return "unknown", [("config", "REPO_LISTS", "bad")], [], places
    try:
        entries = sorted(e.path for e in os.scandir(BUNDLES) if e.name.lower().endswith(".md") and e.is_file())
    except FileNotFoundError:
        entries = []
    except OSError as e:
        entries = []
        unknown.append(("enumerate", BUNDLES, repr(e)[:200]))
    yes = None
    for p in entries:
        places["bundles"] += 1
        try:
            text = read_full(p)
            # A list emptied just now may be being rewritten (after truncating, before writing the new content). A list has the repository path on its first line, so it is not empty.
            if not text.strip() and time.time() - os.path.getmtime(p) < FRESH_EMPTY:
                unknown.append(("empty", p, "fresh"))
                continue
        except Exception as e:
            unknown.append(("read", p, repr(e)[:200]))
            continue
        y, units = parse_bundle_lines(p, text, key, first_date)
        units_hit += units
        if y and not yes:
            yes = (p,) + y
    for spec in REPO_LISTS:
        try:
            root = norm(spec["root"])
            if not under(key, root):
                continue
            p = repo_list_file(spec)
            if not p:
                continue
            places["repo"].append(p)
            for u in parse_repo(spec, p):
                if mentions(u["text"], key, root):
                    units_hit.append(u["id"])
                    if not yes:
                        yes = (p, "repo", u["head"])
        except Exception as e:
            unknown.append(("repo", str(spec.get("root")), repr(e)[:200]))
    if yes:
        return "yes", yes, units_hit, places
    if unknown:
        return "unknown", unknown, units_hit, places
    return "no", None, units_hit, places


def _exempt_pattern(key, root, pat):
    pat = pat.replace("/", "\\")
    if pat.endswith("\\**"):
        return under(key, norm(os.path.join(root, pat[:-3])))
    d, name = os.path.split(pat)
    return os.path.dirname(key) == norm(os.path.join(root, d)) and fnmatch.fnmatch(os.path.basename(key),
                                                                                    os.path.normcase(name))


def exempt(key):
    # Edits that write bundles and review records are not compared (so that bundles and request files can be written even in a denied state).
    try:
        if os.path.dirname(key) == norm(BUNDLES) and key.endswith(".md"):
            return True
        if under(key, norm(REVIEWS)):
            return True
    except Exception:
        pass
    for spec in REPO_LISTS:
        try:
            for pat in spec.get("exempt") or [spec["glob"]]:
                if _exempt_pattern(key, spec["root"], pat):
                    return True
        except Exception:
            pass
    return False


def message(path, cwd, round_names, n_rounds, first_date, places, named=False):
    # named: put the file path at the start of the message (for when one call may touch several files, like apply_patch).
    today = time.strftime("%Y-%m-%d")
    name = os.path.basename(os.path.normpath(cwd)) if cwd else ""
    suggest = os.path.join(BUNDLES, (name or "<repository folder name>") + ".md")
    read = f"{os.path.join(BUNDLES, '*.md')} {places['bundles']} file(s)" + "".join(", " + p for p in places["repo"])
    rounds = ", ".join(round_names[:6]) + (" and more" if len(round_names) > 6 else "")
    which = f"This file ({path})" if named else "This file"
    msg = (f"[fix-round-guard] {which} was a review target in {n_rounds} rounds of the same work within the last {WINDOW_DAYS} days "
           f"(rounds {rounds}; ledger {LEDGER}). From the second round on, plan the fix as one bundle instead of patching it in place.\n"
           f"To go ahead, add this one line to a bundle list, at the start of the line (a leading \"- \" is allowed):\n"
           f"open-bundle: {path}\n"
           f"The list is usually {suggest} (read from: {read}); a new list file may start with the repository's absolute path on its first line.\n"
           f"If the user chose this edit themselves, or it is an emergency relief, write \"- [{today}] user-directed: {path}\" or "
           f"\"- [{today}] urgent: {path}\" instead (the date must be {first_date} or later).\n"
           f"Restoring a copy with Edit or Write after a failed check passes through this hook too, so write the line first.")
    if places["repo"]:
        msg += f"\nAn item in the open-items section of {places['repo'][-1]} that names this file counts as evidence too."
    return msg


WARN_TAIL = "\nA further attempt to edit this file will be blocked."
WARN_ONLY_TAIL = "\nThis would be blocked, but this installation only warns (check-warn). Write the bundle line first, then edit."
WARN_ONLY_FIRST_TAIL = "\nThis installation only warns: a further attempt passes with a notice, it is not blocked. Write the bundle line first, then edit."


def patch_paths(command, cwd):
    # File header lines in an apply_patch body -> absolute paths (in order of appearance). Relative paths are against cwd; they are dropped when cwd is not an absolute path.
    # Lines are split on \n and surrounding blanks and \r are stripped (the Codex parser also trims a header line). The path is the rest of the line after
    # the marker and its one blank, kept as it is ("*** Add File:  notes.md" is " notes.md"; "*** Add File:x" is not a header). Inside an Update File hunk
    # Codex trims only the end of a line, so a header there starts at column 0 and a line with a leading blank is a context line (file text such as
    # " *** Update File: README.md" is not a header). Comparing lines instead of using a regex keeps the time proportional to the length even for a large Add File patch.
    out, in_update = [], False
    base_ok = bool(ABS.match(cwd))
    for ln in command.split("\n"):
        if in_update and not ln.startswith("***"):
            continue
        s = ln.strip(" \t\r")
        if not s.startswith("*** "):
            continue
        for mk in PATCH_MARKS:
            if s.startswith(mk):
                p = s[len(mk):]
                if p and not ABS.match(p):
                    p = os.path.join(cwd, p) if base_ok else ""
                if p:
                    out.append(p)
                if mk != PATCH_MARKS[3]:  # Move to stays inside the Update File hunk
                    in_update = mk == PATCH_MARKS[0]
                break
    return out


def check(data, warn_only=False):
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    if not isinstance(ti, dict):
        return
    cwd = str(data.get("cwd") or "")
    if tool in EDITS:
        raws = [ti.get("file_path") or ti.get("notebook_path") or ""]
    elif tool in PATCH_TOOLS and isinstance(ti.get("command"), str):
        raws = patch_paths(ti["command"], cwd)
    else:
        return
    todo, seen = [], set()
    for raw in raws:
        if not raw:
            continue
        key = norm(raw)
        if key in seen or exempt(key):
            continue
        seen.add(key)
        todo.append((raw, key))
    if not todo:
        return
    if cwd and any(norm(cwd) == norm(d) for d in SKIP_CWD):
        return
    who = {"session_id": str(data.get("session_id") or ""), "agent": bool(data.get("agent_id"))}

    def hot_rounds(key, now):
        try:
            works = rounds_for(key, now)
        except Exception as e:
            log("ledger_unknown", file=key, error=repr(e)[:200])
            return None, None
        return works, {w: rs for w, rs in works.items() if len(rs) >= ROUNDS_AT}

    # Outside the lock, only filter by the ledger (most edits end here and never take the lock). The basis of the judgment (ledger, bundle lists, the base time of the 7-day window)
    # is taken again after the lock is held: so as not to miss rounds added or dropped from the window, or new bundles, while waiting.
    now0 = time.time()
    todo = [(raw, key) for raw, key in todo if hot_rounds(key, now0)[1]]
    if not todo:
        return
    fd = lock_acquire()
    if fd is None:
        for _, key in todo:
            log("state_lock_failed", file=key, **who)
        return
    try:
        now = time.time()
        st = note = None
        found = []  # files caught by a notice or a denial. Output happens once, so they are collected (apply_patch may touch several files).
        for raw, key in todo:
            works, hot = hot_rounds(key, now)
            if not hot:
                continue
            pairs = sorted((t, rk) for rs in hot.values() for rk, t in rs.items())
            round_names = [rk for _, rk in pairs]
            n_rounds = max(len(rs) for rs in hot.values())
            first_date = time.strftime("%Y-%m-%d", time.localtime(pairs[0][0]))
            res, info, units, places = bundle_check(key, first_date)
            if res == "unknown":
                log("bundle_unknown", file=key, rounds=round_names, reasons=info[:5], **who)
                continue
            if st is None:
                st, note = read_state()
            if res == "yes":
                log("bundle_ok", file=key, rounds=round_names, bundle=info[0], how=info[1], item=info[2], **who)
                if key in st["files"]:
                    st["files"].pop(key, None)
                    write_state(st)
                continue
            # The key for recounting is every round that contains the file together with each round's start time (rounds_for) (a new round of another work that has not reached two rounds,
            # and a round whose round value was written again after leaving the window, are both new rounds).
            rk = sorted(h8(k + "\n" + "%.3f" % t) for rs in works.values() for k, t in rs.items())
            uk = sorted(set(units))
            ent = st["files"].get(key)
            prev = 0
            if isinstance(ent, dict) and set(rk) <= set(ent.get("rounds") or []) and set(uk) <= set(ent.get("units") or []):
                prev = ent["n"]  # read_state keeps only integers >= 0
            found.append({"raw": raw, "key": key, "n": prev + 1, "rk": rk, "uk": uk, "round_names": round_names,
                          "n_rounds": n_rounds, "first_date": first_date, "places": places})
        if not found:
            return
        pause("FIX_ROUND_GUARD_TEST_SLEEP_OUTPUT")  # test only: simulate a timeout right before output
        if elapsed() >= EMIT_BY:
            for f in found:
                log("late", file=f["key"], attempt=f["n"], **who)
            return
        # For files in one patch, the path is added to the message (an Edit message is unchanged). If any file is to be denied, the whole patch is denied.
        named = tool in PATCH_TOOLS
        for f in found:
            f["msg"] = message(os.path.abspath(f["raw"]), cwd, f["round_names"], f["n_rounds"], f["first_date"],
                               f["places"], named)
            f["block"] = f["n"] > WARN_TIMES
        if not warn_only and any(f["block"] for f in found):
            emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": "\n\n".join(
                                             f["msg"] if f["block"] else f["msg"] + WARN_TAIL for f in found)}})
        else:
            emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n\n".join(
                f["msg"] + (WARN_ONLY_TAIL if f["block"] else WARN_ONLY_FIRST_TAIL if warn_only else WARN_TAIL)
                for f in found)}})
        for f in found:
            st["files"][f["key"]] = {"n": f["n"], "rounds": f["rk"], "units": f["uk"], "t": round(now, 3)}
        try:
            write_state(st)
        except Exception as e:
            log("state_error", error=repr(e)[:200])
        for f in found:
            event = ("warn_only" if warn_only else "deny") if f["block"] else "warn"
            log(event, file=f["key"], rounds=f["round_names"], first=f["first_date"], attempt=f["n"], state=note, **who)
    finally:
        lock_release(fd)


def pause(name):
    v = ENV(name)
    if v:
        time.sleep(float(v))


def _is_str_list(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _check_repo_lists(cfg):
    if not isinstance(cfg, list):
        raise ValueError("repo_lists is not a list")
    for s in cfg:
        if not isinstance(s, dict) or not all(isinstance(s.get(k), str) for k in ("root", "glob", "section")):
            raise ValueError("bad repo list spec")
        if "exempt" in s and not _is_str_list(s["exempt"]):
            raise ValueError("bad exempt")


def load_config():
    # Config file (JSON object; every key optional):
    #   review_agents       {"subagent_type": "kind", ...}   Agent/Task types that count as review calls
    #   ps_review_script    file name of the PowerShell review script (form 1)
    #   node_review_script  file name of the node review script (form 2)
    #   codex_review_model  regular expression for the model name of `codex exec` reviews (form 3); none: form 3 off
    #   skip_cwd            [folders] sessions started there are never checked
    #   repo_lists          see REPO_LISTS
    # FIX_ROUND_GUARD_REPO_LISTS (JSON) overrides repo_lists. A broken config sets CONFIG_BAD: defaults stay in effect
    # for the ledger, and check passes without counting ("when in doubt, pass").
    global REPO_LISTS, CONFIG_BAD, REVIEW_AGENTS, SKIP_CWD
    cfg = {}
    try:
        try:
            with open(CONFIG_FILE, "rb") as f:
                cfg = json.loads(f.read().decode("utf-8-sig"))
        except FileNotFoundError:
            cfg = {}
        if not isinstance(cfg, dict):
            raise ValueError("config is not an object")
        v = ENV("FIX_ROUND_GUARD_REPO_LISTS")
        lists = json.loads(v) if v else cfg.get("repo_lists", [])
        _check_repo_lists(lists)
        agents = cfg.get("review_agents", REVIEW_AGENTS)
        if not isinstance(agents, dict) or not all(isinstance(k, str) and isinstance(x, str) and x for k, x in agents.items()):
            raise ValueError("bad review_agents")
        ps = cfg.get("ps_review_script", PS_SCRIPT)
        node = cfg.get("node_review_script", NODE_SCRIPT)
        model = cfg.get("codex_review_model")
        if not (isinstance(ps, str) and ps and isinstance(node, str) and node) or (model is not None and not isinstance(model, str)):
            raise ValueError("bad script or model setting")
        model = model or None  # an empty string means none set; a wrong type (false, a number) is a broken config above
        skip = cfg.get("skip_cwd", [])
        if not _is_str_list(skip):
            raise ValueError("bad skip_cwd")
        set_review_forms(ps, node, model)
        REPO_LISTS, REVIEW_AGENTS, SKIP_CWD = lists, agents, skip
    except Exception as e:
        REPO_LISTS, CONFIG_BAD = [], True
        log("bad_config", error=repr(e)[:200])


def main():
    timer = threading.Timer(TIME_LIMIT, on_timeout)
    timer.daemon = True
    timer.start()
    mode = sys.argv[1] if len(sys.argv) > 1 else "auto"
    CTX["mode"] = mode
    load_config()
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig") or "{}")
    except Exception as e:
        log("bad_input", error=repr(e)[:200])
        return
    if not isinstance(data, dict):
        log("bad_input", error="not an object")
        return
    CTX["tool"] = str(data.get("tool_name") or "")
    pause("FIX_ROUND_GUARD_TEST_SLEEP")  # test only: simulate a timeout
    if mode == "auto":
        mode = "check" if CTX["tool"] in EDITS else "ledger"
    {"ledger": ledger, "check": check, "check-warn": lambda d: check(d, warn_only=True)}.get(mode, lambda d: None)(data)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("error", error=repr(e)[:300])
    sys.exit(0)
