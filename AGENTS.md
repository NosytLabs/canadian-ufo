# AGENTS.md — AURORA (canadian-ufo-research)

Independent index of Canada's federal UAP file. Live: https://nosytlabs.github.io/canadian-ufo/

## Run / test
- Rebuild + publish: `sh 09-scripts/publish.sh` (builders → generate_pages → check_links → stage site/ into docs/).
- Link check: `python3 09-scripts/check_links.py` (expect 0 internal missing; external 403s from LAC/NUFORC are bot filters, verify in browser).

## Rules for agents
- `site/` is source, `docs/` is generated for GitHub Pages — never hand-edit docs/; edit site/ or builders in 09-scripts/, then run publish.sh.
- The 1GB PDF archive must not be committed.
- One logical change per commit; push to main.
