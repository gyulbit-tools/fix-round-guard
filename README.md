# fix-round-guard

A hook for Claude Code and Codex that stops an agent from repairing the same file again and again while that file keeps coming back as a review target.

[한국어 README](README.ko.md)

## The problem

You run an agent on a piece of work. After each round of changes a reviewer (another agent, a red-team prompt, a review script) reads the code and reports defects. The agent fixes them, you review again, the agent fixes again. When the same file shows up as a review target in round 2, round 3, round 4, the fixes are usually patches on patches: each one repairs the last finding in place and leaves the cause alone.

fix-round-guard turns that pattern into a visible stop:

1. A `ledger` hook watches review calls. Each review names the files it reviewed. The hook appends one line per review to a ledger.
2. A `check` hook watches file edits. If the file about to be edited was a review target in **two or more different rounds of the same work within the last 7 days**, the first attempt passes with a notice, and the second attempt is denied. A new round of that file (or a new bundle unit) starts the count again with one notice.
3. The way through is a written declaration: a line `open-bundle: <absolute path>` in a bundle list file. It says "this file's fix is planned as one change set, not patched in place". The line is the evidence that lets the edit through.

It is a speed bump with a paper trail, not a gate you cannot get past: the person or agent decides what a bundle is. The hook only makes sure that, once a file has two rounds, the decision is written down before a second in-place edit inside the same round. One edit per round always gets through with a notice (see [Counting detail](#modes)).

## What it does and does not do

- It counts only reviews it can recognise (see [Which reviews are recognised](#which-reviews-are-recognised)). A review it does not recognise is not counted, and if a configured wrapper name or reviewer model pattern appears in the shell input, the hook records a diagnostic and gives a one-line notice.
- It checks only edits that go through the tools `Edit`, `Write`, `MultiEdit`, `NotebookEdit` and Codex `apply_patch`. A file written from a shell command is not seen.
- When in doubt it lets the edit pass. In the `check` mode any error, unreadable list, lock failure or more than 0.8 seconds of work ends in "pass, no output". The one exception there is an error while saving the attempt counter: that comes after the decision is printed, so the decision stands and the attempt is simply not counted (see [Limits](#limits)). The `ledger` mode never blocks; when its lock or time limit stops it from writing the ledger, it prints a notice that the review was not counted, if time remains.
- It is written for honest mistakes by an agent in a normal workflow. Input crafted to get around it is out of scope.

## Requirements

Python 3.8 or later on **Windows**. Tested on Python 3.14 only; for older versions only the syntax of the hook and the tests has been checked. The lock uses `msvcrt`, and paths are read as Windows paths (drive letters and UNC). See [Limits](#limits). No third-party packages.

## Install

```sh
git clone https://github.com/gyulbit-tools/fix-round-guard
```

Copy or keep `fix_round_guard.py` where the hooks can reach it, and register it as below. The data folder `~/.config/fix-round-guard/` (on Windows `%USERPROFILE%\.config\fix-round-guard\`) is created the first time the hook writes something (a ledger line, a state entry or a log entry), not on a plain edit that needs no judgement. Put a `config.json` there yourself if you want one.

### Claude Code

In `~/.claude/settings.json` (or a project's `.claude/settings.json`):

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "PowerShell|Bash|Agent|Task",
        "hooks": [ { "type": "command", "command": "python -I \"C:/path/to/fix_round_guard.py\" ledger", "timeout": 10 } ]
      },
      {
        "matcher": "Edit|Write|MultiEdit|NotebookEdit",
        "hooks": [ { "type": "command", "command": "python -I \"C:/path/to/fix_round_guard.py\" check", "timeout": 10 } ]
      }
    ]
  }
}
```

Use the Python that runs on your machine (`python`, `py -3`, or a full path). The hook reads the tool call JSON from stdin and prints the PreToolUse decision JSON when it has something to say.

### Codex

In `~/.codex/hooks.json`:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "apply_patch",
        "hooks": [ { "type": "command", "command": "python -I \"C:/path/to/fix_round_guard.py\" check-warn" } ]
      }
    ]
  }
}
```

Codex passes the whole patch in `tool_input.command`; the hook reads every `*** Update File:`, `*** Add File:`, `*** Delete File:` and `*** Move to:` line and judges each path (relative paths against `cwd`). As in Codex's own parser (0.167.1), the header line is first trimmed at both ends, the marker ends with one blank, and the rest is the path as it is: `*** Add File:  notes.md` names ` notes.md`, `*** Add File: notes.md ` names `notes.md` (the trailing blank goes with the trim), and `*** Add File:notes.md` is not a header. Inside an `*** Update File:` hunk only a line that starts at column 0 is a header; a line such as ` *** Update File: x` there is a context line of the file and is not judged. With `check-warn` Codex gets notices only; use `check` where you want Codex edits denied the same way as Claude Code's. Codex runs a non-managed hook only after you have trusted it: a new or changed hook is skipped until you review and trust it once, by running `/hooks` in the Codex CLI. The exception is a one-off run started with `--dangerously-bypass-hook-trust`, which skips the trust review and runs hooks you have not trusted. Codex records trust against a hash of the hook definition, so editing the `command` string in `hooks.json` means trusting it again. The docs do not say whether editing only the script file the command points to also requires re-trust; check `/hooks` after updating the script. See [Codex hooks](https://developers.openai.com/codex/hooks). The `ledger` mode is not wired for Codex: reviews that Codex itself starts are not recorded (see [Limits](#limits)).

## Review request header

The hook learns which round a review belongs to and which files it covers from the first lines of the review request, the text the reviewer is given. These lines must start at line 1:

```text
review-round: parser-rewrite/r2
review-target: C:\work\my-project\src\parser.py
review-target: C:\work\my-project\src\lexer.py

(blank line ends the header; the request text follows)
```

- `review-round: <work>/<round>`: one line. The part before the last `/` is the **work**, the whole value is the **round key**. Only different round keys inside the same work are counted against each other (`parser-rewrite/r1` and `parser-rewrite/r2` are two rounds of `parser-rewrite`; `other-task/r1` is a different work). A value without `/` is a work with a single round. Values are compared without regard to case, and runs of blanks count as one.
- `review-target: <absolute path>`: one line per reviewed file. Only the absolute path of a file that exists is accepted (`~`, `%USERPROFILE%` and `$env:USERPROFILE` are expanded, and so is the Bash form `/c/...`; `~` and `/c/` only at the start of a word, so a folder `a` in `C:/work/a/x.py` stays as it is; one pair of backticks or quotes around the path is removed). Lines that are not accepted are counted, the round is still recorded with the other targets, and the notice says how many were left out.
- The header ends at the first line that is not a header line (an empty line included). Two or more `review-round` lines, an empty work or round (`/r2`, `parser-rewrite/`), no accepted target, a header that does not end within 64 KB (counted in bytes; for a header at the start of an Agent prompt, in bytes of its UTF-8 encoding): the review is not counted. For a shell call, if a configured marker appears in the raw input, the hook writes a ledger row with `round_key: null` and prints a notice; the diagnostic uses `unlisted` and points to the Counted forms table; Agent and Task calls retain their header status.
- Both reviewers of the same round (for example a red-team and a second reviewer) should use the same `review-round` value. Request files may differ.
- UTF-8, UTF-8 with BOM, and UTF-16 with BOM are read.

For Agent and Task calls the header is taken from the very beginning of the prompt. If the prompt does not start with a header, the hook looks for one absolute path inside the prompt (a drive path, `\\server\share\...` or `//server/share/...`, the same forms as in a `review-target` line; the `//` of `https://` is not a path) that names an existing file whose first line is a header line, and reads the header there. A path that is not wrapped in quotes or backticks is tried at each ASCII name end within 400 characters, and a prompt with more than 400 such candidates is not searched at all: the review is a diagnostic one (`too_many_paths`, with a notice). A few long sentences right after unwrapped paths can reach that. Put the header at the very beginning of the prompt, or wrap the request path, when the prompt is long.

## Which reviews are recognised

### Counted forms

The hook counts one review per PowerShell tool call. The full input must match one line in the order shown below. Leading and trailing ASCII spaces and tabs and one final LF or CRLF are allowed. When a shell call cannot be counted and its raw input contains a configured wrapper filename or a match for the configured reviewer model pattern (including comments and quotes; model matches use whole model-name fragments), the hook writes one diagnostic row with `form_note: unlisted` and gives one non-blocking notice pointing to this table. Wrapper names ignore case. Model matching ignores case by default, with the pattern's inline flags taking precedence. Multiple reviews in one call produce the same single diagnostic. Run each separately and use the same `review-round` value to keep them in the same round.

| Review | Tool | Required order |
|---|---|---|
| Subagent | `Agent`, `Task` | `subagent_type` is a key of `review_agents`. The defaults are `deep-reviewer` and `red-team`. |
| PowerShell wrapper | `PowerShell` | `[&] SCRIPT -Files (P or ARRAY) -Requirements P -Root P -Effort E [-OutRoot P]` |
| Node wrapper | `PowerShell` | `node SCRIPT --role deep\|red [--root P] --request P --targets P [--effort E] [--no-opus-retry] [--call-timeout-min N] [--max-usd D]` |
| Codex stdin | `PowerShell` | `Get-Content [-LiteralPath] P [-Raw] [-Encoding U]` or `Get-Content -Raw [-Encoding U] [-LiteralPath] P`, followed by `\| codex exec --model M [-c model_reasoning_effort=E] [--sandbox read-only] [--skip-git-repo-check] [--cd P] -` |

`SCRIPT` is the path to the configured wrapper (`run-review.ps1` or `run-review.mjs` by default). A quoted PowerShell script path requires `&`. Use the full option names and separate each option from its value. `P` is a Windows drive-absolute or working-directory-relative path. An unquoted path uses only ASCII letters, digits, `_ . \ / : = ~ $ @ -`; it cannot contain `$`, start with `=`, `-` or `@`, or start with a digit or a dot followed by a digit. Quote other paths, for example `'req+v2.md'` and `'src\C++\main.cpp'`. A wrapper script path must end in its file name, without a trailing separator. Node paths and the Codex `--cd` path cannot begin with a hyphen even when quoted; prefix those with `.\`. A quoted hyphen-leading Codex request path (for example `'-req.md'`) is allowed. Spaces inside quoted paths are preserved. Variable expansions, wildcard characters (including `[` and `]`, even in quoted paths), home-relative prefixes, provider paths, drive-relative paths and reserved device names are outside the grammar. Resolving a relative request or output path requires an absolute working directory.

Smart quotes such as `’` (U+2019) anywhere in the shell input are outside the grammar, including inside quoted paths and output literals; a raw-input marker produces an `unlisted` diagnostic.

`ARRAY` is a non-empty one-line list of quoted paths such as `@('a.py', 'b.md')`. `E` is `low`, `medium`, `high`, `xhigh` or `max`. `U` is `utf8` in any letter case, bare or quoted. `M` must fully match the configured model pattern. Quote a numeric model name to preserve its spelling. `N` is a positive integer and `D` is a positive finite decimal.

| Position | Allowed |
|---|---|
| Before the review | For the PowerShell wrapper only, `$f = ARRAY;` with `-Files $f` in the call. For Codex only, `$env:CODEX_HOME = 'C:\codex-home';` with a single-quoted drive-absolute folder. Create request files in an earlier tool call. |
| Redirect after the review arguments | One of `> P`, `> P 2>&1`, `2> P`, `> $null`, `2> $null`, `2>&1`, `*> $null`. |
| Optional output pipeline | If stdout is not redirected, one of `Select-Object -First N`, `Select-Object -Last N`, `Out-Null`, `Out-File [-FilePath] P [-Encoding U]` or `Tee-Object -FilePath P`. |
| Optional last statement | One of `; Write-Output <literal>`, `; "EXIT=$LASTEXITCODE"` or `; exit $LASTEXITCODE`. A bare output literal begins with an ASCII letter, digit or underscore and can contain hyphens. |

Output paths that name the request or cannot be determined, unresolved request paths, and unsupported syntax prevent a shell call from being counted. When a configured marker is present, these produce the same `unlisted` diagnostic.

### Adapting the recognised forms

Without touching the code you can change, in the config file:

- `review_agents`: which subagent types are reviewers, and the kind (`deep` or `red`) written to the ledger;
- `ps_review_script`, `node_review_script`: the file names of the two wrappers;
- `codex_review_model`: a regular expression for the model name in `codex exec --model ...`. With none set, the Codex form is not recognised at all.

To support a different reviewer, update `match_review_form` and `match_review_suffix` for the grammar and `mentions_review` for diagnostics. See `form_cases`, `narrowed_cases` and `single_review_cases` in `tests/run_tests.py`.

## Optional reviewer integration

The hook does not run reviews and does not need any reviewer tool. Its only link to your reviewers is the ledger: the `ledger` mode appends a line when a tool call it recognises starts a review (see [Which reviews are recognised](#which-reviews-are-recognised)), and the `check` mode reads that ledger when an edit comes in.

- Without the integration (no reviewer subagent, no wrapper script, no `review-round` header anywhere), the ledger stays empty. No file has two review rounds, so `check` lets every edit through with no output, and `ledger` has nothing to record. Nothing breaks and nothing is blocked.
- With the integration, your reviewers feed the ledger. Start the review request with the header from [Review request header](#review-request-header), and either call a reviewer subagent whose `subagent_type` is a key of `review_agents`, or call a wrapper script or `codex exec` command in one of the counted forms. Rename the types, script file names or model pattern in the config file to match your own setup; this needs no code change.
- A review that has no valid header, or that does not match a counted form, is not counted. If its input mentions a configured wrapper name or model pattern, the hook records a diagnostic and prints a one-line notice instead of staying silent.

## Declaring a bundle

A bundle list is any `*.md` file in the bundles folder (`~/.config/fix-round-guard/bundles/` by default; names starting with a dot are read too). A line that begins (after optional blanks and a list bullet `-`, `*` or `+`) with

```text
open-bundle: C:\work\my-project\src\parser.py
```

is evidence for that file. One absolute path per line, up to the end of the line (or the text inside one pair of backticks or quotes). Example list:

```markdown
C:\work\my-project

## bundles
- open-bundle: C:\work\my-project\src\parser.py
- closed-bundle: C:\work\my-project\src\old_module.py
```

The first line (a repository path) is a convention, not a requirement. The hook shows the file name it suggests when it denies an edit.

Other lines it understands:

- `closed-bundle: <absolute path>` is not evidence, but it is a bundle **unit** for that file: a new unit starts the "notice once" cycle again (see below).
- `- [YYYY-MM-DD] user-directed: <absolute path>` and `- [YYYY-MM-DD] urgent: <absolute path>` are evidence for a person's own decision or an emergency relief. The date must be a real calendar date on or after the day of the file's first counted round.

### Optional: bundle lists kept in a repository

If a project already keeps "open items" in a Markdown file, `repo_lists` in the config lets the hook read that instead:

```json
{ "root": "C:/work/my-project", "glob": "docs/open-items-[0-9][0-9][0-9][0-9]-[0-9][0-9].md",
  "section": "Open items", "exempt": ["docs\\open-items-*.md"] }
```

Of the files matching `glob` (the folder part is literal, the file name part is an `fnmatch` pattern), the last name in text order is read, in the `## Open items` section. That is not always the newest file: `open-items-9.md` comes after `open-items-10.md`, so put fixed-width dates or numbers in the names, as in the example. Each top-level `- ` bullet with its indented continuation lines, and each line that starts with `(`, is an open item. An item that names the file (full path, or the path relative to `root`, or a tail of it that includes the file name) is evidence. Text inside backticks, double quotes or corner quotes is read as one value and names the file only from its start: `` `C:\work\archive\old parser.py` `` does not name `C:\work\src\parser.py`, while `` `src\parser.py` `` and `parser.py` in plain text do. `exempt` lists files of that repository that are never compared (the list file itself and similar record files).

## Modes

The first command-line argument is the mode:

| Mode | Tools | Behaviour |
|---|---|---|
| `ledger` | `PowerShell`, `Bash`, `Agent`, `Task` | If the call starts a recognised review, append one line to the ledger. Never blocks. Prints a notice when a review could not be counted. |
| `check` | `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `apply_patch` | Judge the file(s) as described above: notice on the first attempt, deny from the second. |
| `check-warn` | same | The same judgement and counting, but never denies. A notice says the attempt would have been denied. |
| `auto` | any | `check` for the edit tools, `ledger` otherwise (`apply_patch` is not picked: use `check` or `check-warn` for it). One hook entry for everything. |

Counting detail for `check`:

- The attempt counter is kept per file in the state file. Evidence (an `open-bundle` line, and so on) resets it to 0.
- The counter starts again at "notice once" when the file gets a new round (a round key that is new for that file, or the same key used again after it left the 7-day window) or a new bundle unit (an open or closed bundle line for the file, or a new item in a repo list).
- Edits to the bundle lists themselves (`*.md` directly in the bundles folder) and to everything under the reviews folder (`~/.config/fix-round-guard/reviews/`, a place for request files and result records) are never compared, so a blocked agent can still write its bundle line.
- Sessions whose working directory is exactly one of the folders in `skip_cwd` are never checked.

## What a notice looks like

The first edit of a file that was reviewed in two rounds:

```text
[fix-round-guard] This file was a review target in 2 rounds of the same work within the last 7 days (rounds parser-rewrite/r1, parser-rewrite/r2; ledger C:\Users\you\.config\fix-round-guard\ledger.jsonl). From the second round on, plan the fix as one bundle instead of patching it in place.
To go ahead, add this one line to a bundle list, at the start of the line (a leading "- " is allowed):
open-bundle: C:\work\my-project\src\parser.py
The list is usually C:\Users\you\.config\fix-round-guard\bundles\my-project.md (read from: C:\Users\you\.config\fix-round-guard\bundles\*.md 1 file(s)); a new list file may start with the repository's absolute path on its first line.
If the user chose this edit themselves, or it is an emergency relief, write "- [2026-03-10] user-directed: C:\work\my-project\src\parser.py" or "- [2026-03-10] urgent: C:\work\my-project\src\parser.py" instead (the date must be 2026-03-08 or later).
Restoring a copy with Edit or Write after a failed check passes through this hook too, so write the line first.
A further attempt to edit this file will be blocked.
```

The second attempt returns the same text as a PreToolUse `deny` (without the last line). In `check-warn` mode the last line of the first notice says instead that a further attempt passes with a notice and is not blocked, and later notices say the attempt would have been blocked. The hook's messages are English.

## Configuration

Config file: `~/.config/fix-round-guard/config.json`, or the path in `FIX_ROUND_GUARD_CONFIG`. A JSON object, every key optional:

```json
{
  "review_agents": { "deep-reviewer": "deep", "red-team": "red", "security-reviewer": "red" },
  "ps_review_script": "run-review.ps1",
  "node_review_script": "run-review.mjs",
  "codex_review_model": "gpt-[\\w.]*-reviewer",
  "skip_cwd": [ "C:/Users/you/maintenance" ],
  "repo_lists": []
}
```

`codex_review_model` must match the whole model name (it is used with a full match; a leading inline flag such as `(?i)` is fine). For diagnostics, the raw input is split into model-name fragments (ASCII letters, digits, underscores, dots and hyphens) and the pattern must fully match a fragment. Matching ignores case by default; inline flags such as `(?-i:...)` take precedence within their scope. An empty string means the same as no setting. A config file that is not valid (not a JSON object, a wrong type such as `"codex_review_model": false`, a regular expression that does not compile) is reported in the log (`bad_config`). Then the defaults stay in effect for the `ledger` mode, and `check` passes every edit without counting.

Pattern syntax follows the running Python version's `re` module; for example, `\z` is available starting in Python 3.14.

Environment variables (all optional):

| Variable | Meaning | Default |
|---|---|---|
| `FIX_ROUND_GUARD_HOME` | folder for everything below | `~/.config/fix-round-guard` |
| `FIX_ROUND_GUARD_CONFIG` | config file | `<home>/config.json` |
| `FIX_ROUND_GUARD_LEDGER` | review ledger (JSON Lines) | `<home>/ledger.jsonl` |
| `FIX_ROUND_GUARD_BUNDLES` | folder of bundle lists | `<home>/bundles` |
| `FIX_ROUND_GUARD_REVIEWS` | folder never compared (request files, result records) | `<home>/reviews` |
| `FIX_ROUND_GUARD_STATE` | attempt counters | `<home>/state.json` |
| `FIX_ROUND_GUARD_LOG` | event log | `<home>/log.jsonl` |
| `FIX_ROUND_GUARD_REPO_LISTS` | JSON that replaces `repo_lists` | none |

The ledger is trimmed above 4 MB (lines older than 8 days are dropped). A ledger that has grown past 64 MB (the read cap) is cut to its last 4 MB first, whatever the dates; see [Limits](#limits). One lock file (`<state>.lock`) serialises ledger and state writes. The two test-only variables `FIX_ROUND_GUARD_TEST_SLEEP` and `FIX_ROUND_GUARD_TEST_SLEEP_OUTPUT` pause the hook at fixed points and should not be set in real use.

## Limits

What the hook cannot see, so a review or an edit there is simply not counted:

- **Windows only.** `msvcrt` locking; absolute paths are drive-letter or UNC paths (`\\server\share\...` or `//server/share/...`; a POSIX path such as `/home/me/x.py` is not an absolute path to it). A port needs a different lock and path layer.
- **Reviews outside the grammar.** A shell input with several reviews, multiple lines, a comment, an unsupported option or a Bash review cannot create a round. The same applies to reviews without a valid header, reviewers continued with a follow-up message, and reviews launched internally by another tool such as a batch file or Codex. A diagnostic is recorded when the raw input contains a configured wrapper filename or a model pattern match. Agent prompts with more than 400 path candidates are diagnostic (`too_many_paths`).
- **Pre-call accounting.** The hook records the call before execution. Command resolution, permissions, reviewer exit and file changes after the check can affect what runs and what the reviewer reads.
- **Edits it cannot see:** a file written by a shell command, `node` or Python (including PowerShell `Set-Content` and `[IO.File]`) does not go through the checked tools.
- **Sessions that load no user hooks** (unattended runs started with a settings sources option that leaves the user settings out) never run it.
- **Rounds before installation** are not counted (the ledger starts when the hook does), and neither are rounds older than the 7-day window.
- **Different round values** in two reviews of the same round count as two rounds. This is a hint to write the same value, not a fault.
- **First attempt after a new round or bundle unit** always passes with a notice (the counter starts again).
- **Time.** The hook gives up after 0.8 seconds and passes; the ledger is written only if that finishes within 0.68 seconds, otherwise the review is not counted and the hook says so only if it still can. A first read of a very large ledger can hit this.
- **Same round, two calls in the same millisecond** can swap in the ledger and give one more first notice.
- **Trimming** a ledger over 4 MB can make a round value that was used for more than 8 days look new, and the notice appears once more. A ledger over 64 MB keeps only its last 4 MB, so rounds written before that are lost even inside the 7-day window (left alone, such a ledger could not be read at all and every edit would pass).
- **Counter that cannot be saved.** The decision is printed before the attempt counter is saved. If saving fails (logged as `state_error`), the printed notice or denial stands and that attempt is not counted; if saving fails every time, the notice repeats and nothing is denied. Saving first could deny an edit without the notice ever having been shown.
- **Path limits.** Bundle lists are split on line separators such as U+2028, including inside a file name. In Agent prompts, wrap paths longer than 400 characters or ending in a non-ASCII character in quotes or backticks so the hook reads them whole.
- **Output language:** the hook's messages are English.

## Tests

```sh
cd tests
python -I -B run_tests.py
```

Each case directs its ledger, bundles, state, log and config to a temporary folder. The last case checks the default data location for test traces. The last output line is `RESULT pass=N fail=M`, with ` skip=K` for unavailable checks such as the administrative UNC share. Any failure exits 1. Cases that write home-relative paths (`~`, `%USERPROFILE%`, `$HOME`) give the hook a temporary home folder. `FRG_HOOK=<path>` tests another copy of the hook. P24 asks PowerShell to parse sampled review commands without executing them. Counted samples must parse without errors or unsupported syntax and match the expected command elements, argument values, and redirect streams, stages and destinations. Samples outside the grammar must produce zero counted calls. P24 is skipped when neither `powershell.exe` nor `pwsh` is available. Tested on Python 3.14 on Windows 11.

## License

MIT. See [LICENSE](LICENSE).
