# Exclusions

**Status:** `CURRENT`

What must never be written in this repo, by anyone. Describe categories here, never the private values themselves.

- Keys, tokens and passwords: they live in an ignored `.env.<name>` file on each machine.
- Personal data the owner has not chosen to share: family names, home addresses, IDs, health.
- Anything a client or employer shared in confidence.

## Blocking specific terms

To make the pre-commit hook block exact terms (a real name, an internal hostname, a client), list them one per line in `.memory-exclusions` at the repo root. That file is ignored by git, so the private list never enters the repo. Configure it on every machine that commits.
