import json, time, hashlib
from pathlib import Path
import source_selection as S
case = json.loads(Path("tests/fixtures/linyuan_keynote_topic_questions.json").read_text())
cues = case['cues']
before = json.dumps(cues, ensure_ascii=False)
d = {}
t = time.monotonic()
rows = S.select(cues,whole_source=True,limit=None,diagnostics=d,prefer_complete=True)
assert json.dumps(cues, ensure_ascii=False)==before
assert all(S.boundary_error(cues,p) is None for p in rows)
print('CHAPTER27 '+json.dumps(dict(policy=S.editorial.CONTENT_POLICY, minimum=S.editorial.MIN_SECONDS,
    digest=hashlib.sha256(before.encode()).hexdigest(),count=len(cues),
    valid=[[x['start'],x['end']] for x in rows], methods=[x['selection_method'] for x in rows],
    seconds=round(time.monotonic()-t,4))))
assert [[x['start'],x['end']] for x in rows]==case['expected_ranges']
