# Person-configured native discovery — review only

Phase one moves the existing Lin Yuan query lists unchanged into
`linyuan/source_profiles/linyuan.json`. Existing production entry points,
budgets, catalog paths, speaker/rights rules, workflows and dispatch remain
unchanged by default. No production mode is enabled for a new person.

The alternative profile (Munger) exercises the **same** native
`seed_growth.run` pipeline, including Bilibili search pagination,
round-robin query/verification queues, exact metadata, separately verified
uploader-series episodes, deduplication, and provider restriction cooldown.
It stores metadata in a separate workspace and never marks research metadata
as downloadable, media-verified, rights-approved or dispatchable. It cannot
use the production Bilibili cookie. A title reference is not speaker proof.

Example (no network by default):

```sh
python linyuan/source_profile_review.py --profile munger --workspace /tmp/munger-review
```

`--live` enables the native bounded metadata request path, only when access
is permitted. A provider restriction is not bypassed. Neither mode downloads
or publishes video; existing Lin Yuan production workflows are not invoked.
The Munger-specific source list is initial discovery configuration, not an
approved-source list.

Acceptance of this phase: existing native seed tests and profile regressions
pass, default query lists match the old values, two review workspaces do not
share state, and the same native engine rejects unrelated titles, independently
verifies series episodes, persists its cursor, stops on restrictions and never
promotes research metadata into production stock.

Remaining: parameterize other existing provider-specific discovery/admission
routes (Weibo, publisher archives, and other native providers), unify
download/admission against authorized actual source media, verify four
real Munger clips and run full production regression before any deployment.
