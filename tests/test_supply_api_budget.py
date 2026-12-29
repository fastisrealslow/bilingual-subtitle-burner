from pathlib import Path
import json
import sys
import pytest
import yaml

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'linyuan'))
import supply_api_budget as q


@pytest.mark.parametrize("kind",["dispatch","inventory"])
def test_low_core_budget_waits_outside_lease_once_then_rechecks(kind):
    calls=[]
    rows=iter([dict(remaining=0,limit=5000,reset=120),dict(remaining=4999,limit=5000,reset=3700)])
    assert q.available(kind,623,read=lambda:next(rows),now=lambda:100,sleep=calls.append)
    assert calls==[28]
    calls.clear()
    assert not q.available(kind,623,read=lambda:dict(remaining=2,limit=5000,reset=120),
                           now=lambda:100,sleep=calls.append)
    assert calls==[28]


@pytest.mark.parametrize("kind",["dispatch","inventory"])
def test_supply_waits_for_next_tick_when_reset_is_far(kind):
    assert not q.available(kind,623,read=lambda:dict(remaining=130,limit=5000,reset=2700),
                           now=lambda:100,sleep=lambda _:pytest.fail('Unexpected wait'))
    assert q.available(kind,623,read=lambda:dict(remaining=980,limit=1000,reset=2700))
    with pytest.raises(ValueError):
        q.available(kind,623,read=lambda:dict(remaining='5000',limit=5000,reset=2700))


def test_defer_no_writes_except_job_outputs(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(q,'available',lambda *a,**kw:False)
    for k in ('GITHUB_OUTPUT','GITHUB_STEP_SUMMARY'):monkeypatch.setenv(k,str(tmp_path/k))
    monkeypatch.delenv('COVER_REPLAY_RUNS',raising=False)
    q.main('dispatch')
    d=json.loads(Path('github-dispatch-receipt.json').read_text())
    assert d['admission_deferred']=='api_budget' and d['dispatched']==0 and not d['completed']
    assert Path('GITHUB_OUTPUT').read_text().strip()=='ready=false'
    monkeypatch.setenv('COVER_REPLAY_RUNS','123')
    with pytest.raises(RuntimeError):q.main('inventory')


def steps(name):
    doc=yaml.safe_load((ROOT/'.github/workflows'/f'linyuan-{name}.yml').read_text())
    return next(iter(doc['jobs'].values()))['steps']


def test_dispatch_and_inventory_guard_ledger_writes_but_not_publication():
    for name,actions in [('source-inventory',['python linyuan/source_supply.py',
                       'python linyuan/fc/catchup_from_inventory.py',
                       'git add -f linyuan/.automation/source_inventory.json']),
                       ('dispatch-runner',['python -u linyuan/fc/dispatch_on_runner.py'])]:
        seq=steps(name)
        start=next(i for i,s in enumerate(seq) if s.get('id')=='api_budget')
        for action in actions:
            i=next(i for i,s in enumerate(seq) if action in s.get('run',''))
            assert i>start and "steps.api_budget.outputs.ready == 'true'" in seq[i]['if']
    status=next(s for s in steps('source-inventory') if 'python linyuan/production_status.py' in s.get('run',''))
    assert 'steps.api_budget.outputs.ready' in status['env']['SUPPLY_BUDGET_READY']
    assert status['run'].index('== "false"')<status['run'].index('python linyuan/production_status.py')
    assert 'supply_api_budget' not in (ROOT/'.github/workflows/linyuan-publish-runner.yml').read_text()


def test_failed_field_without_delivery_wakes_dispatch_not_full_audit():
    seq=yaml.safe_load((ROOT/'.github/workflows/linyuan-produce-cn.yml').read_text())['jobs']['produce']['steps']
    inv=next(s for s in seq if 'gh workflow run linyuan-source-inventory' in s.get('run',''))
    cond=inv['if']
    assert "inputs.editorial_profile != 'field-story-v1'" in cond
    assert "steps.delivery_upload.outcome == 'success'" in cond
    assert "steps.private_upload.outcome == 'success'" in cond
    assert 'steps.render.outcome' not in cond
    wake=next(s for s in seq if 'gh workflow run linyuan-dispatch-runner' in s.get('run',''))
    assert 'always()' in wake['if'] and 'delivery_upload' not in wake['if']
