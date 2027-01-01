const test = require('node:test');
const assert = require('node:assert/strict');
const {reconcile, remaining, continuity} = require('../site/production-status.js');
const now = 1789531200;
test('backlog goals show inspected disjoint counts, not queue size or publication success',()=>{
  const data=supply(147);
  data.backlog={ordinary:{target:900,verified:147},treatment:{target:300,verified:0},
    seeds:{target:10000,verified:4841},in_flight_counted:false,quality_gates_relaxed:false};
  const result=continuity(data,now);
  assert.match(result.message,/普通 147\/900、实验 0\/300/);
  assert.match(result.message,/独立视频种子 4841\/10000/);
  assert.match(result.message,/不含排队任务/);
  data.backlog.ordinary.verified=null;
  assert.match(continuity(data,now).message,/普通 待核对\/900/);
  data.backlog.in_flight_counted=true;
  assert.doesNotMatch(continuity(data,now).message,/扩库目标/);
});
const keys = ['ts','failed','published_parts','processed_part_indices','source_check_retry_after','weekly_full_week'];
function snapshot(entry, status) {
  return {updated_at:now,tasks:[{slug:entry.slug,status,detail:'checked',
    signature:Object.fromEntries(keys.map(k=>[k,entry[k]??null]))}]};
}

test('latest terminal row removes eight ghost pending rows',()=>{
  const latest={slug:'ly-0906-12a951',ts:9,failed:true};
  const dispatched=[latest,...Array.from({length:8},(_,ts)=>({slug:latest.slug,ts}))];
  const result=reconcile({dispatched,published:{}},snapshot(latest,'failed'),now);
  assert.equal(result.tasks.length,1);
  assert.equal(result.failures.length,1);
  assert.equal(result.pending.length,0);
});
test('paused history and reserved whole interview are distinct',()=>{
  const e={slug:'mother',ts:1};
  assert.equal(reconcile({dispatched:[e]},snapshot(e,'paused'),now).history.length,1);
  assert.equal(reconcile({dispatched:[e]},snapshot(e,'reserved'),now).pending.length,1);
});
test('stale or unavailable snapshot never invents a running job',()=>{
  const e={slug:'mother',ts:1};
  const old=snapshot(e,'running');old.updated_at=now-4*3600;
  for (const data of [null,old]) {
    const result=reconcile({dispatched:[e]},data,now);
    assert.equal(result.pending.length,0);
    assert.equal(result.tasks[0].status,'unknown');
  }
});
test('state write after snapshot supersedes stale running status',()=>{
  const e={slug:'mother',ts:1};
  const result=reconcile({dispatched:[{...e,failed:true}]},snapshot(e,'running'),now);
  assert.equal(result.tasks[0].status,'failed');
});
test('new publication receipt beats a previously ready snapshot',()=>{
  const e={slug:'mother',ts:1};
  const result=reconcile({dispatched:[e],published:{mother:{bvid:'BVdone',parts_total:1}}},snapshot(e,'ready'),now);
  assert.equal(result.tasks[0].status,'complete');
  assert.equal(result.pending.length,0);
});
test('noncontiguous processed indices and single published receipts close batches',()=>{
  assert.equal(remaining({slug:'m'}, {published:{m:{parts_total:1,bvid:'BVdone'}}}),false);
  assert.equal(remaining({slug:'m',published_parts:1,processed_part_indices:[1,2]},
    {published:{m:{parts_total:3}}}),false);
  assert.equal(remaining({slug:'m',published_parts:1,processed_part_indices:[2]},
    {published:{m:{parts_total:3}}}),true);
});

function supply(stock, target = 4) {
  return {updated_at:now, inventory_updated_at:now,
    continuity:{verified_daily_stock:stock,daily_target:target,quality_gates_relaxed:false}};
}
test('zero daily stock warns even when a weekly interview and active jobs exist',()=>{
  const data=supply(0);
  data.inventory={verified_weekly_full:1};
  data.continuity.active_or_recovering_sources=6;
  assert.equal(continuity(data,now).status,'stockout');
  assert.match(continuity(data,now).message,/每日 4 条/);
});
test('daily supply warns below target and does not claim publication when covered',()=>{
  assert.equal(continuity(supply(3),now).status,'at_risk');
  assert.equal(continuity(supply(4),now).status,'covered');
  assert.match(continuity(supply(4),now).message,/不代表已经发布/);
});
test('normal reserve cannot hide an experiment that is entirely falling back',()=>{
  const data=supply(18);
  data.publishing_experiment={active:true,status:'needs_attention',actual_treatment_published:0,
    valid_comparison_days:0,consecutive_fallbacks:4};
  assert.equal(continuity(data,now).status,'at_risk');
  assert.match(continuity(data,now).message,/实验尚未达标/);
  const e={slug:'experiment',ts:1};
  const result=reconcile({dispatched:[e]},snapshot(e,'experiment_fallback'),now);
  assert.equal(result.failures.length,1);
  assert.equal(result.pending.length,0);
  data.publishing_experiment.verified_treatment={landscape:4,portrait:0};
  assert.match(continuity(data,now).message,/横屏 4 条、竖屏 0 条/);
});

test('daily two-treatment requirement stays visible despite ordinary stock',()=>{
  const data=supply(137);
  data.publishing_experiment={active:true,status:'needs_attention',actual_treatment_published:9,
    valid_comparison_days:1,consecutive_fallbacks:5,
    daily_requirement:{active:true,actual_treatment:0,stable_7_complete_days:false}};
  const result=continuity(data,now);
  assert.equal(result.status,'at_risk');
  assert.match(result.message,/今日实验稿 0\/2/);
  assert.match(result.message,/尚未连续七个完整日/);
});
test('healthy daily progress is informative, not a permanent experiment alarm',()=>{
  const data=supply(140);
  data.publishing_experiment={active:true,status:'ready',
    daily_requirement:{active:true,actual_treatment:2,gap_by_now:0,stable_7_complete_days:true}};
  assert.equal(continuity(data,now).status,'covered');
  assert.match(continuity(data,now).message,/今日实验稿 2\/2/);
  assert.match(continuity(data,now).message,/最近七个完整日均达到/);
});
test('future slots are not late when the reserve and previous seven days are proven',()=>{
  const data=supply(140);
  data.publishing_experiment={active:true,status:'ready',
    daily_requirement:{active:true,actual_treatment:0,gap_by_now:0,stable_7_complete_days:true}};
  assert.equal(continuity(data,now).status,'covered');
  assert.match(continuity(data,now).message,/今日实验稿 0\/2/);
  data.publishing_experiment.daily_requirement.gap_by_now=2;
  assert.equal(continuity(data,now).status,'at_risk');
});
test('unconfirmed active experiment never inherits ordinary stock coverage',()=>{
  const data=supply(140);data.publishing_experiment={active:true,status:'unknown'};
  assert.equal(continuity(data,now).status,'at_risk');
  assert.match(continuity(data,now).message,/实验状态尚未确认/);
});
test('seven-day floor shortfall cannot be hidden by active production',()=>{
  const data=supply(0);
  data.continuity.plan={minimum_week_shortfall:14};
  data.continuity.active_or_recovering_sources=6;
  assert.match(continuity(data,now).message,/每天至少 2 条、争取 3 条/);
  assert.match(continuity(data,now).message,/未来七天至少缺 14 条/);
});
test('missing, stale, malformed or relaxed inventory is never treated as covered',()=>{
  const stale=supply(12);stale.inventory_updated_at=now-4*3600;
  const relaxed=supply(12);relaxed.continuity.quality_gates_relaxed=true;
  const future=supply(12);future.updated_at=now+120;
  for (const data of [null,{},stale,relaxed,future,supply(null),supply('12'),supply(-1),supply(12,0)])
    assert.equal(continuity(data,now).status,'unknown');
});


test('actual 21 stock split warns at one day and cannot fill missing portrait slots',()=>{
  const data=supply(21);
  data.continuity.plan={version:2,verified_by_layout:{portrait:4,landscape:17},
    daily_by_layout:{portrait:3,landscape:1},reserve_targets_by_layout:{portrait:10,landscape:2}};
  const result=continuity(data,now);
  assert.equal(result.status,'at_risk');
  assert.match(result.message,/折算 1 天/);
  assert.match(result.message,/未来七天还缺竖屏 17、横屏 0 条/);
  assert.match(result.message,/储备目标还缺 6 条/);
  data.continuity.plan.verified_by_layout={portrait:0,landscape:21};
  assert.match(continuity(data,now).message,/折算 0 天/);
  data.continuity.plan.verified_by_layout={portrait:4,landscape:20};
  assert.equal(continuity(data,now).status,'unknown');
});

test('current daily target replaces obsolete two-to-three floor in new zero-stock plans',()=>{
  const data=supply(0);data.continuity.plan={version:2};
  assert.match(continuity(data,now).message,/未来七天目标共 28 条/);
  assert.doesNotMatch(continuity(data,now).message,/争取 3 条/);
});

test('weekly plan uses distinct matched slots, even with excess ordinary stock',()=>{
  const data=supply(32);
  data.continuity.plan={version:3,includes_unfinished_production:false};
  data.continuity.week_reserve={target:28,covered:17,shortfall:11,priority_covered:3,
    priority_target:14,priority_shortfall:11,full:false};
  const r=continuity(data,now);
  assert.equal(r.status,'at_risk');
  assert.match(r.message,/17\/28.*现场 3\/14.*还缺 11/);
  data.continuity.week_reserve.full=true;
  assert.equal(continuity(data,now).status,'unknown');
  Object.assign(data.continuity.week_reserve,{covered:28,shortfall:0,priority_covered:14,priority_shortfall:0});
  assert.match(continuity(data,now).message,/暂停新派单/);
  assert.equal(continuity(data,now+10800).status,'unknown');
});

test('two weeks count only verified files and never treat old targets as full',()=>{
  const data=supply(56);
  data.continuity.plan={version:3,planning_days:14,includes_unfinished_production:false};
  const w=data.continuity.week_reserve={planning_days:14,target:56,covered:30,shortfall:26,
    priority_covered:2,priority_target:28,priority_shortfall:26,full:false};
  assert.match(continuity(data,now).message,/未来两周.*30\/56.*现场 2\/28.*还缺 26/);
  w.target=28;
  assert.equal(continuity(data,now).status,'unknown');
  Object.assign(w,{target:56,covered:56,shortfall:0,priority_covered:28,priority_shortfall:0,full:true});
  assert.equal(continuity(data,now).status,'covered');
  w.planning_days=7;
  assert.equal(continuity(data,now).status,'unknown');
});

test('two-week notice shows the first missing slot without counting a partial forecast',()=>{
  const data=supply(25);
  data.continuity.plan={version:3,planning_days:14,includes_unfinished_production:false};
  const slots=Array.from({length:56},(_,i)=>({slot:'2027-01-02 21',covered:i<4||i>=35}));
  const w=data.continuity.week_reserve={target:56,covered:25,shortfall:31,
    priority_covered:2,priority_target:28,priority_shortfall:26,full:false,slots};
  assert.match(continuity(data,now).message,/首个缺口在北京时间 2027-01-02 21:00/);
  w.slots.pop();
  assert.doesNotMatch(continuity(data,now).message,/首个缺口/);
});
