"""Run supply checks and recovery on Actions without a cloud account."""
import json
import os
from pathlib import Path
import time

import index as fc


class ExperimentSupplyStalled(RuntimeError):
    pass


def retire_hourly_timer(client, function, models, runtime):
    """Disable only dispatch, after proving the publication timer is intact."""
    def read():
        result = client.list_triggers_with_options(
            function, models.ListTriggersRequest(limit=100), {}, runtime)
        return {t.trigger_name: t for t in result.body.triggers}

    triggers = read()
    publish = triggers.get('publish')
    dispatch = triggers.get('dispatch')
    if not publish or publish.trigger_type != 'timer':
        raise RuntimeError('Publication timer is missing; keep dispatch unchanged')
    publish_config = json.loads(publish.trigger_config)
    import fc_cost_policy
    timer=fc_cost_policy.publish_timer()
    expected_payload=timer['payload']
    try:actual_payload=json.loads(publish_config.get('payload') or '{}')
    except (TypeError,ValueError):actual_payload=None
    normal=(publish_config.get('cronExpression')==fc_cost_policy.LEGACY_PUBLISH_CRON
            and actual_payload=={'triggerName':'publish'})
    recovery=(timer['recovery'] and publish_config.get('cronExpression')==timer['cron']
              and actual_payload==expected_payload)
    if (publish_config.get('enable') is not True or not (normal or recovery)
            or publish.qualifier != 'LATEST'):
        raise RuntimeError('Publication timer differs from daily four; keep dispatch unchanged')
    if not dispatch or dispatch.trigger_type != 'timer':
        raise RuntimeError('Dispatch timer is missing; inspect migration before changing anything')
    config = json.loads(dispatch.trigger_config)
    if config.get('enable') is not False:
        config['enable'] = False
        client.update_trigger_with_options(function, 'dispatch', models.UpdateTriggerRequest(
            body=models.UpdateTriggerInput(trigger_config=json.dumps(config))), {}, runtime)
    verified = read()
    if json.loads(verified['dispatch'].trigger_config).get('enable') is not False:
        raise RuntimeError('Hourly dispatch timer disable did not persist')
    actual_publish = verified['publish']
    if (json.loads(actual_publish.trigger_config) != publish_config
            or actual_publish.qualifier != publish.qualifier):
        raise RuntimeError('Publication timer changed during migration; inspect concurrent update')
    return {'dispatch_enabled': False, 'publish_enabled': True,
            'publish_cron': publish_config['cronExpression']}


def retire_timer():
    from alibabacloud_fc20230330.client import Client
    from alibabacloud_fc20230330 import models
    from alibabacloud_tea_openapi import models as api
    from alibabacloud_tea_util import models as util
    client = Client(api.Config(access_key_id=os.environ['ALIYUN_AK'],
        access_key_secret=os.environ['ALIYUN_SK'],
        endpoint='fcv3.' + os.environ.get('FC_REGION', 'cn-hangzhou') + '.aliyuncs.com'))
    return retire_hourly_timer(client, os.environ.get('FC_FUNCTION_NAME', 'fc-develop'),
        models, util.RuntimeOptions(connect_timeout=10000, read_timeout=60000, autoretry=False))


def large_field_gap_after_production(run_id):
    """An extra wakeup only. Small deficits can wait for the inventory receipt."""
    if (not run_id.isascii() or not run_id.isdecimal() or len(run_id)>18
            or os.environ.get('GITHUB_EVENT_NAME')!='workflow_dispatch'
            or os.environ.get('GITHUB_REF')!='refs/heads/main'
            or os.environ.get('METERED_BACKGROUND')!='false'):
        return False
    state=fc.load_state()
    if not any(e.get('production_dispatch_run_id')==int(run_id)
               and e.get('editorial_profile')==fc.experiment.TREATMENT
               for e in fc._latest_dispatches(state)):
        return False
    stock=fc.source_inventory(state)
    week=stock.get('week_reserve') or {}
    return bool(stock.get('inventory_fresh') and not week.get('full')
                and week.get('priority_shortfall',0)>fc.MAX_ACTIVE_SOURCES)


def field_first(event):
    """Bound archive recovery before ordinary retries can take every seat."""
    # Inventory catch-up calls this module directly, without starting
    # another workflow. Apply the same priority on that trusted path.
    inventory_call=os.environ.get('GITHUB_WORKFLOW_REF')==(
        fc.REPO+'/.github/workflows/linyuan-source-inventory.yml@refs/heads/main')
    if ((not inventory_call and os.environ.get('FIELD_RESERVE_FIRST')!='1')
            or fc.fc_cost_policy.ALIYUN_FC_ENABLED
            or os.environ.get('METERED_BACKGROUND')!='false'
            or os.environ.get('GITHUB_REPOSITORY')!=fc.REPO or os.environ.get('GITHUB_REF')!='refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME') not in ('push','workflow_dispatch','schedule','workflow_run')):
        return []
    import story_gap_dispatch as gaps
    state=fc.load_state()
    ready=fc.source_inventory(state)
    plan=ready.get('week_reserve') or {}
    if (not ready.get('inventory_fresh') or plan.get('priority_shortfall',0)<=fc.MAX_ACTIVE_SOURCES
            or sum(ready.get('ordinary_ready',{}).values())<fc.MAX_PUBLISH_PER_DAY):
        return []
    active=[r for status in ('queued','in_progress') for r in
        fc.gh('GET',f'/actions/workflows/{fc.WF_PRODUCE}/runs?status={status}&per_page=100',
              timeout=15)['workflow_runs']]
    names={r['display_title'].split(' · ')[-1] for r in active}
    existing=sum(r['slug'] in names and r.get('editorial_profile')==fc.experiment.TREATMENT
                 for r in fc._latest_dispatches(state))
    # The ordinary producer still owns all open seats when no eligible
    # evidence exists. No worker is held idle or displaced by this preference.
    room=min(2-existing,fc.MAX_ACTIVE_SOURCES-len(active),event.get('_refill_count',2))
    if room<=0:return []
    # A deployment already requests a full archive pass below. Run it
    # before filling ordinary seats, once, outside the admission lease.
    full = not inventory_call and os.environ.get('GITHUB_EVENT_NAME') == 'push'
    if full:
        event['_archive_pass_done'] = True
    issued=gaps.recover(full_scan=full,max_jobs=room)
    if not issued and state.get('published') and os.environ.get('GITHUB_ACTIONS')=='true':
        try:
            from field_source_recall import refresh_pages
            data=json.loads((gaps.ROOT/'dashboard/data.json').read_text())
            pages=refresh_pages(data if isinstance(data,list) else data['items'],state,fc,gaps.catalog()[0])
            if pages:event['_checked_event_pages']=pages
        except Exception as exc:
            print('补充节目元数据不可用，保留正常补库',type(exc).__name__,flush=True)
    return issued


def runner_field_nominations(items, state, runtime):
    """Only the runner has the research catalogue and its dependencies."""
    from field_source_recall import nominations
    return nominations(items, state, runtime)


def main():
    if not fc.TOKEN:
        raise RuntimeError('GITHUB_TOKEN is required for runner admission')
    receipt = {'backend': 'github', 'run_id': os.environ.get('GITHUB_RUN_ID'),
               'started_at': int(time.time()), 'completed': False}
    try:
        fc.log_event('github_dispatch', 'GitHub 调度开始：补库存及失败恢复')
        event = {'execution_backend': 'github'}
        finished=os.environ.get('FINISHED_PRODUCTION_RUN','')
        if finished:
            if not large_field_gap_after_production(finished):
                receipt.update(completed=True,admission_deferred='await_inventory')
                return receipt
            # Only the newly released seat. The standard dispatch lease and
            # live weekly/worker checks still run before any new admission.
            event['_refill_count']=1
        if os.environ.get('METERED_BACKGROUND')=='true':
            from private_supply import allowed
            if not allowed(fc.gh,fc.WF_PRODUCE,time.time()):
                receipt.update(completed=True, admission_deferred='metered_background')
                return receipt
            event['_refill_count']=1
        first=field_first(event)
        archive_checked=event.pop('_archive_pass_done',False)
        if first:
            # Do not issue a second admission against a potentially lagging
            # queue. The next normal trigger can use the remaining seats.
            receipt.update(completed=True,dispatch_result=dict(dispatched=len(first),
                experiment_supply=dict(status='replenishing',unread_story_jobs=first)))
            return receipt
        # The callback is never taken from serialized events. Match the original
        # trusted runner gate; the leased dispatcher also checks the actual deficit.
        if (os.environ.get('METERED_BACKGROUND')=='false'
                and os.environ.get('GITHUB_REPOSITORY')==fc.REPO
                and os.environ.get('GITHUB_REF')=='refs/heads/main'):
            result = fc.dispatch_handler(event, field_nominations=runner_field_nominations)
        else:
            result = fc.dispatch_handler(event)
        receipt['dispatch_result'] = result
        if result.get('production_receipt_unconfirmed'):
            raise RuntimeError('Production receipt unconfirmed; reconcile accepted run before continuing')
        if result.get('admission_busy') or result.get('inventory_unavailable'):
            receipt['migration_deferred'] = True
            return receipt
        transfer_failed = False
        use_fc=fc.fc_cost_policy.ALIYUN_FC_ENABLED
        receipt['aliyun_fc_enabled']=use_fc
        if not use_fc and result.get('requires_mainland_transfer'):
            receipt['mainland_deferred']=True
        if use_fc and result.get('requires_mainland_transfer'):
            from catchup_from_inventory import run_inventory_task, task_result
            task_id, task = run_inventory_task('dispatch-source-inventory')
            receipt['domestic_transfer'] = {'task_id': task_id,
                'status': task.status if task else 'Unknown', 'result': task_result(task)}
            transfer_failed = not task or task.status != 'Succeeded'
        supply=(result.get('experiment_supply') or {}).get('status')
        week=result.get('week_reserve')
        low=week['priority_shortfall']>0 if week else (result.get('field_reserve') or {}).get('low')
        # Scan outside the pipeline lease. The final dispatch re-checks the
        # latest ledger, running jobs, archive family and week under the lease.
        if (week and low and not archive_checked and not result.get('reserve_full') and not use_fc
                and not result.get('waiting_for_active_sources') and not transfer_failed
                and os.environ.get('GITHUB_REF')=='refs/heads/main'
                and os.environ.get('GITHUB_EVENT_NAME') in ('push','workflow_dispatch','schedule','workflow_run')
                and os.environ.get('METERED_BACKGROUND')=='false'):
            from story_gap_dispatch import recover as recover_gaps
            gaps=([] if finished and result.get('dispatched') else
                  recover_gaps(full_scan=bool(finished) or
                      os.environ.get('GITHUB_EVENT_NAME') in ('push','workflow_dispatch'),
                      **({'max_jobs':1} if finished else {})))
            if gaps:
                supply='replenishing'
                result.setdefault('experiment_supply',{}).update(status=supply,unread_story_jobs=gaps)
                result['dispatched']=int(result.get('dispatched') or 0)+len(gaps)
        if (not result.get('reserve_full') and not result.get('waiting_for_active_sources')
                and (supply=='stalled' or (supply!='replenishing' and low))
                and (not transfer_failed or (task and task.status=='Failed'))
                and (os.environ.get('GITHUB_EVENT_NAME') in {'schedule','workflow_run'} or
                     (week and os.environ.get('GITHUB_EVENT_NAME') in {'push','workflow_dispatch'}
                      and os.environ.get('GITHUB_REF')=='refs/heads/main'))
                and os.environ.get('METERED_BACKGROUND')=='false'):
            # Archive discovery never runs instead of ordinary admission.
            # Preserve the stalled alert unless a new story job was accepted.
            from archived_story_dispatch import recover
            slug=recover()
            if slug:
                result.setdefault('experiment_supply',{}).update(status='replenishing',archive_event_job=slug)
                result['dispatched']=int(result.get('dispatched') or 0)+1
        if transfer_failed:
            raise RuntimeError('Domestic transfer unresolved; retain task ID and hourly timer')
        if (result.get('experiment_supply') or {}).get('status')=='stalled':
            raise ExperimentSupplyStalled('实验库存不足且没有实验补产任务：日更正常不代表实验正常；见真实库存与调度回执')
        # No FC invocation is used to disable/read back these control-plane timers.
        # Run admission successfully first, so a broken runner cannot strand supply.
        if use_fc:receipt['timers'] = retire_timer()
        receipt['completed'] = True
        return receipt
    except Exception as exc:
        message = str(exc).lower()
        if isinstance(exc,ExperimentSupplyStalled):
            receipt['failure']={'category':'experiment_supply_stalled','material_rejected':False,
                'reason':str(exc)}
        elif 'current user is in debt' in message or 'account in debt' in message:
            receipt['failure'] = {
                'category': 'cloud_account_billing', 'provider': 'aliyun_fc',
                'retryable_without_external_change': False,
                'material_rejected': False,
                'reason': '阿里云账户欠费，中转/控制面不可用；恢复账户后再试'}
        else:
            receipt['failure'] = {'category': 'dispatch_runtime',
                                  'error_type': type(exc).__name__,
                                  'material_rejected': False}
        raise
    finally:
        fc.flush_logs()
        result=receipt.get('dispatch_result') or {}
        week=result.get('week_reserve')
        if week and os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
                print(f"滚动排期覆盖 {week['covered']}/{week['target']}，"
                      f"现场 {week['priority_covered']}/{week['priority_target']}，"
                      f"仍缺 {week['shortfall']}，本轮新派 {result.get('dispatched',0)} 份母片。"
                      "运行中的任务不计入成片。",file=out)
        Path('github-dispatch-receipt.json').write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2))
        print(json.dumps(receipt, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
