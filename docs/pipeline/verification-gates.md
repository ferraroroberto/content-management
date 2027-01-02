# Verification gates

No CI pipeline — run the gate locally before shipping. `README.md`'s
[Verification](../../README.md#-verification) section has the one command,
`fleet_ratchets.run_ratchets --tests <test command>`; this page is the per-stage
detail (what each checks, its baseline file, and how to shrink it).

The runner (vendored from project-scaffolding, never edited here) runs each
`[<name>_ratchet]` table in `.fleet.toml` that has `enabled = true`, in the
order below, then the test suite. It exits 0 when every stage passed, 1 on a
new hit or a failed test run, 2 on a configuration error and 3 when a stage is
**NOT CONFIRMED**: it could not establish its result, its script is missing, or
it could not start or timed out. A table that is absent or disabled is skipped
without a line, so `tests/unit/ratchets/test_gate_stages.py` pins the enabled list.

## Test suite

`tests/` is `unittest.TestCase`-based and picked up by discovery.

The suite holds undefined names at zero:
`tests/unit/ratchets/test_undefined_names.py` runs `ruff check --select F821` over
the whole tree, with no baseline. Such a name raises only when its line runs,
so a browser driver no test executes would otherwise ship it.

`scripts/classify_e2e.py` tells the `/e2e` skill how much of `tests/e2e/` a diff
needs, from the `[e2e]` table in `.fleet.toml`: a path no rule matches runs the
whole suite. The gate's own test command is not routed and runs every test.
`tests/unit/ratchets/test_classify_e2e.py` pins each rule and fails when a file
the browser tests import routes below the whole suite.

A test run leaves nothing in the temp folder.
`tests/unit/ratchets/test_temp_leak_guard.py`, imported by discovery before any test
runs, points `TEMP`, `TMP`, `TMPDIR` and `tempfile.tempdir` at one fresh
per-run folder; when the run ends, any entry left in it (bar the `pytest-of-*`,
`node-compile-cache` and `semgrep-mcp` tool caches) fails the run and is listed
with its first children, which names the test that made it. The folder is
removed at exit, read-only files included, so a failing run adds nothing to the
host's temp folder. A test that needs a folder uses
`self.enterContext(tempfile.TemporaryDirectory())` and never ignores a cleanup
error; a test that starts a child process waits for it before it ends.

The runner brackets the run with the runtime write probe:
`fleet_ratchets.runtime_write_ratchet --snapshot <file>` before it records what
already sits untracked or ignored under the code folders, and `--probe <file>`
after it fails on any file the tests left there. Runtime output belongs outside
the code folders.

## 1. Static-analysis ratchet (`fleet_ratchets.static_ratchet`)

Compares the repo's unused imports, unused variables, duplicated blocks and a
curated set of ruff bug (`B`) and security (`S`) findings (an HTTP call
without a timeout, `shell=True`, a mutable default argument) with the
committed baseline (`.static-ratchet-baseline.json`) and fails on any **new**
one, so the debt can only shrink. It needs Node (`npx` runs `jscpd`; the
first run downloads it) and `ruff` in the venv
(`pip install -r requirements.txt`). The script reports a detector that
could not run as **NOT CONFIRMED** (a failure, never a pass or a skip).

After removing baselined debt, shrink the baseline in the same PR with
`fleet_ratchets.static_ratchet --update-baseline`. See the
scaffold's `docs/ratchets/code/static-ratchet.md` for the exit codes and keys.

## 2. Comment ratchet (`fleet_ratchets.comment_ratchet`)

Counts `#NNN` issue references inside product-code comments per file (a
comment states the present-tense why; history lives in git, PRs and issues)
and fails when a file's count rises above `.comment-ratchet-baseline.json`.
The script reports a file it could not scan as **NOT CONFIRMED**.

After rewording a reference away, shrink the baseline in the same PR with
`fleet_ratchets.comment_ratchet --update-baseline`. `history_phrases = true` also counts
the curated history phrases (`used to be`, `formerly`, `had drifted`, ...) in comments
and docstrings; `docstrings = true` also counts `#NNN` references inside module, class and
function docstrings (baseline keys end `::docstring`). See the
scaffold's `docs/ratchets/code/comment-ratchet.md` for the exit codes and keys.

## 3. Docs ratchet (`fleet_ratchets.docs_ratchet`)

Fails when `README.md` grows past 40 KiB or past its baselined size, or when
`README.md` or a `docs/**/*.md` file gains a history marker (an issue
reference, a dated heading or a changelog heading) above its count in
`.docs-ratchet-baseline.json`. Docs state what is true and why, in the
present tense; history lives in git, PRs and issues. The script reports a
doc it could not read as **NOT CONFIRMED**.

After rewording a marker away, shrink the baseline in the same PR with
`fleet_ratchets.docs_ratchet --update-baseline`. See the scaffold's
`docs/ratchets/writing/docs-ratchet.md` for the exit codes and keys.

## 4. Structure ratchet (`fleet_ratchets.structure_ratchet`)

Fails when a file passes 1,000 lines, a function 100 lines or a directory 40
modules and is new or above its size in `.structure-ratchet-baseline.json`,
or when the tracked root folders stop matching `shape` and `extra_roots` in
`.fleet.toml`. The script reports something it could not measure as **NOT
CONFIRMED**.

After splitting a baselined file or function, shrink the baseline in the
same PR with `fleet_ratchets.structure_ratchet --update-baseline`; only
`--allow-additions` adds an entry. See the
scaffold's `docs/ratchets/code/structure-ratchet.md` for the exit codes and keys.

## 5. Instruction ratchet (`fleet_ratchets.instruction_ratchet`)

Runs the weekly prompt audit's deterministic rules over the instruction files
(`CLAUDE.md`, `AGENTS.md`, every `.claude/skills/*/SKILL.md` and the docs a
skill links to) and fails when a file's count for a rule rises above
`.instruction-ratchet-baseline.json`, or a file passes its size cap. The
script reports a file it could not measure as **NOT CONFIRMED**. Three
opt-in rules are on in `[instruction_ratchet]`: `ci_expectations` (a repo with
workflow files needs a `CI expectations` section in `CLAUDE.md`), `agents_pointer`
(`AGENTS.md` stays a short pointer naming `CLAUDE.md`) and `repeated_text_words = 12`
(a run of 12 words `CLAUDE.md` shares with a `docs/` file is a hit: point to the doc).
The 120-line `CLAUDE.md` cap is for app repos and is not set here.

After rewording a hit away, shrink the baseline in the same PR with
`fleet_ratchets.instruction_ratchet --update-baseline`; only `--allow-additions`
adds an entry. See the scaffold's `docs/ratchets/writing/instruction-ratchet.md` for the
rules, exit codes and keys.

## 6. Doc-references ratchet (`fleet_ratchets.doc_refs_ratchet`)

Reads `README.md`, `CLAUDE.md` and `docs/**/*.md` and fails when one names a
repo path, a `python -m` module or a relative link that does not exist and
is not recorded in `.doc-refs-ratchet-baseline.json`. Loopback ports are not
checked, because `.fleet.toml` declares no `port`. The script reports a doc
or git it could not read as **NOT CONFIRMED**.

Point a reference at what exists now, or drop it; a path a doc names on
purpose goes in `allow_refs` in the `[doc_refs_ratchet]` table of
`.fleet.toml`. After fixing a baselined reference, shrink the baseline in
the same PR with `fleet_ratchets.doc_refs_ratchet --update-baseline`; only
`--allow-additions` adds an entry. See the scaffold's
`docs/ratchets/writing/doc-refs-ratchet.md` for the exit codes and keys.

## 7. Dead-code ratchet (`fleet_ratchets.dead_code_ratchet`)

Fails when a new function, class or method appears that nothing in the repo
refers to and that is not recorded in `.dead-code-ratchet-baseline.json`.
Routes, decorated hooks, `__all__` exports and tests are never reported, and
a name used dynamically stays below the confidence floor. The vendored
`src/google_oauth/` and `src/google_connection_routes.py` are excluded from
reporting but still read for references: the API this repo does not use
belongs to project-scaffolding.
The script reports git or a Python file it could not read or parse as **NOT
CONFIRMED**.

Delete the definition or call it; a real entry point the rules miss goes in
`entry_decorators` or `allow` in the `[dead_code_ratchet]` table of
`.fleet.toml`. After deleting a baselined definition, shrink the baseline in
the same PR with `fleet_ratchets.dead_code_ratchet --update-baseline`; only
`--allow-additions` adds an entry. See the scaffold's
`docs/ratchets/code/dead-code-ratchet.md` for the exit codes and keys.

## 8. Conventions ratchet (`fleet_ratchets.conventions_ratchet`)

Holds fleet conventions as `ast` rules and fails when a file's count
of hits for one rises above `.conventions-ratchet-baseline.json`. The
baseline holds only `state-literal` hits today (implicit-state-machine
suspects: a lifecycle string compared or stored as a state); every other
rule is at zero: `no-window` (a `subprocess` spawn without `creationflags=`),
`logging-not-print` (a `print` in a library package; command-line modules
print by design and are skipped), `no-drive-path` (a string literal that
starts with a drive letter), `subprocess-timeout`, `path-sep` (text a regex
parsed out of another format, joined onto a path without normalising its
backslashes), `state-set-repeat`, `state-write`, `launcher-tmp-ignored`
(`.gitignore` must ignore `.launcher-tmp/`) and `hub-client-id` (a hub call or
hub client with no `X-Client-Id` header; use `common/hub_client.py`). The `secret-compare` and `git-wrapper` rules
stay off because the repo has no helper for either. The script reports git
or a Python file it could not read or parse as **NOT CONFIRMED**.

The `must-use` entries in `.fleet.toml` name the one helper for a call, and
a call outside it is a hit: `requests.<verb>` outside `src/pooled_http.py`
(the vendored pooled keep-alive session), `sqlite3.connect` outside `tools/check_ip/db.py`
and the vendored read-only `src/schema_routes.py`,
`os.replace` outside `common/atomic_write.py` (the atomic file writer), and
Starlette's `StaticFiles` outside `src/static_versioning.py`, so the
recorder's `/static` mount keeps going through `CachingStaticFiles`.

Follow the convention; a call that must break it keeps a reasoned
`# <rule>-exempt: <reason>` marker on one of its lines. Only
`fleet_ratchets.conventions_ratchet --update-baseline --allow-additions` adds an
entry. See the scaffold's `docs/ratchets/code/conventions-ratchet.md` for the exit codes
and keys.

## 9. Runtime write ratchet (`fleet_ratchets.runtime_write_ratchet`)

Fails when a Python file's count of write targets (open for writing,
`Path.write_*`, `mkdir`, a log `FileHandler`, `sqlite3.connect`, a copy
destination) resolving under a code folder rises above
`.runtime-write-ratchet-baseline.json`. The code folders are `src/`, `scripts/`,
`common/`, `config/` and the tool packages, set in `code_folders` of
`[runtime_write_ratchet]`. A target the resolver cannot place is counted
as `unresolved`, and a new one is **NOT CONFIRMED**. The script imports its
vendored sibling, `fleet_ratchets.runtime_write_resolve`.

Move the write under `data/` or the runtime root. A write into a folder the caller
supplies (an operator-named episode or demo folder, an `--out` path) goes through
`common/runtime_files.py`, which carries the reasoned markers and raises `ValueError`
before any write that resolves under a `code_folders` entry (its `CODE_FOLDERS` list
is kept equal to the config by a test); mark any other
deliberate write `# runtime-write-exempt: <reason>` with the outside contract that
fixes its path, then shrink the baseline in the same PR with
`fleet_ratchets.runtime_write_ratchet --update-baseline`; only `--allow-additions`
adds. See the scaffold's `docs/ratchets/safety/runtime-write-ratchet.md` for the exit codes and
keys.

## 10. Usage track ratchet (`fleet_ratchets.usage_track_ratchet`)

Holds the recorder page (`tools/recorder/static/**`) to the fleet usage log and fails
when a file's count for a rule rises above `.usage-track-ratchet-baseline.json`,
which is empty today: `untracked-control` (a button, select, radio group or
other control with no constant `data-track` id), `untracked-sheet` (a `<dialog>`
with no `data-track-view`) and `dynamic-id` (a tracking id built at run time).
The fourth rule, `usage-log-wired`, is never baselined: it fails when the
`usage-log` client and `usage_log` server are not both declared in `[vendored]`,
no page script calls `initUsageLog(`, or no tracked Python file calls
`usage_router(`. The script reports git or a page file it could not read as
**NOT CONFIRMED**. The script imports its vendored sibling,
`fleet_ratchets.usage_track_scan`.

Give a new control its `data-track` id; a control that must stay untracked keeps
a reasoned `<rule>-exempt: <reason>` marker. Only
`fleet_ratchets.usage_track_ratchet --update-baseline --allow-additions` adds an
entry. See the scaffold's `docs/ratchets/web/usage-track-ratchet.md` for the rules, exit codes
and keys.

## 11. Design lint ratchet (`fleet_ratchets.design_lint_ratchet`)

Holds the Streamlit pages under `tools/app` and `tools/engagement` to their theme: a new hard-coded
colour or font in CSS or HTML, a missing `[theme]` or a second copy of a shared Streamlit component
fails when it rises above `.ratchets/design-lint.json`. A deliberate value carries
`<rule>-exempt: <reason>`.

## 12. Request budget ratchet (`fleet_ratchets.request_budget_ratchet`)

Holds the recorder page (`tools/recorder/static/**`) and the Python under `src/`,
`tools/` and `common/` to the fleet request budget and fails when a file's
count for a rule rises above `.request-budget-ratchet-baseline.json`. The baseline is
empty and stays empty: a new hit is fixed, declared or exempted, never baselined. Rules:
`fixed-rate-poll` (a `setInterval` that reaches the server), `poll-floor` (a poll under
2 s), `unwatched-loop` (a `while` loop that sleeps under 5 s, sleeps an unfixed
interval or spawns a program each pass, and is not declared in
`[[request_budget.loops]]`), `scan-per-request` (a directory scan in the recorder's
request handlers, `handler_dirs = ["tools/recorder"]`), `default-pool` (a submit to the
event loop's shared default pool) and `timing-middleware` (the recorder's Starlette app
does not add `RequestTimingMiddleware`). `bare-exempt` is on too, with no baselined hit.
The script reports git or a file it could not read as **NOT CONFIRMED**. The script
imports its vendored sibling, `fleet_ratchets.request_budget_scan`.

The recorder app adds the vendored `RequestTimingMiddleware` (`src/request_timing.py`),
and its page refreshes through the vendored `poll` helper
(`tools/recorder/static/_vendored/data/poll`), every 2 s and not while the tab is hidden. The
chunk store reads a recording's folder once and keeps the held chunk numbers in memory.
A server loop that must run unviewed is declared in `.fleet.toml` under
`[[request_budget.loops]]` with its interval and why; the declarations are the list of
such loops. A single hit that must stay carries a reasoned
`request-budget-exempt: <reason>` marker (the store's one cold folder read does). Only
`fleet_ratchets.request_budget_ratchet --update-baseline --allow-additions` adds a baseline
entry, and it is a reviewed decision.
See the scaffold's `docs/ratchets/web/request-budget-ratchet.md` for the exit codes and keys and its
polling-budget page for the reasons behind the rules.

## 13. Port host ratchet (`fleet_ratchets.port_host_ratchet`)

Fails when a tracked or unignored script or code file gains a port, a private-network host or a local hub address literal, beyond `.ratchets/port-host.json`. The baselined hits are defaults written beside their readers; no file is listed as a `resolvers` entry, because `common/loader.py` holds no default. Exit 3 (git or a file it could not read) is NOT CONFIRMED. Read the value through config, or keep it with a reasoned `port-host-exempt: <reason>` marker. Shrink the baseline with `--update-baseline`; only `--allow-additions` adds an entry. See [port-host-ratchet.md](../ratchets/machine/port-host-ratchet.md) for the rules and keys.

## 14. Clean tree ratchet (`fleet_ratchets.clean_tree_ratchet`)

Runs the start smoke in `.fleet.toml` and fails when it leaves a path in `git status` beyond `.ratchets/clean-tree.json`, which is empty. The smoke imports the panel's ASGI entry and renders its first section through Streamlit's `AppTest`: no server, no port, no config file and no live service, so the running panel is never touched. A write by another section, a button or a pipeline is not observed. Exit 3 (the smoke failed, hung or the page raised) is NOT CONFIRMED. See [clean-tree-ratchet.md](../ratchets/machine/clean-tree-ratchet.md) for the rules and keys.

## 15. Personal-data ratchet (`fleet_ratchets.personal_data_ratchet`)

Fails when a tracked file gains an absolute local user or checkout path, a personal email address, the owner's handle used as a value, or a word from the machine-local term list (never committed), beyond `.ratchets/personal-data.json`. `LICENSE` is in `exclude`. A finding is reported as file, line and rule, never as the matched text. Exit 3 (a rule `unknown`, as with no term list on the machine, or a file it could not read) is NOT CONFIRMED. Replace the value with a placeholder or move it to ignored local config; a hit that must stay carries a reasoned `<rule>-exempt: <reason>` marker. Shrink the baseline with `--update-baseline`; only `--allow-additions` adds an entry. See the scaffold's `docs/ratchets/safety/personal-data-ratchet.md` for the rules and keys.

## 16. Glossary ratchet (`fleet_ratchets.glossary_ratchet`)

Fails when a tracked file gains a word the fleet glossary (`docs/fleet-glossary.md`) or `GLOSSARY.md` lists under _Avoid_, beyond `.ratchets/glossary.json`, or when a glossary entry is malformed. Exit 3 (could not read what it needed) is NOT CONFIRMED. Shrink the baseline with `--update-baseline`.

## 17. Start here ratchet (`fleet_ratchets.start_here_ratchet`)

Fails when `docs/start-here.md` or `docs/quick-reference.md` is missing or still holds template text, when a step of the start page lacks its `Check:` or `If it fails:` line or the closing `For an agent` block, or when `README.md` stops linking the start page, beyond `.ratchets/start-here.json`. The baseline is empty and stays empty. Exit 3 (a page it could not read) is NOT CONFIRMED. It does not run the commands on those pages. See [start-here-ratchet.md](../ratchets/writing/start-here-ratchet.md) for the rules and keys.

## 18. Security ratchet (`fleet_ratchets.security_ratchet`)

Runs ruff's bandit codes, Semgrep (the registry packs plus `the package's security_rules/`) and pip-audit over `requirements.txt`, keys their findings into one list and fails on a new High finding, or a new finding in a file the change touches, beyond `.ratchets/security.json`. semgrep, pip-audit and gitleaks are isolated tools on `PATH`, not packages of this venv. Exit 3 (a listed scanner missing or silent) is NOT CONFIRMED. A finding names the tool, rule and file, never an exploit path. Shrink the baseline with `--update-baseline`; only `--allow-additions` adds an entry. It also fails when `tests/api/security/test_security_contract.py` is missing, holds a `FILL:` line, or leaves one of redirect, replay and ticket neither checked nor marked `security-contract-exempt` with a reason (`require_contract = true`). See [security-ratchet.md](../ratchets/safety/security-ratchet.md) for the tools and keys.
