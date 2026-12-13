import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import pending_portrait_runs as pending


def test_recover_missed_dispatch_using_generation_not_id():
    run=dict(id=91,head_branch='main',status='completed',updated_at='2026-12-12T12:10:00Z',
             path='.github/workflows/'+pending.WORKFLOW)
    item=dict(id=17,created_at='2026-12-12T12:03:00Z',name='deliver-ly-example',
              expired=False,workflow_run={'id':91})
    now=datetime(2026,12,12,13,tzinfo=timezone.utc)
    def fetch(path):
        if 'workflows' in path:
            return {'workflow_runs':[run,dict(run,id=92,head_branch='unrelated')]}
        assert '/91/' in path
        if path.endswith('page=1'):
            return {'artifacts':[dict(item,name='stock-body-replay-ly-example')]*100}
        return {'artifacts':[item]}
    def discover(*rows):
        return pending.pending_runs(dict(artifacts=rows),fetch,now)
    old=dict(slug='ly-example',created_at='2026-12-12T09:05:00Z',artifact_id=23)
    assert discover(old)==[91]
    assert discover()==[91]
    assert discover(dict(old,artifact_id=17))==[]
    assert discover(dict(old,created_at='2026-12-12T12:18:00Z'))==[]
    item['expired']=True
    assert discover(old)==[]
    item['expired']=False
    run['status']='in_progress'
    assert discover(old)==[]
    run.update(status='completed',updated_at='2026-12-06T01:00:00Z')
    assert discover(old)==[]


def test_cover_refresh_superseded_by_cron_recovered_independently(tmp_path,monkeypatch,capsys):
    import source_supply
    import json
    inventory=tmp_path/'inventory.json'
    inventory.write_text(json.dumps(dict(artifacts=[dict(slug='ly-example',
            created_at='2026-12-12T09:05:00Z',artifact_id=5)])))
    monkeypatch.setattr(source_supply,'INVENTORY',inventory)
    def fetch(path):
        if pending.WORKFLOW in path:
            raise RuntimeError('body service unavailable')
        if 'workflows' in path:
            assert pending.COVER_WORKFLOW in path
            return dict(workflow_runs=[dict(id=78,head_branch='main',status='completed',
                updated_at=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),
                path='.github/workflows/'+pending.COVER_WORKFLOW)])
        assert path=='actions/runs/78/artifacts?per_page=100&page=1'
        return dict(artifacts=[dict(id=18,name='deliver-ly-example',expired=False,
            created_at='2026-12-13T10:00:00Z',workflow_run=dict(id=78))])
    monkeypatch.setattr(source_supply,'api',fetch)
    pending.main()
    result=capsys.readouterr()
    assert result.out=='78\n' and pending.WORKFLOW in result.err
    inventory.write_text(json.dumps(dict(artifacts=[dict(slug='ly-example',
            created_at='2026-12-13T10:00:00Z',artifact_id=18)])))
    pending.main()
    assert capsys.readouterr().out=='\n'
