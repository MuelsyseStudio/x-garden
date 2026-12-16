"""Aggregate only observations with a common denominator and retain their time basis."""
from __future__ import annotations

from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone
from statistics import median

from curate import handle, instant, number, require
from metrics import _counts

COUNTS = ('impressions','engagements','likes','replies','reposts','profile_visits','attributed_follows')
WINDOWS = ((1,5),(24,30),(72,60))  # target hour, grace minutes after the target


def time_for(post_id):
    """Use the X Snowflake creation time, never the receipt confirmation time."""
    value = int(number(post_id))
    require(value < 2**64, '帖子 ID 超出 64 位范围')
    return datetime.fromtimestamp(((value >> 22) + 1288834974657) / 1000, timezone.utc)


def count(value):
    require(type(value) is int and 0 <= value < 2**52,'请使用非负整数量，缺数保留 null')
    return value


def ratio(top,base,multiplier=1):
    return round(top*multiplier/base,4) if top is not None and base else None


def summary(rows):
    stats = {'n':len(rows)}
    valid = {}
    for field in COUNTS:
        values = [r[field] for r in rows if r.get(field) is not None]
        valid[field] = len(values)
        stats[field] = sum(values) if values else None
    views = [r['impressions'] for r in rows if r.get('impressions') is not None]
    public = [r['public'] for r in rows if r.get('public')]
    pairs = [r for r in rows if r.get('earlier_public')]
    stats.update(observed=valid, median=median(views) if views else None, zeros=views.count(0),
                 with_replies=sum(bool(r.get('replies')) for r in rows) if valid['replies'] else None,
                 public_n=len(public), public_views=sum(p['views'] for p in public) if public else None,
                 author_returns=sum(bool(r.get('confirmed_response')) for r in rows) if public else None,
                 repeated_public_n=len(pairs),
                 early_views=sum(r['earlier_public']['views'] for r in pairs) if pairs else None,
                 later_views=sum(r['public']['views'] for r in pairs) if pairs else None)
    for key, num, den, scale in (('per_1k','attributed_follows','impressions',1000),
                                 ('engagement_pct','engagements','impressions',100)):
        pairs = [r for r in rows if r.get(den) and r.get(num) is not None]
        stats[key] = ratio(sum(r[num] for r in pairs),sum(r[den] for r in pairs),scale)
        stats[key+'_n'] = len(pairs)
    return stats


def grouped(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return [dict(label=key,**summary(sub)) for key,sub in groups.items()]


def series(snapshots, field, key, end):
    data = defaultdict(dict)
    for snapshot in snapshots:
        for r in snapshot[field]:
            t = instant(r['at'])
            require(t<=end, field+' 数据晚于报告截止')
            k = key(r)
            old = data[k].get(t)
            if field=='daily' and old and old!=r:
                # Optional attribution may be supplied separately for the exact same overview.
                def core(x):
                    return {a:b for a,b in x.items() if a not in ('from_profile','follows_per_visit_pct')}
                require(core(old)==core(r) and ('from_profile' not in old or 'from_profile' not in r),
                        '同一概览数据冲突')
                r=old if 'from_profile' in old else r
                old=r
            require(old is None or old==r, field+' 同一时刻数据冲突')
            data[k][t] = r
    return {k:[v[t] for t in sorted(v)] for k,v in data.items()}


def tracking(post, seen, now):
    result = {}
    for h,grace in WINDOWS:
        due = post+timedelta(hours=h)
        latest = due+timedelta(minutes=grace)
        chosen = next((v for v in seen if due<=instant(v['at'])<=latest
                       and v['impressions'] is not None),None)
        status = 'observed' if chosen else 'upcoming' if now<due else 'due' if now<=latest else 'missed'
        result[str(h)] = dict(status=status,due=due.isoformat(),until=latest.isoformat(),
                              sample=chosen)
    return result


def peers_and_alerts(history, owner, now, settings):
    peers = series(history, 'peers', lambda r:handle(r['author']), now)
    tweets = series(history, 'watch', lambda r:number(r['id']), now)
    hourly = count(settings.get('views_per_hour',1000))
    minimum = count(settings.get('min_minutes',10))
    fresh = count(settings.get('fresh_minutes',120))
    require(min(hourly,minimum,fresh)>0,'预警阈值与采样间隔须为正整数')
    leaderboard, alerts = [], []
    for author,rows in peers.items():
        require(owner!=author,'同行与本人不能混用')
        for r in rows:
            count(r['followers'])
            _counts(r, ('posts','impressions'))
        days = []
        for row in rows:
            dt = instant(row['at']).date()
            if days and days[-1][0]==dt:
                days.pop()
            days.append((dt,row))
        for j,(dt,row) in enumerate(days):
            prev=days[j-1] if j else None
            span=(dt-prev[0]).days if prev else None
            diff=row['followers']-prev[1]['followers'] if prev else None
            leaderboard.append(dict(author=author,day=str(dt),at=row['at'],followers=row['followers'],
                                    elapsed_days=span,change=diff,daily_change=diff if span==1 else None,
                                    posts=row.get('posts'),impressions=row.get('impressions')))
    for key, rows in tweets.items():
        last=rows[-1]
        author=handle(last['author'])
        require(author!=owner,'热点监测请使用同行帖子')
        created=instant(last['published'])
        for row in rows:
            require(handle(row['author'])==author and instant(row['published'])==created<=instant(row['at'])
                    and type(row.get('following')) is bool,'原帖时间、作者或关注状态无效')
            count(row['views'])
        recent=instant(last['at'])
        age=(recent-created).total_seconds()/3600
        prior=next((p for p in reversed(rows[:-1]) if (recent-instant(p['at'])).total_seconds()>=minimum*60),None)
        speed,delta,minutes=None,None,None
        if prior:
            minutes=(recent-instant(prior['at'])).total_seconds()/60
            delta=last['views']-prior['views']
            if delta>=0:
                speed=delta*60/minutes
        status='below'
        if not last['following']:
            status='peer'
        elif (now-recent).total_seconds()>fresh*60 or (minutes and minutes>fresh):
            status='stale'
        elif not prior:
            status='baseline'
        elif delta<0:
            status='revised'
        elif speed>=hourly:
            status='alert'
        alerts.append(dict(id=key,author=author,at=last['at'],views=last['views'],delta=delta,
                           minutes=round(minutes,2) if minutes else None,
                           hourly=round(speed,2) if speed is not None else None,
                           lifetime_hourly=ratio(last['views'],age),status=status))
    return (sorted(leaderboard,key=lambda r:r['day'],reverse=True),
            sorted(alerts,key=lambda r:(r['status']=='alert',r['hourly'] or 0),reverse=True),
            dict(views_per_hour=hourly,min_minutes=minimum,fresh_minutes=fresh))


def relationships(receipts, history, public, now, quiet_days):
    events, people={},defaultdict(list)
    def append(author,direction,when,key):
        require(when<=now,'互动晚于截止时间')
        require(key not in events or events[key]==(author,direction),'互动证据冲突')
        if key not in events:
            events[key]=(author,direction)
            people[author].append((direction,when))
    for key,row in receipts.items():
        if not row['author']:
            continue
        append(row['author'],'out',time_for(key),key)
        if row['mode']=='replies' and row.get('target'):
            append(row['author'],'in',time_for(row['target']),row['target'])
        for p in public.get(key,[]):
            if p.get('response'):
                ts=time_for(p['response'])
                require(time_for(key)<ts<=instant(p['at']),'作者回复时间和原楼冲突')
                append(row['author'],'in',ts,p['response'])
    for h in history:
        for r in h['incoming']:
            append(handle(r['author']),'in',instant(r['at']),number(r['id']))
    links=[]
    for person,entries in people.items():
        latest=max(t for _,t in entries)
        since=(now-latest).days
        dates=len({t.date() for _,t in entries})
        sent=sum(d=='out' for d,t in entries)
        got=len(entries)-sent
        state=('regular' if dates>=2 else 'both') if sent and got else 'out' if sent else 'in'
        links.append(dict(author=person,sent=sent,received=got,days=dates,last=latest.isoformat(),
                          days_since=since,quiet=since>=quiet_days,state=state))
    return sorted(links,key=lambda r:(r['sent']+r['received'],r['last']),reverse=True)


def latest_day(points):
    last=dict(points[-1])
    fields=('profile_visits','new_follows','partial')
    for item in reversed(points):
        if any(last.get(k)!=item.get(k) for k in fields):
            break
        if 'from_profile' in item:
            last.update(from_profile=item['from_profile'],attribution_at=item['at'],
                        follows_per_visit_pct=ratio(item['from_profile'],last['profile_visits'],100))
            break
    return last


def build(snap,previous,data,merged):
    now=instant(data['as_of'])
    settings=data.get('settings',{})
    require(isinstance(settings,dict) and set(settings)<={'quiet_days','views_per_hour','min_minutes','fresh_minutes'},
            '请检查监测参数')
    quiet=count(settings.get('quiet_days',7))
    require(quiet>0,'回访天数须大于零')
    hist=[*previous,snap]
    audience=[]
    for row in series(hist,'audience',lambda r:'self',now).get('self',[]):
        total=count(row['followers'])
        verified=row.get('verified')
        require(verified is None or count(verified)<=total,'认证粉丝数超出全部粉丝数')
        audience.append(dict(at=row['at'],followers=total,verified=verified,
                             verified_pct=ratio(verified,total,100)))
    tracked=series(hist,'content',lambda r:number(r['id']),now)
    days=series(hist,'daily',lambda r:r['day'],now)
    public=series(hist,'public',lambda r:number(r['id']),now)
    for key,points in public.items():
        require(key in merged, '公开复核项缺少对应回执')
        for p in points:
            require(time_for(key)<=instant(p['at']),'公开观察早于发布')
            count(p['views'])
            _counts(p,('likes','replies'))
            if p.get('since'):
                require(time_for(key)<=instant(p['since'])<=instant(p['at']), '公开观察时间范围错误')
            if p.get('response'):
                number(p['response'])
    focus=data.get('focus',[])
    require(isinstance(focus,list) and set(focus)<={r['session'] for r in merged.values()},
            '选定轮次未找到')
    items,latest,windows=[],[],defaultdict(list)
    pending=[]
    current={r['id']:r['at'] for r in snap['content']}
    for key,observations in tracked.items():
        kinds={p['kind'] for p in observations}-{'unknown'}
        require(len(kinds)<=1 and not (key in merged and 'original' in kinds),'历史内容类型冲突')
        for row in observations:
            _counts(row,COUNTS)
        if key in current:
            item=dict(observations[-1])
            require(item['at']==current[key], '本期数据早于历史快照')
            item['kind']='reply' if key in merged else next(iter(kinds),'unknown')
            latest.append(item)
    for key,row in merged.items():
        stamp=time_for(key)
        require(stamp<=now,'回执晚于报告截止')
        points=tracked.get(key,[])
        last=points[-1] if points else {}
        checks=public.get(key,[])
        site=checks[-1] if checks else None
        slots=tracking(stamp,points,now)
        for h,slot in slots.items():
            if slot['sample']:
                windows[h,row['mode']].append(slot['sample'])
            if slot['status'] in ('due','upcoming'):
                pending.append(dict(id=key,hours=int(h),**slot))
        items.append(dict(**row,matched=key in current,age_h=round((instant(last['at'])-stamp).total_seconds()/3600,3)
                          if last else None,published=stamp.isoformat(),at=last.get('at'),public=site,
                          earlier_public=checks[0] if len(checks)>1 else None,
                          confirmed_response=next((p['response'] for p in reversed(checks) if p.get('response')),None),
                          discrepancy=bool(site and last.get('impressions')==0 and site['views']>0),
                          focus=row['session'] in focus,windows=slots,
                          **{k:last.get(k) for k in COUNTS}))
    matched=[i for i in items if i['matched']]
    chosen=[i for i in matched if i['focus']]
    visits=[i for i in matched if i['mode']=='visits']
    ranking=grouped(visits,'author')
    ranking.sort(key=lambda r:(r['median'] if r['median'] is not None else -1,r['n']),reverse=True)
    peers,watch,limits=peers_and_alerts(hist,snap['account'],now,settings)
    total=Counter(r['kind'] for r in latest)
    coverage=dict(content=len(current),receipts=len(items),matched=len(matched),
                  unmatched_receipts=len(items)-len(matched),reply_unknown=total['reply']-len(matched),
                  unclassified=total['unknown'],focus_n=len(chosen),zero_with_public=sum(r['discrepancy'] for r in matched))
    return dict(account=snap['account'],demo=snap['demo'],as_of=now.isoformat(),coverage=coverage,
                daily=[latest_day(days[d]) for d in sorted(days)],types=grouped(latest,'kind'),
                content=sorted(latest,key=lambda r:r['impressions'] if r['impressions'] is not None else -1,reverse=True),
                focus_labels=focus,audience=audience,
                overview_at=data.get('overview_at'),content_at=data.get('observed_at'),
                modes=grouped(matched,'mode'),rounds=grouped(matched,'session'),
                focus=summary(chosen),focus_modes=grouped(chosen,'mode'),focus_rounds=grouped(chosen,'session'),
                visits=ranking,receipts=items,peers=peers,watch=watch,settings=dict(**limits,quiet_days=quiet),
                relationships=relationships(merged,hist,public,now,quiet),
                pending=sorted(pending,key=lambda r:r['due']),
                window_groups=[dict(hours=int(h),mode=mode,**summary(rows))
                               for (h,mode),rows in sorted(windows.items())],
                window_counts={str(h):dict(Counter(r['windows'][str(h)]['status'] for r in items))
                               for h,_ in WINDOWS})
