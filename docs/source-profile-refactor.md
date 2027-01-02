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

Phase two wires the same native Weibo topic rotation, search result extraction,
exact post identity checks, duplicate video detection and durable cooldown
into the profile-aware `seed_pool_growth.run` entry point. Review runs require
an explicitly supplied permitted Weibo session; there is no automatic visitor
fallback for review profiles. The offline test injects synthetic API responses,
not real source access. Weibo remains unavailable for live Munger testing
until legitimate access is established. Neither signed media URLs nor
session tokens are persisted in review checkpoints.

Acceptance of this phase: existing native seed tests and profile regressions
pass, default query lists match the old values, two review workspaces do not
share state, and the same native engine rejects unrelated titles, independently
verifies series episodes, persists its cursor, stops on restrictions and never
promotes research metadata into production stock.

Phase three wires the native YouTube public metadata and Sina public player
metadata search/dedup paths into the same pool. Review callers must supply
an explicitly permitted fetcher. No Lin Yuan playlist or channels are reused
for another person; no streaming URL, credentials, playback manifest or media
bytes are persisted. The exact metadata identity tests are offline fixtures.
The Paper requires a separately verified person-specific publisher tag; review
reports it as not configured instead of borrowing Lin Yuan's tag.

Remaining: parameterize other existing provider-specific discovery/admission
routes (The Paper, other native publishers/seed refresh), unify
download/admission against authorized actual source media, verify four
real Munger clips and run full production regression before any deployment.

### Local media admission (phase four)

The same `source_profile_review.py` entry point now accepts an explicitly
supplied local media file and a matching evidence JSON. It uses the original
`ci_fetch_bilibili.validate_media` audio/video/decode gates and checks resolution,
SHA-256, source restriction/processing evidence and the requested native
episode duration. The profile also holds the native language and adapter.
No media or evidence text is committed or uploaded. Local media intake does
not count as approved raw stock or prove the actual speaker.

For an independently received, permitted original file, example:

```sh
python linyuan/source_profile_review.py --profile munger \
    --workspace /tmp/munger-review --local-video /tmp/original.mp4 \
    --evidence /tmp/original-evidence.json --episodes 4
```

Evidence must be based on the actual source, not guessed: profile, SHA-256,
acquisition (user-provided for processing or publisher-permitted download),
`explicit_restriction=false`, `internal_processing_allowed=true`, and optionally
expected duration. Synthetic fixtures and historical project artifacts are
only for regression. Neither can be rendered as new original material.
The native bilingual command uses existing `produce.py` strict highlights,
VLM gate, translation, covers and manifest; `--execute` is explicit, requires an
authorized model-processing flag and available native model runtime, and is
blocked in public Actions. Output is isolated and still requires human identity
and editorial review; no publication occurs. The Chinese production adapter is
unchanged; only shared local media checks are available for it in review.

Four real new Munger outputs still require a permitted long original recording
and an authorized model runtime. The review path never fetches or extracts
blocked footage from a media page.

### Seed scale and index backlog (phase five)

The review CLI now takes `--target 20000` without changing production limits.
Munger's event-year/category queries cover 1994–2023 Berkshire meetings,
Daily Journal meetings, named interviews and investment themes (266 distinct
query strings). Search capacity is not the same as distinct verified seeds.

The isolated public-index import preserves research leads keyed by exact
platform parent ID or official chapter URL. Query variations, Bilibili parts,
tracking parameters and repeated imports cannot inflate the index. A lead
never enters the verified native seed census or media inventory, regardless
of approval-looking input fields. No provider request is made by import.

```sh
python linyuan/source_profile_review.py --profile munger \
  --workspace /tmp/munger-review --target 20000 \
  --index-file docs/munger-public-index-leads-20270102.json
```

Real public-index search on 2027-01-02 found 147 filtered video URLs.
Against retained earlier exact video references, 112 are newly indexed.
The union is 169 leads (93 Bilibili, 28 CNBC archive, 20 YouTube, 18 Douyin,
10 Haokan). These are platform identities, not deduplicated original footage
or confirmed speaker identity. The offline import admitted 169 references,
zero verified seeds or media, and a repeated import added zero.
Provider restrictions have not been retried or bypassed. Once independently
permitted metadata access is restored, the native exact identifier/author/
duration verifier must independently admit each source before it counts
towards 20,000. No assurance that 20,000 distinct eligible parent videos
actually exist; the target is an aspiration, not claimed inventory.

`--stage-bili-index` stages 93 of those references into the existing Bilibili
exact-metadata pending queue offline. Existing pending records and cooldowns
are preserved. It makes zero provider requests; live verification is a
separate operation subject to provider access and restriction handling.
