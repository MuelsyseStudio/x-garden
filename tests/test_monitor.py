"""Completely local performance monitoring. All handles and counts are fictional."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import monitor
from curate import GardenError


class Monitoring(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        for name in ('monitor-content.csv','monitor-overview.csv','monitor.json'):
            shutil.copyfile(ROOT/'examples'/name,self.root/name)
        self.input=self.root/'monitor.json'
        self.doc=json.loads(self.input.read_text(encoding='utf8'))
        self.csv=self.root/self.doc['content_csv']
        self.overview=self.root/self.doc['overview_csv']
        self.last=self.doc['receipts'][-1]['id']

    def write(self):
        self.input.write_text(json.dumps(self.doc,ensure_ascii=False),encoding='utf8')

    def run_report(self,*past,home=None):
        self.write()
        return monitor.analyze(self.input,home,previous=past)

    def point(self,point,name='prev.json'):
        p=self.root/name
        p.write_text(json.dumps(point),encoding='utf8')
        return p

    def replace(self,old,new,path=None):
        path=path or self.csv
        text=path.read_text(encoding='utf8')
        self.assertIn(old,text)
        path.write_text(text.replace(old,new),encoding='utf8')

    def test_demo(self):
        report,_=self.run_report()
        self.assertEqual(report['coverage']['matched'],3)
        self.assertEqual(report['focus']['impressions'],457)
        self.assertEqual(report['focus']['public_n'],1)
        self.assertEqual(report['focus']['author_returns'],1)
        self.assertEqual(report['visits'][0]['median'],46.5)
        self.assertEqual(report['visits'][0]['profile_visits'],4)
        self.assertEqual(report['visits'][0]['per_1k'],round(1000/93,4))
        self.assertEqual(report['daily'][1]['follows_per_visit_pct'],25)
        self.assertIsNone(report['daily'][-1]['follows_per_visit_pct'])
        self.assertEqual(report['daily'][-1]['net_follows'],9)
        self.assertTrue(report['daily'][-1]['partial'])
        self.assertEqual([r['daily_change'] for r in report['peers'][:2]],[51,-11])
        self.assertEqual([r['hourly'] for r in report['watch']],[1400,80])
        self.assertEqual([r['status'] for r in report['watch']],['alert','below'])
        self.assertEqual([r['state'] for r in report['relationships']],['regular','both'])
        self.assertTrue(all(r['observed']==1 for r in report['window_counts'].values()))

    def test_mixed_export_no_assumption(self):
        self.doc.pop('original_ids')
        del self.doc['receipts'][1]
        self.doc.pop('public')
        r,_=self.run_report()
        self.assertEqual(r['coverage']['unclassified'],2)
        self.assertEqual(r['coverage']['matched'],2)
        self.assertEqual(r['visits'][0]['n'],1)
        self.assertEqual(r['focus']['public_n'],0)
        self.assertIsNone(r['focus']['public_views'])

    def test_zero_and_absent(self):
        self.replace(',55,1,4,1,0,2,0',',0,1,4,1,0,2,0')
        self.replace(',38,0,3,1,0,2,1',',,0,3,1,0,2,')
        r,_=self.run_report()
        self.assertEqual(r['coverage']['zero_with_public'],1)
        self.assertEqual(r['visits'][0]['observed']['impressions'],1)
        self.assertIsNone(r['visits'][0]['per_1k'])
        self.assertEqual(r['window_counts']['1']['due'],1)
        self.assertEqual(r['receipts'][1]['public']['views'],61)
        self.assertEqual(r['receipts'][1]['impressions'],0)

    def test_missing_ledger_links(self):
        self.doc['receipts'].append(dict(id='2054115000000000000',author='fern',mode='visits',session='extra'))
        r,_=self.run_report()
        self.assertEqual(r['coverage']['unmatched_receipts'],1)
        self.assertEqual(len(r['visits']),1)
        self.assertEqual(r['relationships'][-1]['state'],'out')

    def test_no_synthetic_history(self):
        self.doc['as_of']='2026-05-13T10:00:00Z'
        self.doc['observed_at']='2026-05-12T10:05:01Z'
        r,_=self.run_report()
        windows=r['receipts'][-1]['windows']
        self.assertEqual(windows['1']['status'],'missed')
        self.assertEqual(windows['24']['status'],'missed')
        self.assertEqual(windows['72']['status'],'upcoming')
        self.assertEqual(r['watch'][0]['status'],'stale')

    def test_three_snapshots_use_latest_alone(self):
        _,p1=self.run_report()
        s1=self.point(p1)
        for field in ['receipts','watch','public','incoming','peers','visit_attribution']:
            self.doc.pop(field)
        self.doc['observed_at']=self.doc['overview_at']=self.doc['as_of']='2026-05-13T09:00:00Z'
        self.replace(',38,0,3,',',98,0,3,')
        _,p2=self.run_report(s1)
        s2=self.point(p2,'s2.json')
        self.doc['observed_at']=self.doc['overview_at']=self.doc['as_of']='2026-05-15T09:00:00Z'
        self.replace(',98,0,3,',',188,0,3,')
        r,p3=self.run_report(s2)
        self.assertEqual(r,self.run_report(s1,s2,s1)[0])
        self.assertEqual(r,self.run_report(s2,s1)[0])
        self.assertEqual(len(p3['content']),12)
        self.assertEqual([v['sample']['impressions'] for v in r['receipts'][-1]['windows'].values()],[38,98,188])
        self.assertEqual(r['relationships'][0]['state'],'regular')
        self.assertEqual(r['daily'][1]['follows_per_visit_pct'],25)
        self.assertEqual(len(r['peers']),4)
        self.assertEqual(r['watch'][0]['status'],'stale')

    def test_same_file_never_aged_by_report(self):
        _,pt=self.run_report()
        prev=self.point(pt)
        self.doc['as_of']='2026-05-13T09:00:00Z'
        r,p=self.run_report(prev)
        self.assertEqual(len(p['content']),4)
        self.assertEqual(r['receipts'][-1]['windows']['24']['status'],'due')
        self.doc['observed_at']=self.doc['as_of']
        with self.assertRaises(GardenError):
            self.run_report(prev)
        self.doc['reexport_verified']=True
        self.assertEqual(self.run_report(prev)[0]['receipts'][-1]['windows']['24']['status'],'observed')

    def test_overview_revisions(self):
        prev=self.point(self.run_report()[1])
        self.doc.pop('visit_attribution')
        self.assertEqual(self.run_report(prev)[0]['daily'][1]['follows_per_visit_pct'],25)
        self.replace(',38,16,7,',',39,17,7,',self.overview)
        self.doc['overview_at']=self.doc['as_of']='2026-05-12T11:00:00Z'
        self.assertIsNone(self.run_report(prev)[0]['daily'][1]['follows_per_visit_pct'])
        self.doc['visit_attribution']={'2026-05-11':8}
        with self.assertRaises(GardenError):
            self.run_report(prev)

    def test_foreign_account_and_demo(self):
        _,pt=self.run_report()
        for change in ({'account':'foreign'},{'demo':False},{'schema':8}):
            with self.assertRaises(GardenError):
                self.run_report(self.point({**pt,**change}))
        self.replace('/garden_demo/','/another/')
        with self.assertRaises(GardenError):
            self.run_report()

    def test_duplicate_content(self):
        data=self.csv.read_text(encoding='utf8')
        self.csv.write_text(data+data.splitlines()[1]+'\n',encoding='utf8')
        with self.assertRaises(GardenError):
            self.run_report()

    def test_bad_evidence(self):
        original=copy.deepcopy(self.doc)
        for field,val in [('observed_at',None),('settings',{'min_minutes':0}),
                          ('reply_ids',self.doc['original_ids']),('public',[False]),
                          ('as_of','2026-05-01T00:00:00Z'),('observed_at','2026-05-12T10:00:00'),
                          ('watch',[{**self.doc['watch'][0],'following':1}]),
                          ('public',[{**self.doc['public'][0],'response':'7'}])]:
            self.doc={**original,field:val}
            with self.assertRaises((ValueError,GardenError),msg=field):
                self.run_report()

    def test_alert_controls(self):
        self.doc['settings']={'views_per_hour':1400,'min_minutes':60,'quiet_days':2}
        self.assertEqual(self.run_report()[0]['watch'][0]['status'],'alert')
        self.assertTrue(self.run_report()[0]['relationships'][-1]['quiet'])
        self.doc['watch']=self.doc['watch'][:2]
        self.doc['watch'][1]['following']=False
        self.assertEqual(self.run_report()[0]['watch'][0]['status'],'peer')
        self.doc['watch'][1].update(following=True,views=100)
        self.assertEqual(self.run_report()[0]['watch'][0]['status'],'revised')
        self.doc['watch'].pop()
        self.assertEqual(self.run_report()[0]['watch'][0]['status'],'baseline')

    def test_incoming_dedup_and_no_fake_daily_delta(self):
        self.doc['peers'][0]['at']='2026-05-09T09:00:00Z'
        self.doc['incoming'].append(self.doc['incoming'][0])
        r,_=self.run_report()
        self.assertIsNone(r['peers'][0]['daily_change'])
        self.assertEqual(r['peers'][0]['change'],51)
        self.assertEqual(r['relationships'][0]['received'],2)

    def test_public_repeat_and_audience(self):
        self.doc['audience']=[dict(at=self.doc['as_of'],followers=30,verified=9)]
        self.doc['public'].append(dict(id=self.doc['public'][0]['id'],at='2026-05-11T10:03:00Z',views=12))
        r,_=self.run_report()
        self.assertEqual(r['audience'][0]['verified_pct'],30)
        self.assertEqual((r['focus']['early_views'],r['focus']['later_views']),(12,61))
        self.assertEqual(r['focus']['author_returns'],1)
        self.doc['audience'][0]['verified']=31
        with self.assertRaises(GardenError):
            self.run_report()

    def test_ledger_read_only(self):
        p=self.root/'garden.sqlite3'
        a=self.doc['receipts'].pop()
        self.doc['match_dates']=['2026-05-09','2026-05-12']
        db=sqlite3.connect(p)
        db.executescript('CREATE TABLE actions(owner,kind,target,sid,state,receipt,ts);'
                         'CREATE TABLE episodes(owner,kind,target,author,mode);')
        for owner,state in [('demo/garden_demo','done'),('live/garden_demo','done'),('demo/garden_demo','held')]:
            db.execute('INSERT INTO actions VALUES (?,?,?,?,?,?,?)',(owner,'comment',a['target'],'auto',state,
                       'https://x.com/garden_demo/status/'+a['id'],'2026-05-12T09:01:00Z'))
        db.execute('INSERT INTO episodes VALUES (?,?,?,?,?)',('demo/garden_demo','comment',a['target'],a['author'],a['mode']))
        db.commit()
        db.close()
        initial=hashlib.sha256(p.read_bytes()).digest()
        r,_=self.run_report(home=self.root)
        self.assertEqual(r['coverage']['matched'],3)
        self.assertEqual(initial,hashlib.sha256(p.read_bytes()).digest())
        self.doc['receipts'].append(a)
        prev=self.point(self.run_report(home=self.root)[1])
        self.doc['receipts'].pop()
        check,_=self.run_report(prev,home=self.root)
        self.assertEqual(check['coverage']['focus_n'],3)
        self.doc['receipts'].append({**a,'author':'wrong'})
        with self.assertRaises(GardenError):
            self.run_report(home=self.root)

    def test_cli_offline_escaping_nonoverwrite(self):
        self.doc['receipts'][0]['session']='</script><script>test()</script>'
        self.doc.pop('focus')
        self.write()
        cmd=[sys.executable,'-B',str(ROOT/'scripts/garden.py'),'--home','absent','monitor','monitor.json',
             '--page','report.html','--json','out.json','--snapshot','point.json']
        subprocess.run(cmd,cwd=self.root,capture_output=True,check=True)
        self.assertFalse((self.root/'absent').exists())
        text=(self.root/'report.html').read_text(encoding='utf8')
        self.assertNotIn('<script>test()',text)
        self.assertNotIn('/*DATA*/',text)
        self.assertNotEqual(subprocess.run(cmd,cwd=self.root,capture_output=True).returncode,0)
        self.assertEqual((self.root/'report.html').read_text(encoding='utf8'),text)


if __name__=='__main__':
    unittest.main()
