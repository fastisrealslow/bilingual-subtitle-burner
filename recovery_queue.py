import json,os,subprocess,time,sys
sys.path.insert(0,"linyuan")
end=time.monotonic()+19800
def api(path):
    return json.loads(subprocess.check_output(['gh','api',path]))
def capacity(slug):
    while time.monotonic()<end:
        try:
            quota=api("rate_limit")["resources"]["core"]
            if quota["remaining"]<120:
                delay=max(90,min(3700,quota["reset"]-time.time()+20))
                print("Reserve quota for producers",quota["remaining"],delay,flush=True)
                time.sleep(delay)
                continue
            base='repos/'+os.environ['GITHUB_REPOSITORY']+'/actions/workflows/linyuan-produce-cn.yml/runs?per_page=30&status='
            busy=api(base+'in_progress')['workflow_runs']
            if len(busy)<6:
                busy+=api(base+'queued')['workflow_runs']
                if len(busy)<6:return busy
            print('Busy',len(busy),slug,flush=True)
            time.sleep(150)
        except subprocess.CalledProcessError:
            time.sleep(300)
    raise SystemExit("capacity deadline")
branch,expected='codex/linyuan-recall-998-1213','360255f78d5383be009dace8fc7de4574ff0c46d'
selected={"ly-1117-2f2659":[44151351319,"https://www.bilibili.com/video/BV1bC4y1r7yV","dee97a94e08e55ed443ef01c2bf46bedbda6ab7ea5cb0a21573e57489f0497a3"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published']:continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if entry['source_url']!=url or entry.get('source_check_run_id')!=old_run:continue
    if entry.get('editorial_profile')!='field-story-v1' or entry.get('output_layout')!='portrait':continue
    if entry.get('failure_stage')!='source-fetch' or report or '所有 CDN 镜像下载失败' not in entry.get('last_error',''):continue
    restore=''
    source = entry['source_url']
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import live_bilibili_restriction,check
    seeds=json.load(open('linyuan/bilibili_seeds.json'))['seeds']
    if check(source,slug,seeds,state):
        print(slug,'known restriction',flush=True);continue
    import ci_fetch_bilibili as f
    b=source.split('/')[-1]
    try:
        op=f.opener()
        with op.open('https://api.bilibili.com/x/web-interface/view?bvid='+b,timeout=15) as response:
            data=json.load(response)
        d=data.get('data') or {}
        if data.get('code')!=0 or d.get('bvid')!=b or (d.get('rights') or {}).get('no_reprint')!=0 or d.get('is_upower_exclusive'):
            print(slug,'source unavailable or restricted',flush=True);continue
        meta=f.page_metadata(d['pages'],f.requested_page(source))
        if meta.get('cid')!=1412826251 or meta.get('expected_duration')!=1342:continue
    except Exception as err:
        print(slug,'no current metadata',type(err).__name__,flush=True);continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion='原片标注2024年1月19日，林园访谈', auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id=restore)
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-first-account-1213','817fd6e9e73b9d8abd3a2c97cee3bb8e16b0edb9'
selected={"ly-1123-d4e5e1":[45191643904,"https://www.bilibili.com/video/BV13w411J7mB","5e7eb39ab2a7cf82d3ae30a464134ba074856a6f10e52b4d842357c615cb816f"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published']:continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if entry['source_url']!=url or entry.get('source_check_run_id')!=old_run:continue
    if entry.get('editorial_profile')!='field-story-v1' or entry.get('output_layout')!='portrait':continue
    if entry.get('failure_stage')!='source-fetch' or report or '所有 CDN 镜像下载失败' not in entry.get('last_error',''):continue
    restore=''
    source = entry['source_url']
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import live_bilibili_restriction,check
    seeds=json.load(open('linyuan/bilibili_seeds.json'))['seeds']
    if check(source,slug,seeds,state):
        print(slug,'known restriction',flush=True);continue
    import ci_fetch_bilibili as f
    b=source.split('/')[-1]
    try:
        op=f.opener()
        with op.open('https://api.bilibili.com/x/web-interface/view?bvid='+b,timeout=15) as response:
            data=json.load(response)
        d=data.get('data') or {}
        if data.get('code')!=0 or d.get('bvid')!=b or (d.get('rights') or {}).get('no_reprint')!=0 or d.get('is_upower_exclusive'):
            print(slug,'source unavailable or restricted',flush=True);continue
        meta=f.page_metadata(d['pages'],f.requested_page(source))
        if meta.get('cid')!=1404675513 or meta.get('expected_duration')!=1642:continue
    except Exception as err:
        print(slug,'no current metadata',type(err).__name__,flush=True);continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion='原帖标注2024年1月12日，封面对话林园', auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id=restore)
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-rebuild-short-1213','c6cf8ec5ddc83db65131608d11a2fbc2f1e3f10c'
selected={"ly-1113-8821c1":[43386180142,"https://www.bilibili.com/video/BV1mmAfzKE38","89f15ce677e3fbc21c1dcda31a29a6b6973cca02c437e0ddc0294256a8eadf23"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published'] or entry.get('processed_part_indices') or entry.get('published_parts'):
        print(slug,'not eligible');continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if entry['source_url']!=url:continue
    if ((entry.get('editorial_profile') or 'baseline')!='baseline' or entry.get('output_layout')!='portrait' or
        entry.get('failure_stage')!='editorial-or-render' or report.get('run_id')!=old_run or
        report.get('accepted')!=0 or ctx.get('passed')!=True or ctx.get('source_url')!=url or
        ctx.get('source_sha256')!=digest or not entry.get('last_error','').startswith('原文中未找到满足20秒且起止边界明确')):continue
    if any(row.get('slug')==slug and row.get('parts') for row in json.load(open('linyuan/.automation/source_inventory.json'))['artifacts']):
        print(slug,'delivery already listed');continue
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import check
    source=entry['source_url']
    if check(source,slug,json.load(open('linyuan/bilibili_seeds.json'))['seeds'],state):
        print(slug,'known restriction');continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    if platform=='bilibili':
        proof=json.loads(subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/actions/runs/49011163918']))
        if proof['conclusion']!='success' or proof['head_sha']!='2374f40ed018e9ba30e7a4f488073c59576e0565':continue
        import ci_fetch_bilibili as f
        b=source.split('/')[-1]
        try:
            with f.opener().open('https://api.bilibili.com/x/web-interface/view?bvid='+b,timeout=15) as res:info=json.load(res)
            v=info.get('data') or {}
            if info.get('code')!=0 or v.get('bvid')!=b or v['rights'].get('no_reprint')!=0 or v.get('is_upower_exclusive'):continue
        except Exception:continue
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion='原帖标注2020红周刊投资峰会' if slug=='ly-1103-e5209c' else '林园投资观点分享', auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id='')
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-health-context-1213','421b6301e669126cf12f9fc434848a78e8c0af2b'
selected={"ly-1031-13b1da":[41198902265,"https://m.weibo.cn/detail/4579605820740458","006a2a80d9166d6ebc054ae638752f2d17d03a8d4b78fe145f8c60464739d036"],"ly-1101-52b2ba":[41269225707,"https://m.weibo.cn/detail/4815455854006910","d6772e1224ef53450edd07b0dd2029322bcef020241001b3af1b9f6973b658b5"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published'] or entry.get('processed_part_indices') or entry.get('published_parts'):
        print(slug,'not eligible');continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if ((entry.get('editorial_profile') or 'baseline')!='baseline' or entry.get('output_layout')!='portrait' or entry['source_url']!=url or
        entry.get('failure_stage')!='editorial-or-render' or report.get('run_id')!=old_run or
        report.get('accepted')!=0 or ctx.get('passed')!=True or ctx.get('source_url')!=url or
        ctx.get('source_sha256')!=digest or not entry.get('last_error','').startswith(('原文中未找到满足20秒且起止边界明确','来源角标无法避开且保留完整人脸','原始ASR存在影响理解的疑点'))):
        print(slug,'source state changed');continue
    if any(row.get('slug')==slug and row.get('parts') for row in json.load(open('linyuan/.automation/source_inventory.json'))['artifacts']):
        print(slug,'delivery already listed');continue
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import check
    source=entry['source_url']
    if check(source,slug,json.load(open('linyuan/bilibili_seeds.json'))['seeds'],state):
        print(slug,'known restriction');continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion=('2020雪球嘉年华现场，原帖标注' if slug=='ly-1031-13b1da' else '2022年9月19日第七届中国酒业资本论坛，历史发言'), auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id={'ly-1101-52b2ba':'49013120813'}.get(slug,''))
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-end-jingle-1213','156054f3eabe0245237ac93315f85cff4e412862'
selected={"ly-1101-97d659":[41311740439,"https://m.weibo.cn/detail/4548963794944308","01fe80c667ced163ccd636334609bfe50d0626eb46bec561f783f2a036d433d8"],"ly-1104-866e7a":[41755938931,"https://m.weibo.cn/detail/4623717076305351","6ea69c6b6b2a0f867728c917528bc4e833bb3b950de22d9404c32288ed14e2ea"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published'] or entry.get('processed_part_indices') or entry.get('published_parts'):
        print(slug,'not eligible');continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if ((entry.get('editorial_profile') or 'baseline')!='baseline' or entry.get('output_layout')!='portrait' or entry['source_url']!=url or
        entry.get('failure_stage')!='editorial-or-render' or report.get('run_id')!=old_run or
        report.get('accepted')!=0 or ctx.get('passed')!=True or ctx.get('source_url')!=url or
        ctx.get('source_sha256')!=digest or not entry.get('last_error','').startswith(('原文中未找到满足20秒且起止边界明确','来源角标无法避开且保留完整人脸','原话存在影响观点的识别歧义'))):
        print(slug,'source state changed');continue
    if any(row.get('slug')==slug and row.get('parts') for row in json.load(open('linyuan/.automation/source_inventory.json'))['artifacts']):
        print(slug,'delivery already listed');continue
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import check
    source=entry['source_url']
    if check(source,slug,json.load(open('linyuan/bilibili_seeds.json'))['seeds'],state):
        print(slug,'known restriction');continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion=('原帖标注2017年底雪球嘉年华' if slug=='ly-1101-97d659' else '原帖标注2021年4月6日中国酒业资本论坛'), auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id='')
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-june-source-1213','9c0160d81b71e9ee164916af1a67f5d29a81034e'
selected={"ly-1101-5d5790":[41270518889,"https://m.weibo.cn/detail/4912204984357741","abaeef62f7a1ab7433f4dabc3b7ff337261deef93bb6573570acd13f49ed749c"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published'] or entry.get('processed_part_indices') or entry.get('published_parts'):
        print(slug,'not eligible');continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if ((entry.get('editorial_profile') or 'baseline')!='baseline' or entry.get('output_layout')!='portrait' or entry['source_url']!=url or
        entry.get('failure_stage')!='editorial-or-render' or report.get('run_id')!=old_run or
        report.get('accepted')!=0 or ctx.get('passed')!=True or ctx.get('source_url')!=url or
        ctx.get('source_sha256')!=digest or not entry.get('last_error','').startswith(('原文中未找到满足20秒且起止边界明确','来源角标无法避开且保留完整人脸','原话存在影响观点的识别歧义'))):
        print(slug,'source state changed');continue
    if any(row.get('slug')==slug and row.get('parts') for row in json.load(open('linyuan/.automation/source_inventory.json'))['artifacts']):
        print(slug,'delivery already listed');continue
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import check
    source=entry['source_url']
    if check(source,slug,json.load(open('linyuan/bilibili_seeds.json'))['seeds'],state):
        print(slug,'known restriction');continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion='新浪财经对话林园，原帖发布于2023年6月13日，非当前判断', auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id='')
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-repair-turns-1213','e6a49633d9be371b11f788f948da319aab5c1ce1'
selected={"ly-1011-ad0558":[38166088687,"https://www.bilibili.com/video/BV1S9pE6tEuv","6c8f7fbcebd167fc440096eafd08e7d3705e45b5927ee1c73107d0a89f05e2cf"],"ly-1129-eb4f64":[46264500670,"https://www.bilibili.com/video/BV17w411b7nM","4ba52d05c2f5aaa7aca084d3e0ea111dd3a55748972dbe8193a0f59f0282fd67"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published']:continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if entry['source_url']!=url or entry.get('source_check_run_id')!=old_run:continue
    if slug=='ly-1011-ad0558':
        if entry.get('failure_stage')!='source-fetch' or 'SourceMediaMismatch' not in entry.get('last_error','') or entry.get('output_layout')!='portrait':continue
        restore='49002978771'
    else:
        if entry.get('editorial_profile')!='field-story-v1' or entry.get('output_layout')!='landscape':continue
        if entry.get('failure_stage')!='quality-service' or report.get('run_id')!=old_run or report.get('accepted')!=0:continue
        restore='48995575399'
    source = entry['source_url']
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import live_bilibili_restriction,check
    seeds=json.load(open('linyuan/bilibili_seeds.json'))['seeds']
    if check(source,slug,seeds,state):
        print(slug,'known restriction',flush=True);continue
    import ci_fetch_bilibili as f
    b=source.split('/')[-1]
    try:
        op=f.opener()
        with op.open('https://api.bilibili.com/x/web-interface/view?bvid='+b,timeout=15) as response:
            data=json.load(response)
        d=data.get('data') or {}
        if data.get('code')!=0 or d.get('bvid')!=b or (d.get('rights') or {}).get('no_reprint')!=0 or d.get('is_upower_exclusive'):
            print(slug,'source unavailable or restricted',flush=True);continue
    except Exception as err:
        print(slug,'no current metadata',type(err).__name__,flush=True);continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion=('原帖标注2025年3月12日，私募排排网林园访谈' if slug=='ly-1011-ad0558' else '原帖标注2024年12月6日林园演讲'), auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id=restore)
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-qa-scope-1213','e46ca7d8aab8e6a46ad11189f71b537145e56698'
selected={"ly-1101-2f5d75":[41288915561,"https://m.weibo.cn/detail/5209315329967960","1ac91815217231367391258d787fb949968bfd120b138930e6b2b0d19931a350"],"ly-1103-ea2f72":[41595470330,"https://m.weibo.cn/detail/4534963887935791","ea2e95280b4af052f7472d507bdd29bf8c2fa6375a7633aa6ad313f94f846fb3"],"ly-1103-06fc0b":[41636740651,"https://m.weibo.cn/detail/4466908345120974","4496aa1a2d71f6da9e82358d9e6af923bf69c9c292e26767e090c8e53d55186d"],"ly-1103-2f5ed4":[41595483449,"https://m.weibo.cn/detail/4466184130778229","9e3a331e2d4daff5e9c5ededdc94dda2a57d563ae3b747c5e378be9acdf0b22f"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published'] or entry.get('processed_part_indices') or entry.get('published_parts'):
        print(slug,'not eligible');continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if ((entry.get('editorial_profile') or 'baseline')!='baseline' or entry.get('output_layout')!='portrait' or entry['source_url']!=url or
        entry.get('failure_stage')!='editorial-or-render' or report.get('run_id')!=old_run or
        report.get('accepted')!=0 or ctx.get('passed')!=True or ctx.get('source_url')!=url or
        ctx.get('source_sha256')!=digest or not entry.get('last_error','').startswith(('原文中未找到满足20秒且起止边界明确','来源角标无法避开且保留完整人脸','原始ASR存在影响理解的疑点'))):
        print(slug,'source state changed');continue
    if any(row.get('slug')==slug and row.get('parts') for row in json.load(open('linyuan/.automation/source_inventory.json'))['artifacts']):
        print(slug,'delivery already listed');continue
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import check
    source=entry['source_url']
    if check(source,slug,json.load(open('linyuan/bilibili_seeds.json'))['seeds'],state):
        print(slug,'known restriction');continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion='林园投资观点分享', auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id={'ly-1101-2f5d75':'49010914236'}.get(slug,''))
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

branch,expected='codex/linyuan-tail-recover-1213','1e57e697e865a403cb05611dbd3a726f5de2635a'
selected={"ly-1101-cf6196":[41337714147,"https://m.weibo.cn/detail/5091968866584227","03a8211b3ea3bf3436a67e616463a63573c480244e4d0d02af6c1636e8d418c4"],"ly-1122-526004":[45019550082,"https://m.weibo.cn/detail/5216165372627243","70e7f2948a657d33e6e391610f0be02ae2fd33b5c92332ecfbd011c67f18a200"],"ly-1030-f1cbd2":[41035930931,"https://m.weibo.cn/detail/5251077587868138","62dcb7093cc5013dc5d8a43cf52e1990db01cc455939fee789114b6700d08429"]}
for slug,(old_run,url,digest) in selected.items():
    busy=capacity(slug)
    if any(row["display_title"].endswith(slug) for row in busy):continue
    ref=subprocess.check_output(['gh','api',f'repos/{os.environ["GITHUB_REPOSITORY"]}/git/ref/heads/{branch}','--jq','.object.sha'],text=True).strip()
    if ref!=expected:raise SystemExit('branch changed')
    subprocess.run(['python','linyuan/publication_history.py','--out','/tmp/history.json'],check=True)
    state=json.load(open('/tmp/history.json'))
    entry=next(e for e in reversed(state['dispatched']) if e['slug']==slug)
    if entry.get('processed_part_indices') or entry.get('published_parts'):continue
    if not entry.get('failed') or slug in state['published'] or entry.get('processed_part_indices') or entry.get('published_parts'):
        print(slug,'not eligible');continue
    report=entry.get("production_failure_summary") or {}
    ctx=report.get("source_context") or {}
    if entry.get('source_check_retry_after') or entry.get('repair_bvid') or entry.get('uploading') or entry.get('publication_quarantined'):continue
    if ((entry.get('editorial_profile') or 'baseline')!='baseline' or entry.get('output_layout')!={"ly-1101-cf6196":"portrait","ly-1030-f1cbd2":"portrait","ly-1122-526004":"auto"}[slug] or entry['source_url']!=url or
        entry.get('failure_stage')!=('quality-service' if slug=='ly-1030-f1cbd2' else 'editorial-or-render') or report.get('run_id')!=old_run or
        report.get('accepted')!=0 or ctx.get('passed')!=True or ctx.get('source_url')!=url or
        ctx.get('source_sha256')!=digest or not entry.get('last_error','').startswith(('源视频比选段短','字幕分屏未完成','封面生成/人物/角标复检失败：持续黑区'))):
        print(slug,'source state changed');continue
    if any(row.get('slug')==slug and row.get('parts') for row in json.load(open('linyuan/.automation/source_inventory.json'))['artifacts']):
        print(slug,'delivery already listed');continue
    import sys
    sys.path.insert(0,'linyuan')
    from source_admission_guard import check
    source=entry['source_url']
    if check(source,slug,json.load(open('linyuan/bilibili_seeds.json'))['seeds'],state):
        print(slug,'known restriction');continue
    platform = 'weibo' if 'weibo.cn/' in source else 'bilibili'
    params = dict(slug=slug, source=source, source_platform=platform,
                  occasion={'ly-1030-f1cbd2':'原帖标注251231第一财经直播','ly-1122-526004':'原帖标注2020年9月10日林园分享'}.get(slug,'林园历史访谈，具体录制日期未核实'), auto_publish='false',
                  editorial_profile=entry.get('editorial_profile') or 'baseline',output_layout=entry['output_layout'],recovery_run_id='')
    args = ['gh', 'workflow', 'run', 'linyuan-produce-cn.yml', '--ref', branch]
    for key, value in params.items():
        args.extend(['-f', f'{key}={value}'])
    print(slug, flush=True)
    assert params['auto_publish']=='false'
    if not params['source']==url or '--ref' not in args or branch not in args:raise RuntimeError('unexpected inputs')
    subprocess.run(args, check=True)
    time.sleep(45)

