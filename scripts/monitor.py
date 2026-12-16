"""Local X Analytics imports. Receipt joins are by the owner's post ID only."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

from curate import handle, instant, number, require, string
import insights
from insights import time_for

MODES = {'replies', 'visits', 'follower_posts', 'discover_posts'}
METRICS = {'Impressions':'impressions', 'Likes':'likes', 'Replies':'replies',
           'Reposts':'reposts', 'Engagements':'engagements', 'Profile visits':'profile_visits',
           'New follows':'attributed_follows', 'Bookmarks':'bookmarks', 'Shares':'shares'}
DAILY = {**METRICS, 'New follows':'new_follows', 'Unfollows':'unfollows', 'Create Post':'created'}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
LIMIT = 16_000_000


def post_id(url, owner):
    match = re.fullmatch(r'https://(?:www\.)?(?:x|twitter)\.com/([a-zA-Z0-9_]{1,15})/status/(\d+)',
                         string(url, 220), re.I | re.ASCII)
    require(match and handle(match[1]) == owner, '导出链接或回执不属于指定账号')
    return number(match[2])


def day(value):
    # Independent of the host's date locale.
    m = re.fullmatch(r'[A-Za-z]{3}, ([A-Za-z]{3}) (\d{1,2}), (\d{4})', value)
    if m:
        return date(int(m[3]), MONTHS.index(m[1])+1, int(m[2])).isoformat()
    return date.fromisoformat(value).isoformat()


def integer(raw):
    if raw in ('', None):
        return None
    require(isinstance(raw, str) and re.fullmatch(r'(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)', raw),
            'CSV 计数必须为完整非负整数，缺数留空')
    return insights.count(int(raw.replace(',', '')))


def csv_rows(path, required):
    require(path.stat().st_size <= LIMIT, 'CSV 超过 16 MB，请缩短日期范围')
    with path.open('r', encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        names = reader.fieldnames or []
        require(len(names) == len(set(names)) and set(required) <= set(names),
                'CSV 表头缺失或重复，请核对 X 英文导出字段')
        try:
            for r in reader:
                require(None not in r and None not in r.values(), 'CSV 行列数不一致')
                yield r
        except csv.Error as e:
            raise ValueError('CSV 格式错误，请检查原始导出') from e


def content(path, owner):
    rows = {}
    for src in csv_rows(path, ('Post id','Date','Post Link','Impressions')):
        key = number(src['Post id'])
        require(key == post_id(src['Post Link'], owner) and key not in rows,
                '帖子 ID 重复或与回执直链不符')
        rows[key] = dict(id=key, day=day(src['Date']),
                         **{field:integer(src.get(col)) for col,field in METRICS.items()})
    return rows


def daily(path, partial):
    days = {}
    for src in csv_rows(path, ('Date','Impressions')):
        key = day(src['Date'])
        require(key not in days, '账号概览日期重复')
        row = {field:integer(src.get(col)) for col,field in DAILY.items()}
        plus, minus = row['new_follows'], row['unfollows']
        row.update(day=key, net_follows=plus-minus if None not in (plus, minus) else None,
                   engagement_pct=insights.ratio(row['engagements'], row['impressions'], 100),
                   per_1k=insights.ratio(plus, row['impressions'], 1000),
                   follows_per_visit_pct=None)
        days[key] = row
    return [dict(days[k], partial=partial and k==max(days)) for k in sorted(days)]


def read_receipts(home, owner, demo, at):
    path = Path(home).expanduser().resolve()/'garden.sqlite3'
    require(path.is_file(), '找不到互动账本，未新建数据库')
    namespace = ('demo/' if demo else 'live/')+owner
    db = sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=5)
    try:
        rows = db.execute("""SELECT a.receipt,a.target,a.sid,e.mode,e.author,a.ts
            FROM actions a LEFT JOIN episodes e USING(owner,kind,target)
            WHERE a.owner=? AND a.state='done' AND a.kind='comment' ORDER BY a.ts""", (namespace,))
        return [dict(id=post_id(url, owner), target=target, session=sid, mode=mode or 'unknown',
                     author=author, source='ledger') for url,target,sid,mode,author,ts in rows
                if instant(ts) <= at]
    finally:
        db.close()


def combine_receipts(manual, recorded):
    table = {}
    for source in (recorded, manual):
        seen = set()
        for r in source:
            key = number(r['id'])
            require(key not in seen, '同一来源出现重复回执')
            seen.add(key)
            mode = r['mode']
            require(mode in MODES or (source is recorded and mode=='unknown'), '无法识别回执模式')
            author = handle(r['author']) if mode!='unknown' else None
            target = number(r['target']) if r.get('target') else None
            session = string(r['session'], 128).strip()
            require(session and key != target, '缺少轮次或父帖与本人回复相同')
            old = table.get(key)
            if old:
                require(old['mode'] in ('unknown',mode) and old['author'] in (None,author)
                        and (not target or not old['target'] or old['target']==target),
                        '手工清单和账本的作者、类型或目标冲突')
                target = target or old['target']
            table[key] = dict(id=key, mode=mode, author=author, session=session, target=target)
    return table


def blank(owner, demo):
    return dict(schema=1, account=owner, demo=demo, content=[], daily=[], peers=[], watch=[], public=[],
                incoming=[], receipts=[], exports=[], audience=[])


def records(path):
    require(path.stat().st_size <= 64_000_000, '监测文件过大，请按账号或时期拆分')
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    require(isinstance(doc, dict), '监测输入须为 JSON 对象')
    return doc


def load_input(path, home=None):
    data = records(path)
    allowed = {'account','demo','as_of','observed_at','overview_at','overview_csv','content_csv',
               'latest_day_partial','match_dates','original_ids','reply_ids','receipts','focus',
               'public','incoming','peers','watch','settings','visit_attribution','reexport_verified','audience'}
    require(data.keys() <= allowed, '监测输入含未知字段')
    owner = handle(data['account'])
    demo, partial = data.get('demo', False), data.get('latest_day_partial', True)
    require(type(demo) is bool and type(partial) is bool,'demo 与 latest_day_partial 必须为布尔值')
    now = instant(data['as_of'])
    require(not data.get('content_csv') or data.get('observed_at'), '请注明内容导出取数时间 observed_at')
    require(not data.get('overview_csv') or data.get('overview_at'), '请注明概览导出取数时间 overview_at')
    require(type(data.get('reexport_verified',False)) is bool,'独立重复导出确认须为布尔值')
    stamp = instant(data.get('observed_at',data['as_of']))
    overview_at = instant(data.get('overview_at',data['as_of']))
    require(max(stamp, overview_at) <= now, '取数时间晚于报告截止')
    snap = blank(owner, demo)
    hashes = {}
    def file(name):
        f = path.parent / string(data[name], 200)
        require(f.parent.resolve() == path.parent.resolve() and f.resolve().parent == path.parent.resolve()
                and f.is_file() and f.suffix.lower()=='.csv' and f.stat().st_size<=LIMIT,
                '请选择输入文件同目录下的官方 CSV')
        hashes[name] = hashlib.sha256(f.read_bytes()).hexdigest()
        return f
    if data.get('overview_csv'):
        snap['daily'] = [dict(row, at=overview_at.isoformat())
                         for row in daily(file('overview_csv'),partial)]
    daily_rows = {r['day']:r for r in snap['daily']}
    require(isinstance(data.get('visit_attribution',{}), dict),'主页关注归属应按日期填写')
    for d,n in data.get('visit_attribution',{}).items():
        require(d in daily_rows, '找不到对应的主页访问日期')
        r=daily_rows[d]
        require(r['profile_visits'] is not None and r['new_follows'] is not None and
                insights.count(n)<=min(r['profile_visits'],r['new_follows']), '主页归属关注数不合理')
        r['from_profile']=n
        r['follows_per_visit_pct']=insights.ratio(n,r['profile_visits'],100)
    rows = content(file('content_csv'),owner) if data.get('content_csv') else {}
    if 'content_csv' in hashes:
        snap['exports'].append(dict(sha256=hashes['content_csv'],at=stamp.isoformat()))
    def keys(name):
        values = data.get(name,[])
        selected = {number(k) for k in values}
        require(isinstance(values,list) and len(selected)==len(values) and selected<=rows.keys(),
                '网页筛选 ID 重复或不在本次 CSV 中')
        return selected
    posts, replies = keys('original_ids'), keys('reply_ids')
    require(not posts & replies, '主帖与回复列表不能重叠')
    dates=data.get('match_dates')
    if dates is not None:
        require(isinstance(dates,list) and len(dates)==2 and day(dates[0])<=day(dates[1]),
                'match_dates 需指定有效起止日期')
        require(all(dates[0]<=r['day']<=dates[1] for r in rows.values()),'CSV 日期超出选定区间')
    if home is not None:
        require(dates, '读取账本须指定 match_dates 以限制复盘区间')
        ledger = read_receipts(home,owner,demo,stamp)
        ledger = [r for r in ledger if r['id'] in rows or
                  dates[0] <= time_for(r['id']).date().isoformat() <= dates[1]]
    else:
        ledger = []
    require(isinstance(data.get('receipts',[]),list) and
            all(isinstance(r,dict) for r in data.get('receipts',[])), '回执请提供对象数组')
    receipt = combine_receipts(data.get('receipts',[]), ledger)
    require(not posts & receipt.keys(), '主帖与回执冲突')
    snap['receipts'] = list(receipt.values())
    for k, row in rows.items():
        published = time_for(k)
        require(published<=stamp, '发布时间晚于快照，检查 ID、时区与取数时间')
        kind = 'original' if k in posts else 'reply' if k in replies or k in receipt else 'unknown'
        snap['content'].append(dict(row, at=stamp.isoformat(), kind=kind,
                                    published=published.isoformat()))
    for field in ('peers','watch','public','incoming','audience'):
        require(isinstance(data.get(field,[]),list) and all(isinstance(r,dict) for r in data.get(field,[])),
                field+' 需要对象数组')
        snap[field]=data.get(field,[])
    require(any(snap[k] for k in ('daily','content','peers','watch','public','incoming','receipts','audience')),
            '没有监测输入')
    return snap, data, hashes


def merge_receipts(history):
    merged = {}
    for snapshot in history:
        for key,item in combine_receipts([],snapshot['receipts']).items():
            old = merged.get(key)
            if old and item['mode']=='unknown':
                continue
            if old and old['mode']!='unknown':
                require((item['author'],item['mode'])==(old['author'],old['mode'])
                        and (not item['target'] or not old['target'] or item['target']==old['target']),
                        '历史回执分类冲突')
                item['target']=item['target'] or old['target']
            merged[key]=item
    return merged


def accumulate(history, merged):
    """A single latest snapshot must suffice to resume. Keep each genuine reading once."""
    last=history[-1]
    point=blank(last['account'],last['demo'])
    point['receipts']=list(merged.values())
    for field in ('content','daily','peers','watch','public','incoming','exports','audience'):
        seen=set()
        for batch in history:
            for row in batch[field]:
                key=json.dumps(row,sort_keys=True,allow_nan=False)
                if key not in seen:
                    point[field].append(row)
                    seen.add(key)
    return point


def analyze(path, home=None, previous=()):
    snap, data, hashes = load_input(path,home)
    history=[]
    for source in previous:
        past=records(source)
        require(past.keys()==snap.keys() and past['schema']==1 and
                past['account']==snap['account'] and past['demo'] is snap['demo'] and
                all(isinstance(past[k],list) and all(isinstance(x,dict) for x in past[k])
                    for k in snap if isinstance(snap[k],list)),
                '历史快照版本、账号或演示标记不匹配')
        history.append(past)
    exported=[row for past in history for row in past['exports']]
    for row in snap['exports']:
        same={instant(item['at']) for item in exported if item['sha256']==row['sha256']}
        require(not same or instant(row['at']) in same or data.get('reexport_verified'),
                '内容 CSV 和历史文件完全相同，勿用旧文件更新取数时间。确实重新导出时核对后标记 reexport_verified')
    if home is not None and history:
        old_labels={r['id']:r['session'] for h in history for r in h['receipts']}
        explicit={r['id'] for r in data.get('receipts',[])}
        for r in snap['receipts']:
            if r['id'] not in explicit and r['id'] in old_labels:
                r['session']=old_labels[r['id']]
    merged=merge_receipts([*history,snap])
    result=insights.build(snap,history,data,merged)
    result['sources']=hashes
    return result,accumulate([*history,snap],merged)


def add_cli(sub):
    p=sub.add_parser('monitor', help='本地导入官方 CSV，按回执复盘和监测动态')
    p.add_argument('input', type=Path)
    p.add_argument('--ledger',action='store_true',help='只读同账号已确认回执')
    p.add_argument('--previous',type=Path,action='append',default=[],help='同账号过往快照，可重复')
    for option in ('json','snapshot','page'):
        p.add_argument('--'+option,type=Path,help='输出到新文件')


def run(args):
    paths=[p for p in (args.json,args.snapshot,args.page) if p]
    require(len({p.resolve() for p in paths})==len(paths) and
            all(p.parent.is_dir() and not p.exists() for p in paths),'输出须为不同的新文件，请保留旧版本')
    result,point=analyze(args.input,args.home if args.ledger else None,args.previous)
    def encode(o):
        return json.dumps(o,ensure_ascii=False,indent=2,allow_nan=False)
    outputs = [(p, encode(obj)) for p,obj in ((args.json,result),(args.snapshot,point)) if p]
    if args.page:
        template=Path(__file__).with_name('monitor.html').read_text(encoding='utf-8')
        outputs.append((args.page,template.replace('/*DATA*/', encode(result).replace('<',r'\u003c'))))
    for p,body in outputs:
        with p.open('x',encoding='utf-8',newline='\n') as out:
            out.write(body+'\n')
    return dict(account=result['account'], coverage=result['coverage'],
                files=[str(f) for f in paths]) if paths else result
