# ADR 0001: Item sites are a record of their own, read only by build

**Status.** Accepted (William, 12 December 2026, by the question tool; `HANDOFF.md` decision 27).

**Context.** Every v2 divergent item is generated at a site: the line of its passage that the approved proposal quotes, with an optional one-sentence note carrying William's aim for the item (decisions 15 and 26). A site is generation intent, so the near-miss twin, the judges and the worksheet must never see it. The sites could have been a field on `Question`, which keeps one file in step instead of two but puts generation intent into every reader of `questions.jsonl`, the judging and worksheet paths among them.

**Decision.** Sites are a `Site` record in `data/sites.jsonl`, one for each of every question's six mechanisms, which only `build` reads and only the divergent prompt receives (`$site_line`, `$site_note`). The build checks the whole file before its first call: a site for a passage without a question, for a mechanism its question does not use, twice for one mechanism, or with a line its passage does not contain, and any question mechanism without one, stops it. `scripts/write_sites.py` writes the file from the committed review pages and exports, with William's two replacement lines and eight notes set out in it.

**Consequences.** No command but `build` can carry a site by accident, and a wrong site costs no API call to find. The cost is another data file to keep in step with the questions, and a change that spans five modules (`schema`, `build`, `prompts`, `config`, `cli`): a question whose mechanisms change after the sites were written stops the next build until `scripts/write_sites.py` is run again.
