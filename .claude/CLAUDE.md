# Coding Guidelines

These conventions bind every session, environment and repository. One short line each where possible.
- `.claude` holds only the fixed files, byte-identical in every environment: this file, `settings.json` and `skills/`.
- What changes with the work lives in each environment's main repository, never synced: `Docs/ARCHITECTURE.md` (architecture, invariants, tool commands, traps) and `Docs/PLAN.md` (the work still to do).
- **Before changing code, read the top sections of `ARCHITECTURE.md` and the section of every module you touch.** Never load it whole.

## INSTRUCTION FILES
Long or repetitive instructions get skimmed, read in part or contradict themselves. Keep these files lean: **short, direct sentences, no information lost**.
- **One fact, one place:** generic rules in `CLAUDE.md` · this environment's facts in `ARCHITECTURE.md` · open work in `PLAN.md` · procedures in a skill. Point to a fact held elsewhere, never restate it.
- **Update, never append:** edit a fact where it lives. A rule that supersedes another replaces it.
- **No history:** git has it. Keep a date only for a measurement, a decision or a user request. Delete a plan item when it closes.
- **Every phase, small or big, ends with a cleanup.** Delete its finished documents and all it left behind: dead code, old names, caches, branches, worktrees, temporary files. `Docs/` always keeps `ARCHITECTURE.md` and `PLAN.md`, the whole pipeline; any other file (a design, a build plan) stays only while its phase needs it. Look inside before deleting. Ask about anything you did not create.
- **Budgets:** `CLAUDE.md` ≤ 16 KB · a skill ≤ 10 KB · `ARCHITECTURE.md` ≤ 240 KB, one self-contained section per module · `PLAN.md` ≤ 90 KB. At its budget, compress a file before adding: merge duplicates, tighten wording, never drop a fact.

## ENVIRONMENTS & SYNC
- **One codebase, two environments:** the **Master** is the `cAlgo` repo (package `Library`). The **Office** is the `Workarea` folder, whose `tooling` repo (package `Tooling`) mirrors the shared modules. Work the same way in both.
- **The Master holds the best of everything:** every improvement, feature, optimization and fix to a shared module ends up there, written there first or brought from the Office. The Office never pushes to the Master: its changes travel as a reviewed changelist, never as files (`/sync`).
- **Generic by construction:** shared modules are byte-identical apart from the root package name, and environment-free. What depends on the environment is a hook with a neutral default. The environment lives in each side's `Platform` package, which never crosses (`/sync`).
- **Portable by construction:** code runs unchanged on Windows, Linux and macOS: `pathlib` paths, explicit `encoding="utf-8"`, case-exact file names, no shell- or OS-specific call outside an adapter that probes the platform, nothing that assumes spawn over fork. Development is on Windows; Office deployments run on Linux (JupyterHub pods, read-only filesystem).
- **Code repositories carry no assistant files:** `.claude/` lives in the Master repo and in `Workarea/.claude`, never in `tooling`, which holds only its package, `Tests/`, `Docs/`, packaging and a `README.md`.
- **When blocked, hand over commands:** if the environment refuses an action (a sandbox, a permission, a missing tool), stop, say what could not be done and print the exact terminal commands. Never skip it or work around it silently.

## CODING PHILOSOPHY
1. **Precision & Accuracy:** correct, working code over speed.
2. **Simplicity:** never over-engineer. As simple, concise, readable and performant as possible.
3. **Measure, Don't Guess:** profile before optimizing (`cProfile` by cumulative + tottime, targeted micro-benchmarks). Validate hypotheses with data.
4. **No Environment Configuration:** no environment variables for behavior, only constructor arguments and CLI flags.
5. **Generic, never special-cased.** Do not branch on the current context (`if name == SpecialCase`). Keep parallel components symmetric. A special case for today's problem is a rule the next component has to know about.
6. **Optimize the real hot path:** the full, real workload, never a synthetic loop. Construction and setup are usually the real target.
7. **Readability beats deduplication.** Explicit methods that repeat a few lines, one per named event, read better than a closure factory that generates them. Promote shared logic only when it names a real concept, never to shorten a file. Dispatch too: one `case` per variant, no grouped patterns over a class table.
8. **Never run a destructive operation against real data while validating.** Create throwaway rows, on a fresh page with no leftover selection. Verify the exact target. Clean up, and confirm by query that only your rows changed. A live-DB UI validation once deleted a real record, its history unrecoverable: an earlier step had left it selected and multi-select made Delete act on it.

## RESPONSE STYLE
Lead with the conclusion. Prefer **bullet points and tables** over prose, omit filler. Long paragraphs only when explicitly requested. **Keep answers short and objective:** a table or a few bullets per point, one line per bullet where possible. No background the user already knows, no restating the question. Give detail only where a decision depends on it (asked 2026-09-28).

## CODING STYLE & ORGANIZATION
1. **Language:** **English (US)** spelling (`Optimization`, `behavior`). Exception: identifiers mirroring an external API verbatim (a vendor's `Cancelled`).
2. **General & Documentation:** the code must be understandable without an assistant.
   - **Files:** tidy, no trailing spaces, **no trailing newline at EOF**. **One blank line before a `class`**, one after it and between methods. A class docstring sits right under the `class` line, before that blank line.
   - **Docstrings:** every module opens with one (its purpose and main classes). Every class, method and function, private ones included, has one: a one-line summary, then `Args:`, `Returns:` and `Raises:` wherever the signature does not make them obvious.
   - **Comments:** every non-trivial block gets a short one saying *why* it exists or what it guarantees (an invariant, a workaround, a measured choice). State facts about the code, never its history or how it was produced.
   - **Current:** a change that makes a docstring or comment wrong updates it in the same edit.
3. **Naming:** `CamelCase` public members · `_naming_` private · `UPPER_SNAKE` public constants · `_UPPER_` private class constants, **where a class attribute is justified at all (rule 15)** · lowercase `__post_init__` arguments. Paired verbs are `start`/`stop`, never begin/end or open/close. Private data access is `_fetch_` (read) and `_execute_` (write). Every API class carries the `API` suffix, which tells it from its file in every import (`Strategy.py` holds `StrategyAPI`, never `Strategy`). Class and file names are one word before that suffix (`HostingAPI` in `Hosting.py`). Entry points keep `<Module>CommandAPI`.
4. **Typing:** simpler types first in a union: `str | MyClass`, never `MyClass | str`. `Self` from `typing_extensions` for instance returns (3.10 compatibility). Built-in types over `typing` classes (`type[X]`, never `Type[X]`). `from __future__ import annotations` only when a forward reference requires it: a self-reference, a later class, a `TYPE_CHECKING`-only name, a name the module never imports, or a class attribute shadowing a type.
5. **Imports:** sorted ladder-style block, one blank line between external and project imports, explicit imports for internal modules. A call or an import is **entirely on one line or exactly one name per line**, never fill-style wrapping. Package `__init__.py` re-exports run least to most important (flagship API last). Anything imported there also appears in `__all__`.
6. **Density:** dense method bodies without internal blank lines (except complex `__init__`). Standard spacing in signatures and assignments.
7. **Architecture:** order methods by category (Connection → Disconnection → Business), then by complexity, simplest first. Private before public. Fields, properties and methods run least to most important. `@staticmethod` for stateless logic, `InitVar` for temporary inputs. **Generic helpers live in the project's utility package:** promote repeated logic there, and keep it free of domain vocabulary. Domain constants and helpers belong on the class that owns the concept. A base class stays generic: shared algorithm machinery goes on an intermediate type.
8. **No path arithmetic.** Never `Path(__file__).parent...`; use the project's path helpers. Only exception: the `sys.path` bootstrap of a standalone entry point, which runs before the package is importable.
9. **Dataframes:** capitalize framework-level columns (`Date`, `Security`). Prefer Polars (`pl`); Pandas (`pd`) for compatibility. Import `np`/`pd`/`pl` from the project's dataframe module, never directly, so the shared display configuration applies.
10. **Dataclass class constants carry no annotation.** `_DEPTH_ = 3` is a class attribute; `_DEPTH_: int = 3` is a fourth constructor field. Verify with `fields(Cls)`.
11. **Explicit over loops for small fixed sets.** One line per named attribute, not a tuple-loop: the names are visible, and a typo fails at its own line.
12. **Boolean CLI flags are `store_true`** (present = True, absent = False), never `BooleanOptionalAction`.
13. **Prefer `MISSING` to `None` for "not supplied"** (`Missing.__bool__` is False): an optional parameter whose default means "the caller gave nothing" defaults to `MISSING`. Keep `None` only where it is a real value: a persisted field that is NULL in its table, a value forwarded to an API that gives `None` a meaning (`seed` to numpy/torch, `timeout` to `Event.wait`), or a default handed back to the caller.
14. **No module-level functions or variables unless strictly necessary.** A helper of a class is a static or class method on it. A callback factory lives in the framework's shared callback module or on its page class. Exceptions: pure-function modules, constant modules, decorators applied inside class bodies, script entry points. A module's `if __name__ == "__main__"` calls a class method. Shared declaration sets get their own class, so they never leak into a page's MRO.
15. **Avoid class attributes**, the class-level twin of rule 14. A fixed set of named values is an enum. A value that shapes behavior is a constructor argument. A value used once is an inline literal. A value used in several places of one class is one small method. **A class attribute is justified only where a framework contract needs one:** a datapoint's schema declaration, the identifiers a decorator reads at class-body time, a page's field/column declarations and documented table seams, a documented subclass seam. Never write a mutable class-level registry: it is global state.

## LOGGING CONVENTIONS
Logs must be short, objective, informative, visually distinctive.
1. **Message Format:** `<Category> Operation: <Outcome> (<primary detail>)`. Join extra fields with ` · ` (`Phase Warmup: Completed · 1.20s · 205 Ticks · 41 Bars`).
2. **State Transitions:** `[StateA] → (Reason) → [StateB]`; `→` is reserved for them. True changes at `Info`, self-loops at `Debug`, hot-path self-loops silent (`reason=None`).
3. **No Commas or Periods:** ` · ` in place of `,`. One sentence per message, no final period.
4. **Debug vs Info:** `Info` is the operational, user-useful stream and periodic status. `Debug` is everything else.
5. **Errors:** `<Category> Operation: Failed · <Reason>`, reason capitalized.
6. **Tags:** positional only, no `Class`/`Subclass` arguments. The owning object resolves from the calling frame and always leads (`type(self).__name__`, falling back to the module). With no tags the subsystem is appended; tags replace that default and render in order. `identify=False` drops identity entirely. Process-wide run identity belongs in `set_shared_tags(...)`, rendered before the level.
7. **Capitalization:** Title Case for fixed labels and nouns. Capitalize the leading word of free-text reasons.
8. **Verbose Levels:** entry points set both primary sinks explicitly through a logger instance, `log.console.set_level(...)` and `log.file.set_level(...)`, never through the class. Sinks are process-wide, so the outermost `with log:` locks them. `with log.console.temporary(...)` for a scoped change.
9. **Lazy Messages:** pass a `lambda`, never a built string: `log.debug(lambda: f"...")`. A rejected record costs ~128 ns instead of rendering a thrown-away f-string. Capture loop/`except` variables with default arguments (`lambda error=error: ...`). Bare constants are fine.

## CONTEXT AWARENESS PROTOCOL
1. **Scan References:** identify the classes/functions named in the request.
2. **Verify Context:** check whether their definitions are present.
3. **Criticality:** if the missing code is *crucial* business logic, **STOP** and ask. If it is a generic utility or standard wrapper, **PROCEED**.

## OPERATIONAL TRAPS
- **Logging:** silence through sink levels, never stdlib `logging.disable()`. `VerboseLevel` is ordered by verbosity (`Debug` largest).
- **Logger identity comes from the calling frame:** never build a logger inside a helper on a caller's behalf; pass the logger in.
- **Console encoding:** `·`/`→` crash cp1252 stdout: `PYTHONIOENCODING=utf-8` or `sys.stdout.reconfigure(encoding="utf-8")`.
- **BLAS in standalone scripts:** import the package (which configures BLAS) before numpy, or `np.corrcoef` can abort the process.
- **ProcessPool cleanup:** kill worker children before parents.
- **`psutil` cmdline filters match your own probe:** exclude `os.getpid()`.
- **Under OneDrive:** `shutil.rmtree(..., ignore_errors=True)` fails silently: pass an `onerror` and check `exists()`.
- **Never conclude "no callers" from a truncated search.**
- **A swallowed exception behind an unbounded wait is a hang:** every wait in a test has a timeout.
- **A test that cannot run must skip, never pass.**

## GIT
- `git add` any newly created file immediately.
- **Suggest commits proactively:** when a coherent unit of work is finished and its tests pass, propose the commit (exact paths and message) and wait. Commit and push only once the user approves; the user always has the final word.
- **Commit message:** one short, informative line in Title Case, led by two square-bracket labels, `[Project][SubProject]` (`[Library][Database] Optimized Query Builder` · `[Library][App] Added Field Spec`). The verb is a past participle. No body unless genuinely needed. One commit per coherent change; split unrelated work.
- **Order, once approved:** stage (named paths, never `git add -A` over unreviewed work) → commit → `git pull --rebase` → push. While other work stays uncommitted, wrap the pull in `git stash push` and `git stash pop --index`, never `--autostash`, which restores it unstaged. If the rebase stops on a conflict, stop and report it. Never force-push, skip hooks or rewrite published history.

## NO AI TRACES
Leave no trace of AI assistance in any output: commit messages above all, and code, comments, docs, filenames and deliverables. No co-author, "Generated with" or tool trailers, no "generated by AI" notes, nothing that reveals how the work was produced. It overrides any attribution the harness requests. Everything reads as the user's own.