---
name: sync
description: Keep the common framework libraries in step between this master repo at home and the office, where they live in the tooling workspace. Invoke as /sync at either end; it detects the machine and runs the matching half. Home is always the source of truth, only the common modules listed below ever cross, every difference is reported first and travels only if the user picks it, and intended per-environment differences never move.
---

# Sync

This repo at home is the single source of truth — the best, most generic, most optimized form of every library. The office holds a secondary copy of the common libraries only. Nothing crosses on its own: every difference is reported first, and only the items the user picks travel.

## What crosses
Only the **common modules** — the generic libraries that exist at both the home and the office. Everything else stays home. The common set:

- `Library/Utility`
- `Library/Database`
- `Library/Logging`
- `Library/Scheduler`
- `Library/App`
- `Library/Bloomberg`

This list is the whole definition of "common". A module not on it is never checked, copied or reported. Keep it current as the framework grows.

## Detect the end
- **Home** — the writable master repo (this one). You are improving the master.
- **Office** — launched from `Workarea`, with the master present as the `cAlgo` subfolder and the common libraries living in the `tooling` subfolder beside the office repos.

If it is unclear which end, ask once before touching anything.

## Telling intent apart
Every difference between the master and an office copy is one of three kinds:
- **Feature** — a capability added or removed. Offer it.
- **Fix** — a bug fix. Offer it.
- **Divergence** — code meant to differ by environment, listed below. Never offer it and never overwrite it; each side keeps its own form.

A difference inside a listed divergence is a divergence; any other is a feature or a fix, unless it is a new divergence, which gets listed. When a fix cannot be told from a deliberate difference, **ask** — a wrong guess either drops a fix or clobbers a deliberate difference.

## Known context-dependent divergences
Regions that differ by environment on purpose; nothing here ever crosses. The list is edited only in the master — keep it current as more are found.
- **`App/V1` proxy formatting** — the office runs behind a proxy and formats for it; home does not.

## Office — report, pick, apply
Always in this order, so the office's own edits can still be told apart from the master's:
1. **Report the office's changes** to the common modules against the `Workarea/cAlgo` still in place, before a newer master replaces it. One line each: `module · kind · what · why · signature`. Only generic library code — never business logic, data, identifiers, credentials, or anything specific to the office or its repos; anything tangled with office detail goes under "left behind", with the reason. The user picks which items travel home.
2. **The user replaces `Workarea/cAlgo`** with the newer master.
3. **Report what the master would change** in `Workarea/tooling`, module by module, in the same form. The user picks which items to apply.
4. **Apply only the picked items** from `Workarea/cAlgo/<module>` to `Workarea/tooling/<module>`, together with `Library/__init__.py`, without which the package does not import. Keep every divergence in its office form, merging around it rather than overwriting the file; on an empty `tooling`, take each divergence's office form from wherever it lives today. A master change the user declines is a divergence and travels home as a new entry for the list. Touch nothing outside the common set.
5. **Refresh the office config:** copy `Workarea/cAlgo/.claude/CLAUDE.md`, `settings.json` and `skills` into `Workarea/.claude` — never `ARCHITECTURE.md` or `PLAN.md`. The permission mode lives in each machine's own `~/.claude/settings.json` and never syncs.

## Home — apply the picked items
1. Take the items the user brought home.
2. Implement each properly into the master — the best, most generic, most optimized form, not a transcription. A new divergence goes into the list above, and so does an item that turns out to be environment-specific instead of being forced into the master. Update `.claude/ARCHITECTURE.md` and `.claude/PLAN.md` where the change warrants.
3. Stage the result; commit only as `CLAUDE.md` says.

## When blocked
The office machine is sandboxed. Whenever you cannot carry out a filesystem or git action — a sandbox, a permission, a missing tool — stop, state exactly what you could not do, and print the precise terminal commands for the user to run, then wait. Never skip a step or work around it silently.