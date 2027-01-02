# Person source discovery (review only)
This isolates the search inventory from production. Lin Yuan's 18 source types
are mapped to person-profile discovery routes; extra overseas archive routes
are included. No Lin Yuan seed IDs, credentials, DB, output or publisher are used.

`--index` imports a fresh public search-provider result export. The included
2027-01-02 snapshot came from actual searches; it is not a live search API or
an assertion that all platform APIs are available. Empty and blocked searches
are visible. The direct directory adapter discovers actual story URLs, requests
publisher metadata pages, reads exact VideoObject duration, and does not fetch
media. URL deduplication is not audiovisual same-program fingerprint dedup.
The Life Stories clips all belong to the same archival interview; separate
clip URLs are not four independent source events. Unknown or restricted
reuse remains quarantined. The results are links to view at the source only.

Run:
```sh
python -m unittest discover -s research/person_discovery
python research/person_discovery/discover.py --profile munger \
  --index research/person_discovery/munger-index-20270102.json \
  --out /tmp/munger-report.json --live
```

To add a person, create a validated profile and add that person's approved
first-party directory adapter (the existing adapter only supports Munger).
The searchable candidate inventory is separate from ASR/face/audio/video
validation and production. The production gate remains closed until authorized
media and actual identity/quality validation exist. This workflow cannot
publish or trigger videos, and shares no production secrets.

The bounded continuation entry point `expand.py` imports multiple dated index
exports, deduplicates canonical URLs and uses the original `linyuan/seed_scan.py`
round-robin cursor (two long queries and one broad query). It starts with the
Munger Academy source-event seeds and then rotates independent original source
publishers. The state and reports must be outside the repository. It does not
call a search API; the next-query batch is for a permitted search provider.
This is intentionally not the production `seed_pool_growth.py`, which is
hard-coded to Lin Yuan and can write the live DB and trigger dispatch.
