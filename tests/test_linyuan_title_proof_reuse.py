"""CPU proof reuse must not turn a model pass flag into a gate exemption."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import reuse_title_verification as reuse
import title_rewrite as T

ROOT=Path(__file__).resolve().parents[1]


def test_real_cpu_workflow_inline_python_compiles():
    import textwrap
    text=(ROOT/reuse.WORKFLOW).read_text()
    script=text.split("python -u - <<'PYCODE'\n",1)[1].split('\n        PYCODE',1)[0]
    compile(textwrap.dedent(script),reuse.WORKFLOW,'exec')


def single_candidate_audit(package):
    package['title_candidates']=[package['title']]
    package['title_rewrite']['review']['index']=0
    package['editorial_selection']=dict(selected_index=0,reviewed_count=1,accepted_count=1,
        candidates=[dict(title=package['title'],accepted=True)])
    return package


def fixture_rows():
    rows=[]
    specs=[('linyuan_0913_title.json','龙头','林园：龙头未定，先配置可能成为龙头的公司','龙头未定，如何配置公司'),
           ('linyuan_0913_landscape_title.json','高端消费','林园：高端消费需求旺盛，走访企业经营压力不大','高端消费需求是否依旧旺盛')]
    for fixture,subject,title,cover in specs:
        cues=json.loads((ROOT/'tests/fixtures'/fixture).read_text())['cues']
        source=''.join(c['text'] for c in cues)
        ids=[13,19,20] if fixture=='linyuan_0913_title.json' else [14,48]
        item=dict(title=title,cover_title=cover,subject=subject,evidence=[cues[i]['text'] for i in ids])
        package=T._package(item,source,dict(method='cpu_text_review',appeal=4,
            reason='单元测试构造的审核证明，用于检验精确来源绑定和不可篡改规则',
            **{k:True for k in T.CHECKS}),[item,item,item])
        rows.append(dict(fixture=fixture,passed=True,**single_candidate_audit(package)))
    return rows


def test_only_matching_complete_source_bound_cpu_results_are_reusable():
    rows=fixture_rows();reuse.validate_results(rows,ROOT)
    for mutate in (lambda r:r.pop(),lambda r:r[0].update(passed=False),
                   lambda r:r[0]['title_rewrite'].update(source_sha256='0'*64),
                   lambda r:r[0].update(title=r[0]['title']+'保证赚钱'),
                   lambda r:r[0]['title_rewrite']['review'].update(method='source_quote'),
                   lambda r:r[0]['title_rewrite']['review'].update(attribution_correct=False)):
        changed=deepcopy(rows);mutate(changed)
        with pytest.raises(ValueError):reuse.validate_results(changed,ROOT)


@pytest.mark.parametrize('count',[1,2,3])
def test_filtered_cpu_pool_keeps_review_and_selected_title_binding(count):
    rows=fixture_rows();row=rows[0]
    for i in range(1,count):
        title=f'林园：第{i}个单元测试候选'
        row['title_candidates'].append(title)
        row['editorial_selection']['candidates'].append(dict(title=title,accepted=False))
    row['editorial_selection']['reviewed_count']=count
    reuse.validate_results(rows,ROOT)
    mutations=[lambda r:r.update(title_candidates=[]),
        lambda r:r['title_candidates'].append(r['title']),
        lambda r:r['title_rewrite']['review'].update(index=99),
        lambda r:r['title_rewrite']['review'].update(index=True),
        lambda r:r['editorial_selection'].update(selected_index=99),
        lambda r:r['editorial_selection'].update(reviewed_count=99),
        lambda r:r['editorial_selection'].update(accepted_count=99),
        lambda r:r['editorial_selection']['candidates'][0].update(accepted=False),
        lambda r:r['editorial_selection']['candidates'][0].update(title='篡改后的候选')]
    for mutate in mutations:
        changed=deepcopy(rows);mutate(changed[0])
        with pytest.raises(ValueError):reuse.validate_results(changed,ROOT)


def test_actual_known_host_hypothesis_is_rejected_even_with_true_cpu_flags():
    rows=fixture_rows();row=rows[1]
    source=''.join(c['text'] for c in json.loads((ROOT/'tests/fixtures'/row['fixture']).read_text())['cues'])
    item=dict(title='林园：高端消费表现好，但一线白酒新品市场反馈未达预期？',
              cover_title='高端消费表现好，但新品市场反馈如何？',subject='高端消费',evidence=[source])
    package=T._package(item,source,dict(method='cpu_text_review',appeal=5,
        reason='这是旧真实模型曾错误通过的主持人假设，不能作为嘉宾结论',
        **{k:True for k in T.CHECKS}),[item,item,item])
    rows[1]={**row,**single_candidate_audit(package)}
    with pytest.raises(ValueError,match='host hypothesis'):reuse.validate_results(rows,ROOT)


def test_visited_scope_cannot_be_dropped_even_with_true_cpu_flags():
    rows=fixture_rows()
    rows[1]['title']='林园：高端消费需求旺盛，企业经营压力不大'
    with pytest.raises(ValueError,match='validated title evidence'):
        reuse.validate_results(rows,ROOT)


def test_real_162_host_stickiness_claim_cannot_pass_as_guest_evidence():
    rows=fixture_rows();row=rows[1]
    cues=json.loads((ROOT/'tests/fixtures'/row['fixture']).read_text())['cues']
    row['title_rewrite']['evidence']=[cues[21]['text'],cues[28]['text'],cues[51]['text']]
    with pytest.raises(ValueError,match='host/unknown'):reuse.validate_guest_fixture(row,ROOT)


def test_real_163_trend_adjustment_question_cannot_supply_guest_evidence():
    row=fixture_rows()[0]
    cues=json.loads((ROOT/'tests/fixtures'/row['fixture']).read_text())['cues']
    row['title_rewrite']['evidence']=[cues[14]['text'],cues[15]['text']]
    with pytest.raises(ValueError,match='host/unknown'):reuse.validate_guest_fixture(row,ROOT)


def test_real_165_guest_evidence_does_not_authorize_reversed_conclusion():
    row=fixture_rows()[0]
    row.update(title='林园：行业变化时要选龙头，比例控制是关键',cover_title='行业变化时选龙头')
    with pytest.raises(ValueError,match='negation was reversed'):reuse.validate_guest_fixture(row,ROOT)


def test_workflow_wrapper_never_erases_changed_cpu_test_rules():
    original='jobs:\n  check:\n    run: assert source_matches\n'
    wrapped='actions: read # TITLE_REUSE_GUARD\n# TITLE_REUSE_BEGIN\ncache_wrapper\n# TITLE_REUSE_END\n'+original
    assert reuse.canonical_workflow(wrapped)==reuse.canonical_workflow(original)
    assert reuse.canonical_workflow(wrapped.replace('assert source_matches','assert True'))!=reuse.canonical_workflow(original)
    with pytest.raises(ValueError):reuse.canonical_workflow('# TITLE_REUSE_BEGIN\nrest')
    old_queue="concurrency:\n  group: title-claim-check-${{ inputs.local_text_model || 'qwen3:8b' }}\n  cancel-in-progress: true\n"
    assert reuse.canonical_workflow(old_queue+original)==reuse.canonical_workflow(original)


def test_model_must_match_actual_cpu_response_evidence(tmp_path):
    folder=tmp_path/'linyuan/.llm_cache';folder.mkdir(parents=True)
    path=folder/'response.json'
    with pytest.raises(ValueError,match='No actual'):reuse.model_evidence(tmp_path,'qwen3:8b')
    path.write_text(json.dumps(dict(backend='local',model='qwen3:8b',content='actual result')))
    assert reuse.model_evidence(tmp_path,'qwen3:8b')==[path]
    with pytest.raises(ValueError,match='model differs'):reuse.model_evidence(tmp_path,'qwen3.5:9b')


@pytest.mark.parametrize('model',['qwen3:8b','qwen3.5:9b'])
def test_parallel_cases_require_both_passes_and_consistent_real_responses(tmp_path,model):
    rows=fixture_rows()
    source=tmp_path/'cases';output=tmp_path/'combined'
    for i,row in enumerate(rows):
        row['runtime']=dict(model=model,model_digest='a'*64,think=False)
        row['copy_identity']=dict(text_backend='local',text_model=model,model_digest='a'*64)
        folder=source/str(i);cache=folder/'linyuan/.llm_cache';cache.mkdir(parents=True)
        (folder/'title-claim-verification.json').write_text(json.dumps([row]))
        (cache/f'response-{i}.json').write_text(json.dumps(dict(backend='local',**row['runtime'],content='unit-test raw response')))
    assert reuse.merge_reports(source,output,ROOT,model=model)==rows
    assert len(list((output/'linyuan/.llm_cache').glob('*.json')))==2
    second=source/'1/title-claim-verification.json'
    second.unlink()
    with pytest.raises(ValueError,match='Both exact'):reuse.merge_reports(source,output,ROOT,model=model)
    second.write_text(json.dumps([{**rows[1],'passed':False}]))
    with pytest.raises(ValueError,match='validated title'):reuse.merge_reports(source,output,ROOT,model=model)


def test_production_aggregation_requests_the_same_model_as_both_real_cases():
    workflow=(ROOT/'.github/workflows/fc-production-deploy.yml').read_text()
    assert workflow.count('local_text_model: default')==2
    assert "from text_runtime import DEFAULT_MODEL" in workflow
    assert "merge_reports('/tmp/title-cases','/tmp/title-combined',model=DEFAULT_MODEL)" in workflow


def test_increased_job_wall_clock_preserves_evidence_but_request_budget_does_not():
    original='jobs:\n  check:\n    timeout-minutes: 40\n    run: actual_cpu(budget_sec=600)\n'
    longer=original.replace('timeout-minutes: 40','timeout-minutes: 90')
    assert reuse.canonical_workflow(original)==reuse.canonical_workflow(longer)
    assert reuse.canonical_workflow(original)!=reuse.canonical_workflow(longer.replace('budget_sec=600','budget_sec=10'))
    assert reuse.canonical_workflow(original)!=reuse.canonical_workflow(original.replace('timeout-minutes: 40','timeout-minutes: 1'))
