// Keep the monitor usable if a cached Pages mirror lags behind main.
(async () => {
  const root = document.querySelector('#activity-report');
  const add = (parent, tag, value, cls = '') => {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = value;
    parent.append(el);
    return el;
  };
  const stamp = n => new Date(n * 1000).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'
  });
  async function load(url) {
    const res = await fetch(url, {cache: 'no-store', credentials: 'omit', signal: globalThis.AbortSignal?.timeout?.(7500)});
    if (!res.ok) throw Error('missing');
    const data = await res.json();
    if (!Array.isArray(data.topics) || !data.checked_at) throw Error('invalid');
    return data;
  }
  try {
    const live = 'https://raw.githubusercontent.com/fastisrealslow/bilingual-subtitle-burner/main/site/activity_discovery.json';
    const snapshots = await Promise.all([live, './site/activity_discovery.json'].map(
      url => load(url).catch(() => null)));
    const data = snapshots.filter(Boolean).sort((a,b)=>b.checked_at-a.checked_at)[0];
    if (!data) throw Error('no snapshot');
    const now = Date.now()/1000;
    const stale = now-data.checked_at > 12*3600;
    const rows = data.topics.filter(t => t.status === 'active');
    const groups = new Map();
    for (const row of rows) {
      if (!groups.has(row.mission_id)) groups.set(row.mission_id, []);
      groups.get(row.mission_id).push(row);
    }
    root.replaceChildren();
    const issues = Object.keys(data.errors).length;
    const ready = data.inventory_fresh && !stale;
    add(root,'div',stamp(data.checked_at)+' 北京时间 · '+rows.length+' 个有效话题 · '+groups.size+
        ' 个活动 · '+(ready ? '库存 '+data.stock_count+' 条 · 可挂 '+data.eligible_pairs+' 组' : '库存待刷新'));
    if (ready && data.original_count != null) {
      const count = rows.filter(t => t.auto_topic).length;
      add(root,'p','自动匹配 '+count+' 个常规话题 · 有自制凭证的库存 '+data.original_count+' 条','item-meta');
    }
    if (stale || issues) add(root,'p',stale ? '结果已超过 12 小时，请等待刷新。' : issues+' 个查询异常，当前结果可能不全。','item-meta');
    if (ready && data.eligible_pairs) add(root,'p','有符合条件的自制稿，按原排期挂话题。','tag tag-platform-bilibili');
    const recent = t => now-t.first_seen < 86400;
    const score = group => Math.max(...group.map(t => (t.eligible ? 10000 : 0) + (t.post_checks?.length ? 500 : 0) +
      (t.task_matches ? 1000 : 0) + (recent(t) ? 100 : 0) + (t.related || 0)*3 + Object.keys(t.hits).length));
    const details = add(root,'details','');
    details.style.marginTop='12px';
    details.open=location.hash==='#activities' || !!(ready && data.eligible_pairs);
    add(details,'summary','查看活动、官方话题和库存匹配','summary');
    for (const group of [...groups.values()].sort((a,b)=>score(b)-score(a))) {
      const item = add(details,'div','','item');
      const t = group[0];
      add(item,'div',(t.summary || '官方活动')+' · '+t.mission_id, 'item-title');
      for (const r of group) {
        const line = add(item,'div','','item-meta');
        const link=add(line,'a','#'+r.name+'#','src-link');
        link.href='https://www.bilibili.com/v/topic/detail/?topic_id='+Number(r.topic_id);
        if (recent(r)) add(line,'span','新发现','tag tag-platform-bilibili');
        if (r.period_hint) add(line,'span','话题周期至 '+r.period_hint);
        if (r.deadline) add(line,'span','投稿截止 '+stamp(r.deadline));
        if (ready && r.related && !r.auto_topic) add(line,'span','题材相关 '+r.related+' 条');
        if (ready && r.eligible) add(line,'span','可挂 '+r.eligible+' 条','tag tag-platform-bilibili');
        else if (r.auto_topic) add(line,'span',ready && r.content_matches ? '题材匹配 '+r.content_matches+' 条，缺合格自制稿' : '按题材自动匹配');
        else if (!r.rule_verified) add(line,'span','规则待核');
        if (r.task_matches) add(line,'span','已匹配账号任务');
        if (r.post_checks?.length) add(line,'span','奖励未核实');
        for (const p of r.post_checks || []) {
          if (!/^BV[a-zA-Z0-9]{10}$/.test(p.bvid)) continue;
          add(line,'a',p.status==='listed_on_official_topic'?'已收录':'收录待确认','src-link').href='https://www.bilibili.com/video/'+p.bvid;
        }
      }
    }
    for (const entry of data.public_calls || []) {
      if (entry.pc_url.startsWith('https://www.bilibili.com/'))
        add(details,'a','公开征稿 · '+entry.name,'src-link').href=entry.pc_url;
    }
    add(details,'p','话题周期和任务截止时间可能不同。题材相近不代表符合投稿规则，话题收录也不代表已获奖励。','item-meta');
  } catch {
    root.textContent='暂时无法读取活动核验记录。';
  }
})();
