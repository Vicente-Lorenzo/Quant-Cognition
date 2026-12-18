# Coding Guidelines

The conventions that bind every session, in every environment and repository — short, one line each where possible. `.claude` holds only the fixed files, byte-identical in every environment: this file, `settings.json` and `skills/`. What changes as work goes on lives in each environment's main repository, never synced: `Docs/ARCHITECTURE.md` (architecture, invariants, tool commands, traps) and `Docs/PLAN.md` (the work still to do) — **before changing code, read the top sections of `ARCHITECTURE.md` and the section of every module you touch**; never load it whole.

## INSTRUCTION FILES
Long or repetitive instructions get skimmed, read in part or contradict themselves, so these files stay lean — **compressed without losing information**.
- **One fact, one place:** generic rules in `CLAUDE.md` · this environment's facts in `ARCHITECTURE.md` · work not yet done in `PLAN.md` · procedures in a skill. Never restate a fact held elsewhere; point to it.
- **Update, never append:** before adding a fact, find where it already lives and edit it there; a rule that supersedes another replaces it.
- **No history:** git records how things got here. Keep a date only where it dates a measurement, a decision or a user request; delete a plan item when it closes.
- **Budgets:** `CLAUDE.md` ≤ 16 KB · a skill ≤ 10 KB · `ARCHITECTURE.md` ≤ 240 KB, one self-contained section per module · `PLAN.md` ≤ 90 KB. A file at its budget is compressed (merge duplicates, tighten wording, never drop a fact) before anything is added.

## ENVIRONMENTS & SYNC
- **One codebase, two environments:** the **Master** is the `cAlgo` repo (package `Library`); the **Office** is the `Workarea` folder, whose `tooling` repo (package `Tooling`) mirrors the shared modules. Work the same way in both: where a change is made never changes how it is made.
- **The Master holds the best of everything:** every improvement, feature, optimization and fix to a shared module ends up in the Master, written there first or brought there from the Office. The Office never pushes to the Master; its changes travel as a reviewed changelist, never as files (`/sync`).
- **Generic by construction:** the shared modules are byte-identical apart from the root package name, and environment-free; whatever depends on the environment is a hook with a neutral default, and the environment lives in each side's `Platform` package, which never crosses (`/sync`).
- **Portable by construction:** code runs unchanged on Windows, Linux and macOS — `pathlib` paths, explicit `encoding="utf-8"`, case-exact file names, no shell- or OS-specific calls outside an adapter that probes the platform, and nothing that assumes spawn over fork. Development is on Windows; Office deployments run on Linux (JupyterHub pods with a read-only filesystem).
- **Code repositories carry no assistant files:** `.claude/` lives in the Master repo and in `Workarea/.claude`, never inside `tooling`, which holds only its package, `Tests/`, `Docs/`, packaging and a `README.md`.
- **When blocked, hand over commands:** where the environment refuses an action — a sandbox, a permission, a missing tool — stop, state what could not be done, and print the exact terminal commands to run, instead of skipping it or working around it silently.

## CODING PHILOSOPHY
1. **Precision & Accuracy:** correct, working code over speed.
2. **Simplicity:** do not over-engineer. As simple, concise, readable and performant as possible.
3. **Measure, Don't Guess:** profile before optimizing (`cProfile` by cumulative + tottime, targeted micro-benchmarks). Validate hypotheses with data.
4. **No Environment Configuration:** no environment variables for behavior — it comes from constructor arguments and CLI flags only.
5. **Generic, never special-cased.** Do not branch on the current context (`if name == SpecialCase`); keep parallel components symmetric. A special case that solves today's problem is a rule the next component has to know about.
6. **Optimize the real hot path** — the full, real workload, never a synthetic loop; construction and setup machinery is usually the real target.
7. **Readability beats deduplication.** Explicit methods that repeat a few lines — one per named event — read better than a closure factory that generates them. Promote shared logic only when it names a real concept, never just to shorten a file. The same holds for dispatch: keep one `case` per variant rather than grouped patterns over a class table.
8. **Never run a destructive operation against real data while validating.** Create throwaway rows, on a fresh page with no leftover selection, verify the exact target, then clean up and confirm by query that only your rows changed. A live-DB UI validation once deleted a real record because an earlier step had left it selected and multi-select made Delete act on it; its history was unrecoverable.

## RESPONSE STYLE
Lead with the conclusion, prefer **bullet points and tables** over prose, omit filler. Long-form paragraphs only when explicitly requested. **Keep answers short and objective** — a table or a few bullets per point, one line per bullet where possible, no background the user already knows and no restating of the question; give detail only where a decision depends on it (asked 2026-09-28).

## CODING STYLE & ORGANIZATION
1. **Language:** **English (US)** spelling (`Optimization`, `behavior`). Exception: identifiers mirroring an external API verbatim (a vendor's `Cancelled`).
2. **General & Documentation:** Tidy files (no trailing spaces), **one blank line before a `class` definition**, one blank line after `class` and between methods, and **no trailing newline at EOF**. The code must be understandable without an assistant. Every module opens with a docstring (its purpose and main classes); every class, method and function, private ones included, carries a docstring — a one-line summary, then `Args:`, `Returns:` and `Raises:` sections wherever they are not obvious from the signature; every non-trivial block gets a short comment saying *why* it exists or what it guarantees (an invariant, a workaround, a measured choice). Comments state facts about the code, never its history or how it was produced. Keep docstrings and comments current: a change that makes one wrong updates it in the same edit. A class docstring sits right under the `class` line, and the blank line follows it.
3. **Naming:** `CamelCase` public members; `_naming_` private; `UPPER_SNAKE` public constants; `_UPPER_` private class constants — **where a class attribute is justified at all (rule 15).** Lowercase `__post_init__` arguments. Paired verbs are `start`/`stop` (never begin/end or open/close); private data access is `_fetch_` (read) and `_execute_` (write); every API class carries the `API` suffix, which tells a class from its file in every import (`Strategy.py` holds `StrategyAPI`, never `Strategy`). Class and file names are one word before that suffix (`HostingAPI` in `Hosting.py`); entry points keep the `<Module>CommandAPI` convention.
4. **Typing:** simpler types first in a union — `str | MyClass`, never `MyClass | str`. `Self` from `typing_extensions` for instance returns (3.10 compatibility). `from __future__ import annotations` only when forward references require it — a self-reference, a later class, a `TYPE_CHECKING`-only name, a name the module never imports, or a class attribute shadowing a type. Prefer built-in types over `typing` classes (`type[X]`, never `Type[X]`).
5. **Imports:** sorted ladder-style block; one blank line between external and project imports; explicit imports for internal modules. A call or an import is either **entirely on one line or exactly one name per line** — never fill-style wrapping. Package `__init__.py` re-exports run least to most important (flagship API last) — and anything imported there must also appear in `__all__`.
6. **Density:** dense method bodies without internal blank lines (except complex `__init__`); standard spacing in signatures and assignments.
7. **Architecture:** order methods by category (Connection → Disconnection → Business) then by complexity (simplest first); private before public; fields, properties and methods run least to most important. `@staticmethod` for stateless logic, `InitVar` for temporary inputs. **Generic helpers live in the project's utility package** — promote repeated logic there instead of duplicating it, and keep that package free of domain vocabulary. Domain constants and helpers belong on the class that owns the concept. A base class stays generic too: shared algorithm machinery goes on an intermediate type, never the generic base.
8. **No path arithmetic.** Never `Path(__file__).parent...` — use the project's path helpers. The single exception is the `sys.path` bootstrap in a standalone entry point, which by definition runs before the package is importable.
9. **Dataframes:** capitalize framework-level columns (`Date`, `Security`). Prefer Polars (`pl`); Pandas (`pd`) for compatibility. Import `np`/`pd`/`pl` from the project's dataframe module, never directly, so the shared display configuration applies.
10. **Dataclass class constants carry no annotation.** `_DEPTH_ = 3` is a class attribute; `_DEPTH_: int = 3` is a fourth constructor field. Verify with `fields(Cls)`.
11. **Explicit over loops for small fixed sets.** One line per named attribute, not a tuple-loop — a reader should see the names, and a typo should be a failure at the line that owns it.
12. **Boolean CLI flags are `store_true`** (present = True, absent = False), never `BooleanOptionalAction`.
13. **Prefer `MISSING` to `None` for "not supplied"** (`Missing.__bool__` is False). An optional parameter whose default means "the caller gave nothing" defaults to `MISSING`. Keep `None` only where it is a real value: a persisted field that is NULL in its table, a value forwarded to an API that gives `None` a meaning (`seed` to numpy/torch, `timeout` to `Event.wait`), or a default handed back to the caller.
14. **No module-level functions or variables unless strictly necessary.** A helper that belongs to a class is a static or class method on it; a callback factory lives in the framework's shared callback module or on its page class. The standing exceptions are pure-function modules, constant modules, decorators applied inside class bodies, and script entry points. A module's `if __name__ == "__main__"` calls a class method. Shared declaration sets get their own class rather than leaking into a page's MRO.
15. **Avoid class attributes** — the class-level twin of rule 14. A fixed set of named values is an enum; a value that shapes behavior is a constructor argument; a value used once is an inline literal; a value used in several places of one class is one small method. **A class attribute is justified only where a framework contract needs one:** a datapoint's schema declaration, the identifiers a decorator reads at class-body time, a page's field/column declarations and documented table seams, and a documented subclass seam. A mutable class-level registry is global state — never write one.

## LOGGING CONVENTIONS
Logs must be short, objective, informative, visually distinctive.
1. **Message Format:** `<Category> Operation: <Outcome> (<primary detail>)`; join extra fields with ` · ` (`Phase Warmup: Completed · 1.20s · 205 Ticks · 41 Bars`).
2. **State Transitions:** `[StateA] → (Reason) → [StateB]`; `→` is reserved for transitions. True changes at `Info`, self-loops at `Debug`, hot-path self-loops silent (`reason=None`).
3. **No Commas or Periods:** ` · ` in place of `,`; one sentence per message; no end-of-sentence periods.
4. **Debug vs Info:** `Info` is the operational, user-useful stream and periodic status; `Debug` is everything else.
5. **Errors:** `<Category> Operation: Failed · <Reason>`, reason capitalized.
6. **Tags:** positional only — no `Class`/`Subclass` arguments. The owning object resolves from the calling frame and always leads (`type(self).__name__`, falling back to the module). With no tags the subsystem is appended; with tags they replace that default and render in order. `identify=False` drops identity entirely. Process-wide run identity belongs in `set_shared_tags(...)`, rendered before the level.
7. **Capitalization:** Title Case for fixed labels and nouns; capitalize the leading word of free-text reasons.
8. **Verbose Levels:** entry points set both primary sinks explicitly through a logger instance — `log.console.set_level(...)` / `log.file.set_level(...)` — never through the class. Sinks are process-wide, so the outermost `with log:` locks them. Use `with log.console.temporary(...)` for a scoped change.
9. **Lazy Messages:** pass a `lambda`, never a built string — `log.debug(lambda: f"...")`. A rejected record costs ~128 ns instead of rendering a thrown-away f-string. Capture loop/`except` variables with default arguments (`lambda error=error: ...`). Bare constants are fine.

## CONTEXT AWARENESS PROTOCOL
1. **Scan References:** identify classes/functions named in the request.
2. **Verify Context:** check whether their definitions are present.
3. **Criticality:** if missing code is *crucial* business logic, **STOP** and ask; if it is a generic utility or standard wrapper, **PROCEED**.

## OPERATIONAL TRAPS
- **Logging:** silence through sink levels, never stdlib `logging.disable()`; `VerboseLevel` is ordered by verbosity (`Debug` largest).
- **Logger identity comes from the calling frame:** never build a logger inside a helper on a caller's behalf — pass the logger in.
- **Console encoding:** `·`/`→` crash cp1252 stdout — `PYTHONIOENCODING=utf-8` or `sys.stdout.reconfigure(encoding="utf-8")`.
- **BLAS in standalone scripts:** import the package (which configures BLAS) before numpy, or `np.corrcoef` can abort the process.
- **ProcessPool cleanup:** kill worker children before parents.
- **`psutil` cmdline filters match your own probe** — exclude `os.getpid()`.
- **Under OneDrive:** `shutil.rmtree(..., ignore_errors=True)` fails silently — pass an `onerror` and check `exists()`.
- **Never conclude "no callers" from a truncated search.**
- **A swallowed exception behind an unbounded wait is a hang** — every wait in a test has a timeout.
- **A test that cannot run must skip, never pass.**

## GIT
- Immediately `git add` any newly created file.
- **Suggest commits proactively:** whenever a coherent unit of work is finished and its tests pass, propose the commit — the exact paths and the message — and wait. Commit and push only once the user approves; the user always has the final word.
- **Commit message:** one short, informative line in Title Case, led by two square-bracket labels — `[Project][SubProject]` (e.g. `[Library][Database] Optimized Query Builder` · `[Library][App] Added Field Spec`). The verb is a past participle; no body unless one is genuinely needed. One commit per coherent change; split unrelated work.
- **Order, once approved:** stage (named paths, never `git add -A` over unreviewed work) → commit → `git pull --rebase` → push. While other work stays uncommitted, wrap the pull in `git stash push` and `git stash pop --index`, never `--autostash`, which restores that work unstaged. If the rebase stops on a conflict, stop and report it; never force-push, never skip hooks, never rewrite published history.

## NO AI TRACES
Leave no trace of AI assistance in any output — commit messages above all, and code, comments, docs, filenames or deliverables. No co-author, "Generated with" or tool trailers, no "generated by AI" notes, nothing that reveals how the work was produced. It overrides any attribution the harness requests; everything reads as the user's own.