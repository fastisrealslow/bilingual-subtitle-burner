/* Current task projection; history rows are retained in fc_state for audit. */
(function (root) {
  const signatureKeys = ['ts', 'failed', 'published_parts', 'processed_part_indices',
    'source_check_retry_after', 'weekly_full_week'];
  const pendingStatuses = new Set(['running', 'queued', 'retry_queued', 'ready',
    'reserved', 'awaiting_validation', 'awaiting_run']);
  function latestDispatches(state) {
    const latest = new Map();
    for (const entry of state.dispatched || []) {
      if (!entry.slug) continue;
      const current = latest.get(entry.slug);
      if (!current || Number(entry.ts || 0) >= Number(current.ts || 0)) latest.set(entry.slug, entry);
    }
    return [...latest.values()];
  }
  function remaining(entry, state) {
    const pub = (state.published || {})[entry.slug];
    const total = Number((pub || {}).parts_total || entry.parts_total || 0);
    if (pub && total <= 1) return false;
    if (!total) return !pub;
    const done = new Set(entry.processed_part_indices || []);
    for (let i = 0; i < Number(entry.published_parts || 0); i++) done.add(i);
    for (let i = 0; i < total; i++) if (!done.has(i)) return true;
    return false;
  }
  function reconcile(state, snapshot, now = Date.now() / 1000) {
    const fresh = snapshot && now - Number(snapshot.updated_at || 0) < 3 * 3600;
    const bySlug = new Map(((snapshot || {}).tasks || []).map(t => [t.slug, t]));
    const tasks = latestDispatches(state).map(entry => {
      const saved = bySlug.get(entry.slug);
      const matches = fresh && saved && signatureKeys.every(k =>
        JSON.stringify(entry[k] ?? null) === JSON.stringify((saved.signature || {})[k] ?? null));
      let status = 'unknown', detail = '状态尚未核对，不计为生产中';
      if (!remaining(entry, state)) { status = 'complete'; detail = '本批次已处理完毕'; }
      else if (matches) ({status, detail} = saved);
      else if (entry.failed) { status = 'failed'; detail = entry.last_error || '素材验收未通过'; }
      return {...entry, ...(matches ? saved : {}), status, detail};
    });
    return {fresh, tasks, pending: tasks.filter(t => pendingStatuses.has(t.status)),
      history: tasks.filter(t => ['paused', 'obsolete', 'excluded', 'unknown', 'interrupted'].includes(t.status)
        || (['failed', 'validation_failed'].includes(t.status) && now - Number(t.ts || 0) > 7 * 86400)),
      failures: tasks.filter(t => ['failed', 'validation_failed', 'experiment_fallback'].includes(t.status))};
  }
  function continuity(snapshot, now = Date.now() / 1000) {
    const data = snapshot && snapshot.continuity;
    const fresh = snapshot && [snapshot.updated_at, snapshot.inventory_updated_at].every(
      ts => Number(ts) > 0 && now - Number(ts) >= -60 && now - Number(ts) < 3 * 3600);
    const stock = data && data.verified_daily_stock;
    const target = data && data.daily_target;
    if (!fresh || !data || !Number.isInteger(stock) || stock < 0
      || !Number.isInteger(target) || target <= 0 || data.quality_gates_relaxed !== false) {
      return {status: 'unknown', message: '每日供应尚未取得有效库存核对，不能保证更新频率。'};
    }
    if (data.plan?.version === 3) {
      const w = data.week_reserve;
      const days = data.plan.planning_days ?? 7;
      const horizon = days === 14 ? '两周' : '七天';
      if (!w || ![7, 14].includes(days) || w.target !== days * target
        || (w.planning_days !== undefined && w.planning_days !== days) || ![w.covered, w.shortfall, w.priority_covered, w.priority_target, w.priority_shortfall]
        .every(n => Number.isInteger(n) && n >= 0) || w.covered + w.shortfall !== w.target
        || w.priority_covered + w.priority_shortfall !== w.priority_target || w.priority_target > w.target
        || w.priority_covered > w.covered || w.priority_shortfall > w.shortfall || w.full !== (w.shortfall === 0)
        || data.plan.includes_unfinished_production !== false) {
        return {status:'unknown', message:'库存待重新核验。'};
      }
      const gap = Array.isArray(w.slots) && w.slots.length === w.target &&
        w.slots.find(s => s?.covered === false);
      const next = gap && /^\d{4}-\d\d-\d\d (10|14|16|21)$/.test(gap.slot) ?
        `按当前库存，首个缺口在北京时间 ${gap.slot}:00。` : '';
      const action = w.full ? `${horizon}已覆盖，暂停新派单。` :
        `自动补库还缺 ${w.shortfall} 条，其中现场 ${w.priority_shortfall} 条。`;
      return {status: !stock ? 'stockout' : (!w.full || data.status === 'at_risk') ? 'at_risk' : 'covered',
        message:`每日 ${target} 条，未来${horizon}可覆盖 ${w.covered}/${w.target} 个档位，现场 ${w.priority_covered}/${w.priority_target}。合格日常库存 ${stock} 条。${action}${next}在制任务不计入，发布时会再次核验。`};
    }
    if (stock === 0) return {status: 'stockout',
      message: `日常合格成片库存为 0，每日 ${target} 条更新目标目前无法保障；${data.plan?.version === 2 ? `未来七天目标共 ${7 * target} 条。` : data.plan ? '每天至少 2 条、争取 3 条的底线也尚未达到，未来七天至少缺 '+data.plan.minimum_week_shortfall+' 条。' : ''}生产、候选和周日预留片不计入日常储备。`};
    const experiment = snapshot.publishing_experiment;
    const requirement = experiment && experiment.daily_requirement;
    const backlog = snapshot.backlog;
    const goalRow = row => row && Number.isInteger(row.target) && row.target > 0
      && (row.verified === null || Number.isInteger(row.verified) && row.verified >= 0);
    const backlogWarning = backlog && backlog.in_flight_counted === false && backlog.quality_gates_relaxed === false
      && [backlog.ordinary, backlog.treatment, backlog.seeds].every(goalRow)
      ? ` 扩库目标（不含排队任务）：普通 ${backlog.ordinary.verified ?? '待核对'}/${backlog.ordinary.target}、实验 ${backlog.treatment.verified ?? '待核对'}/${backlog.treatment.target}；独立视频种子 ${backlog.seeds.verified ?? '待核对'}/${backlog.seeds.target}。` : '';
    const dailyWarning = requirement && requirement.active
      && Number.isInteger(requirement.actual_treatment) && requirement.actual_treatment >= 0
      ? ` 今日实验稿 ${requirement.actual_treatment}/2，尚需 ${Math.max(0, 2 - requirement.actual_treatment)} 条；${requirement.stable_7_complete_days ? '最近七个完整日均达到两条回执，公开状态仍以创作中心核验为准。' : '尚未连续七个完整日达到每天两条。'}` : '';
    const experimentWarning = (experiment && experiment.active && experiment.status === 'needs_attention'
      ? ` 实验尚未达标：累计实际实验投稿 ${experiment.actual_treatment_published} 条，有效对比 ${experiment.valid_comparison_days} 天，已连续 ${experiment.consecutive_fallbacks} 个实验档位由常规片补位。已验收实验库存：横屏 ${Number((experiment.verified_treatment || {}).landscape) || 0} 条、竖屏 ${Number((experiment.verified_treatment || {}).portrait) || 0} 条，分别需至少 2 条储备。`
      : experiment && experiment.active && experiment.status !== 'ready'
        ? ' 实验状态尚未确认，不能用普通库存保证每天两条实验稿。' : '') + dailyWarning + backlogWarning;
    const dailyRisk = !!dailyWarning && (requirement.stable_7_complete_days !== true
      || (Number.isInteger(requirement.gap_by_now) ? requirement.gap_by_now > 0 : requirement.actual_treatment < 2));
    // Daily progress remains visible even when healthy. Informational text
    // must not turn a genuinely ready, stable snapshot into a permanent alarm.
    const experimentRisk = experiment && experiment.active && experiment.status !== 'ready';
    const warning = experimentRisk || dailyRisk;
    const plan = data.plan;
    if (plan?.version === 2) {
      const counts = plan.verified_by_layout, needs = plan.daily_by_layout, reserves = plan.reserve_targets_by_layout;
      const layouts = ['portrait', 'landscape'];
      if (![counts, needs, reserves].every(row => row && layouts.every(k => Number.isInteger(row[k]) && row[k] >= 0))
        || layouts.reduce((n, k) => n + counts[k], 0) !== stock
        || layouts.reduce((n, k) => n + needs[k], 0) !== target) {
        return {status: 'unknown', message: '每日供应缺少有效的横竖屏库存核对，不能按总数保证更新频率。'};
      }
      const days = Math.min(...layouts.filter(k => needs[k]).map(k => Math.floor(counts[k] / needs[k])));
      const short = layouts.map(k => Math.max(0, 7 * needs[k] - counts[k]));
      const reserveShort = layouts.reduce((n, k) => n + Math.max(0, reserves[k] - counts[k]), 0);
      return {status: warning || days < 1 || reserveShort ? 'at_risk' : 'covered',
        message: `日常合格库存 ${stock} 条（竖屏 ${counts.portrait}、横屏 ${counts.landscape}）。按每日竖屏 ${needs.portrait}、横屏 ${needs.landscape} 折算 ${days} 天；未来七天还缺竖屏 ${short[0]}、横屏 ${short[1]} 条。${reserveShort ? `当前储备目标还缺 ${reserveShort} 条。` : ''}发布前仍需复验，不代表已经发布。${experimentWarning}`};
    }
    if (stock < target) return {status: 'at_risk',
      message: `日常合格成片仅 ${stock} 条，低于每日 ${target} 条目标，需要补库。`};
    return {status: warning ? 'at_risk' : 'covered', message: `日常合格库存 ${stock} 条，可覆盖至少一天的 ${target} 条目标；不代表已经发布。${experimentWarning}`};
  }
  const api = {latestDispatches, remaining, reconcile, continuity};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ProductionStatus = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
