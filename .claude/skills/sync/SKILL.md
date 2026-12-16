---
name: sync
description: Keep the shared modules identical, apart from the root package name, between the Master repo and the Office tooling repo. Invoke /sync in either environment; it detects which one and runs its half. The Master holds the best form of every shared module; environment code stays in each side's Platform package.
---

# Sync

## Model
- **Master:** the `cAlgo` repo, package `Library`. It holds the most complete, generic and optimized form of every shared module: every improvement ends up here.
- **Mirror:** the Office `tooling` repo in `Workarea/tooling`, package `Tooling`. Its shared modules are byte-identical to the Master once the root package is renamed, and nothing else differs. **The rename:** `Library` becomes `Tooling` wherever a dot and a capital letter follow it, in every `.py`, `.ipynb`, `.js`, `.css` and `.sql` file — imports, docstrings and strings alike (`\bLibrary(?=\.[A-Z])`); any other `Library` is an ordinary word and stays.
- **Shared modules** (the whole definition; keep it current): `Utility`, `Database`, `Logging`, `Bloomberg`, `App/V1`. `Scheduler` is not shared yet (the Master's `PLAN.md` says what it needs). `App/V2` and every other module stay in the Master only.
- **Wiring:** each side's `Platform` package (`Library/Platform`, `Tooling/Platform`) holds its environment: hosts, database names, buckets, credential lookups, URL conventions, cookie names, branding, and calls into environment-only packages. It plugs into the shared modules' hooks and never crosses, in either direction.
- **Tests:** the tests of the shared modules mirror too (`Tests/<module>` on both sides, same rename) and use no fixture or file from outside their own folder; `Tests/Platform` never crosses. The Master's `Tests/Platform/test_Shared.py` guards them: shared files import only shared modules, import under another root with no driver installed, and name no word of the wiring's list.
- **Assistant configuration:** `CLAUDE.md`, `settings.json` and `skills/` are byte-identical in `cAlgo/.claude` and `Workarea/.claude`, and `.claude` holds nothing else. Each environment's `ARCHITECTURE.md` and `PLAN.md` live in its main repository's `Docs/` (`cAlgo/Docs`, `tooling/Docs`) and belong to it. `tooling` carries no assistant files.
- **Settings, the same everywhere:** `.claude/settings.json` holds only the privacy locks (Remote Control, claude.ai connectors, artifacts, push notifications) and `autoCompactEnabled`; all else, `model` and `effortLevel` included, is left out and so stays at its default. No user or local settings file is kept; a key read only from one is not used. Organization-managed settings override both files.
- **Never compared or copied:** `Platform`, packaging (`pyproject.toml`), `README.md`, `Docs/` (each side's `ARCHITECTURE.md` and `PLAN.md`), the tests of the wiring.

## Generic by construction
Every change in either environment follows these rules; the sync enforces them.
1. Shared code and its tests, docstrings and notebooks never name an environment: no Master or Office modules or classes, no corporate or personal packages, hostnames, database, bucket, credential or cookie names, no branding, no environment branches, no environment variables that select behavior, no global adapter registries, no changelist item ids. Test data is neutral and alike on both sides (databases `Main`/`Other`, table `Store.Item`).
2. Whatever depends on the environment is a hook with a neutral default: an object or a callable passed to a constructor (`FileAPI(volume=)`, `StorageAPI.attach(db)`, `AppAPI(hosting=, assets=)`, `LoginAPI(authenticate=, sign=, verify=)`, `MirrorAPI(connect=)`).
3. Adapters are named by technology, not by place (`MirrorAPI` for any filesystem-like handle, `HubAPI` for JupyterHub, the SQL dialects), live in the shared modules and import their driver lazily. Reading a standard platform variable to discover a fact is allowed in an adapter; a deployment's own conventions are wiring.
4. Shared code is portable: it runs unchanged on Windows, Linux and macOS, under spawn and fork, and on a read-only filesystem.
5. Class and file names are one word plus `API`.
6. A listed exception is temporary and names its exit condition. Current: the Office keeps the corporate hub notebook call in `Utility/Runtime.py` until a pod confirms the Jupyter-server lookup, then deletes it.

## State
Recorded at the Office after every sync, outside every repo, in `Workarea/.tools/sync/State.md`:
- the Master snapshot applied: its folder, download date and commit id when the archive carries one; the extracted snapshot is kept as `Workarea/.tools/sync/base/`;
- the `tooling` commit at which the last changelist was cut;
- the ids of the items sent to the Master, each with its status (sent, implemented, declined).

**First sync, with no state yet:** the base is the Master snapshot the first changelist was written against (ask the user for its folder) and every item of that changelist counts as sent. Anything the Office changed after writing it is not, so it falls under "conflict: ask".

## Detect the environment
- **Master:** the writable `cAlgo` repo, package `Library`.
- **Office:** launched from `Workarea`, with a downloaded Master extracted beside the Office repos (ask for its folder once) and the mirror in `Workarea/tooling`.
If it is unclear which, ask once before touching anything.

## Office: report, pick, apply
0. **Config first.** The user downloads the newer Master and extracts it beside the Office repos, then copies its whole `.claude` folder (`CLAUDE.md`, `settings.json`, `skills`) into `Workarea/.claude` before invoking `/sync`. `Workarea/.claude` is protected from the agent, so the user runs the copy. A fresh download never touches the base snapshot, so the Office changes can still be told apart.
1. **Office → Master changelist.** Take the mirror's shared-module changes since the recorded commit (`git diff <commit>..HEAD -- Tooling/<module>`), plus any difference from the base snapshot not explained by an earlier item. One item per change: kind (Feature, Fix, Problem, Seam), what, why, how to bring it to the Master in its generic form, tests, and the implemented form to match so the files converge. Sanitize: generic library code only; no business logic, data, identifiers, hostnames or credential names. Wiring never travels: describe only the hook it needs. The user picks the items; write the changelist to `Workarea/Sync/Office-To-Master.md`.
2. **Master → Office report.** Compare per shared file, three ways, all normalized by the package rename: base = `Workarea/.tools/sync/base/`, master = the new snapshot, mirror = `Workarea/tooling`.

   | Base → master | Base → mirror | Action |
   |---|---|---|
   | changed | unchanged | take the Master's file |
   | unchanged | changed | Office change: it must be on a changelist; keep it and report it if it is not |
   | changed | changed by items already sent | take the Master's file once every such item is verified present in it |
   | changed | changed, not yet sent | conflict: ask |

   Check every item of the previous changelist against the new Master. One that is missing or declined is reported, never dropped silently; a declined item is either removed at the Office or becomes a listed exception.
3. **Apply the picked items.** Copy the Master files into `Tooling/<module>` with the rename, docstrings and comments included. Leave packaging, `README.md` and `Docs/` alone, except to add dependencies the Master's imports now need. Where the Master changed a hook, a name or a signature (or implemented an item in a different form than sent), adapt `Tooling/Platform` and the Office code that uses it, and list each adaptation in the report. Run the full test suite.
4. **Check identity.** After applying, the normalized diff of every shared file against the Master is empty, apart from the listed exceptions. Report any residue.
5. **Record the state:** replace `Workarea/.tools/sync/base/` with the snapshot just applied, and record the new `tooling` commit and the item statuses.
6. **Check the Office config:** if the Master's `.claude/CLAUDE.md`, `settings.json` or `skills` differ from `Workarea/.claude`, print the copy commands for the user. Where the sync changes the Office's structure or plan, update `tooling/Docs/ARCHITECTURE.md` and `tooling/Docs/PLAN.md`, in the Office's own words, and commit them with step 7. Never copy the Master's `Docs/`. Check that `~/.claude/settings.json` pins neither `model` nor an effort level and repeats no key of `.claude/settings.json`; print the keys to remove, never a whole file, since it also holds that machine's own setup.
7. **Commit** the `tooling` changes as `CLAUDE.md` says.

## Master: apply the changelist
1. Take the changelist the user brought from the Office (`Office-To-Master.md`).
2. Check every item against the current Master code first; some may already be covered.
3. Implement each item in its best generic form, documented as `CLAUDE.md` asks. Match the implemented form the item gives, so the files converge; where the Master improves on it, the next Office sync carries the improvement back. Then check that the Master's own modules still work with it (run the full suite and the goldens); a shared change that breaks a Master consumer is fixed generically in the shared code, never by a special case.
4. Environment content goes to `Library/Platform`, never into a shared module. A new hook gets a neutral default.
5. Update `Docs/ARCHITECTURE.md`, `Docs/PLAN.md` and this skill's lists (shared modules, exceptions).
6. Run the tests on Windows and on Linux (the Office deploys the shared modules on Linux), then commit and push as `CLAUDE.md` says, so the next Office download carries the result.

## Office repositories
Never mention the Master, the sync or a migration in Office commits, code, docstrings, comments, docs or instructions. Office code reads as its own.

## When blocked
The Office machine is sandboxed. Whenever you cannot carry out a filesystem or git action (a sandbox, a permission, a missing tool), stop, state exactly what you could not do, print the precise terminal commands for the user to run, and wait. Never skip a step or work around it silently.