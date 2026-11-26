---
name: company-memory
description: Use the repo's shared memory before and after work. Trigger at the start of a task in a repo that has tools/company_memory.py, when you need project context, decisions or open work, when the user corrects you, and after editing documentation.
---

# company-memory: the repo is the memory

The chat is disposable; this repo is the memory. Rules live in `AGENTS.md`; this skill only says which command to run when.

| When | Run | Then |
|---|---|---|
| Session start (Claude Code does it via the SessionStart hook) | `python3 tools/company_memory.py start` | If it warns about divergence or local changes, stop and report |
| Before a task | `python3 tools/company_memory.py context "<task>" --target <deliverable path>` | Read the listed sources in order, in this turn, even if you read them earlier in the session |
| Looking something up | `python3 tools/company_memory.py find "<query>"` | Open the top result; if there is no match, say so rather than guessing |
| The user corrects you | Edit the canonical source for that topic (see `memory/INDEX.md`) | Add a regression test if the error is checkable by code |
| A decision is made | Add a row to `DECISIONS.md` with date and who decided | Never mark your own inference as `DECIDED` |
| After editing docs | `python3 tools/company_memory.py build && python3 tools/company_memory.py check` | Fix errors; treat warnings as maintenance that is due |
| Committing | `git add <your paths, one by one>` | If the pre-commit scan blocks, remove the key or term; never `--no-verify` |
