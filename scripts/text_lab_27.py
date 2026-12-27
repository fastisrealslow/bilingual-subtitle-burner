"""Wake only the existing daily scheduler for a verified, overdue fourth slot."""
import time, json, os
from fc import index as fc
import publish_clock
import fc_cost_policy
def main():
    if (not fc_cost_policy.RUNNER_PUBLISH_ENABLED or not fc_cost_policy.CI_CLOCK_ENABLED
        or os.environ.get("GITHUB_REPOSITORY")!=publish_clock.REPO):
        return 'inactive'
    def check():
        state=fc.load_state()
        now=time.time()
        today=time.strftime('%Y-%m-%d',time.gmtime(now+8*3600))
        daily=state['daily_publish']
        if (today!='2026-12-27' or daily['date']!=today or daily['count']!=3
            or set(daily['published_hours'])!={10,14,16}
            or fc.due_publication_slots(state,now)!=[today+' 21'] or fc.catchup_deficit(state)!=1
            or any(x.get('uploading') for x in fc._latest_dispatches(state))):
            return False
        return True
    if not check():return 'not due or busy'
    from catchup_from_inventory import publication_preflight
    status=publication_preflight(wait_seconds=0)
    if not status['invoke']:return status['reason']
    state=fc.load_state()
    stock=json.loads(fc.gh('GET',f'/contents/{fc.SOURCE_INVENTORY_KEY}?ref=main',raw=True))
    if time.time()-stock['updated_at']>10200:return 'prior inventory nearly expired'
    plan=fc.inventory_catchup_request(state,stock)
    if not plan or plan.get('makeup_slot')!='2026-12-27 21':return 'no verified due item'
    if not check():return 'no longer due'
    return publish_clock.request(fc.gh)
print('CLOCK RESULT',main())
