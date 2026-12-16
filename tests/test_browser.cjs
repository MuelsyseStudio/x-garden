const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
const src=fs.readFileSync(path.join(__dirname,"../references/browser-check.md"),"utf8");
const [helpers,action]=src.split("```js").slice(1).map(r=>r.split("```")[0]);
const {readLatest,checkBeforeClick}=new Function(helpers+"\nreturn {readLatest,checkBeforeClick}")();
const clickTest = new (Object.getPrototypeOf(async function(){}).constructor)(
  "checkBeforeClick","gardenTabs","account","session","id","gate","nodeRepl","oneButton",action);
const now=Date.now();
const iso=delay=>new Date(now-delay*1000).toISOString();
const row=(user,id,at,more="",pin=false)=>'<article role="article">'+
  (pin?'<div data-testid="socialContext">Pinned</div>':'')+
  '<div data-testid="User-Name"><a href="/'+user+'">Name</a><a href="/'+user+'/status/'+id+'" role="link"><time datetime="'+at+'">1m</time></a></div>'+more+'</article>';
const owner='garden_demo', profile='Garden_Demo';
const pinned=row(profile,"101",iso(5000),"",true);
const foreign=row("friend","1010",iso(3));
const older=row(owner,"102",iso(400),row(owner,"987",iso(1)));
const recent=row(profile,"103",iso(80),'<div role="link">'+row(owner,"999",iso(2))+'</div>');
const feed=pinned+foreign+recent+older;
const home="https://x.com/"+profile, location=home+"/with_replies";
async function runChecks(browser){
 const realClock=Date.now;
 Date.now=()=>now;
 let calls=0;
 try{
  const replies=await browser.newPage({offline:true}), posts=await browser.newPage({offline:true});
  const blocked=[];
  for(const page of [posts,replies]){
   await page.route("**/*",r=>{blocked.push(r.request().url()); return r.abort()});
  }
  function timeline(page,opts){
   const label=page===posts?"Posts":"Replies", url=page===posts?home:location;
   let refreshed=false;
   return {
    async url(){return refreshed ? opts.after || url : opts.route || url},
    async reload(){
     calls++;
     if(opts.fail)throw Error("reload failed");
     const head='<a href="/'+(opts.name??profile)+'">Profile</a>'+
       '<button role="tab" aria-selected="'+(opts.selected??true)+'">'+(opts.label??label)+'</button>';
     await page.setContent('<!doctype html><body>'+head+'<main>'+(opts.feed??feed)+'</main></body>');
     if(opts.shift)await page.evaluate(()=>{document.body.style.height="2400px"; document.documentElement.scrollTop=600;});
     if(opts.jump)Date.now=()=>now+17000;
     refreshed=true;
    },
    playwright:{getByRole(role,opt){
     const loc=page.getByRole(role,opt);
     return role!=="article"?loc:{
      nth(n){return {waitFor({state,timeout}){assert.equal(timeout,8000);return loc.nth(n).waitFor({state,timeout:Math.min(300,timeout)})}}},
      evaluateAll(fn){return loc.evaluateAll(fn)}
     }
    }}
   }
  }
  function tabs(replyOpts={},postOpts=replyOpts){
   return {replies:timeline(replies,replyOpts),posts:timeline(posts,postOpts)};
  }
  const pair=tabs();
  for(const invalid of [pair.replies,{posts:pair.posts},{replies:pair.replies},
    {posts:{...pair.posts,id:"7"},replies:{...pair.replies,id:"7"}},
    {...pair,posts:pair.replies},{posts:pair.replies,replies:pair.posts}]){
   await assert.rejects(readLatest(invalid,owner));
  }
  assert.equal(calls,0);
  const obs=await readLatest(tabs(),"@"+profile);
  assert.deepEqual(obs.items,[{url:"https://x.com/garden_demo/status/103",at:iso(80)}]);
  assert.equal(obs.account,owner);
  assert.ok(Date.parse(obs.checked_at)>=now);
  assert.equal(calls,2);
  const justPosted={feed:pinned+row(profile,'301',iso(12))};
  const newest={url:home.toLowerCase()+"/status/301",at:iso(12)};
  for(const view of [tabs({},justPosted),tabs(justPosted,{})]){
   const both=await readLatest(view,owner);
   assert.deepEqual(both.items,[newest,...obs.items]);
  }
  const conflict={feed:pinned+row(profile,'103',iso(81))};
  await assert.rejects(readLatest(tabs({},conflict),owner),/时间不一致/);
  const tie={feed:pinned+row(profile,'99',iso(80))};
  assert.equal((await readLatest(tabs({},tie),owner)).items[0].url,home.toLowerCase()+"/status/99");
  const modern=(name,id)=>'<article><a href="/'+name+'">@'+name+'</a>'+
    '<a id="post-time" href="/'+name+'/status/'+id+'">1m</a></article>';
  const recentId=String((BigInt(now-81000)-1288834974657n)<<22n);
  const modernRow=modern(owner,recentId);
  assert.equal((await readLatest(tabs({feed:foreign+modernRow}),owner)).items[0].at, iso(81));
  const wrapped='<div role="article">'+modernRow.replace('<article>', '<article role="none">')+'</div>';
  assert.equal((await readLatest(tabs({feed:foreign+wrapped}),owner)).items[0].at, iso(81));
  for(const s of [modern(owner,'111'),modernRow.replace('post-time','post'),
    modernRow.replace('garden_demo/status','other/status'),modernRow.replace('>1m','>'),
    modernRow.replace('id="post-time"', 'style="display:none" id="post-time"'),
    modernRow.replace('</article>','<a id="extra-time" href="/garden_demo/status/'+recentId+'">now</a></article>')]){
    await assert.rejects(readLatest(tabs({feed:foreign+s}),owner));
  }
  const loose=await readLatest(tabs({feed:foreign+recent.replace("User-Name","Layout")}),owner);
  assert.deepEqual(loose.items,obs.items);
  const adjacent=await readLatest(tabs({feed:foreign+recent.replace('Name</a><a','Name</a></div><div><a')}),owner);
  assert.deepEqual(adjacent.items,obs.items);
  const bad=[
    {route:"https://x.com/other"}, {route:location+".bad"}, {after:"https://x.com/home"},
    {selected:false},{label:"Media"},
    {name:"other"},{name:"external"}, {fail:true},{shift:true},
    {feed:foreign+pinned}, {feed:foreign+foreign}, {feed:""}, {feed:recent},
    {feed:recent+older.replace('datetime=', 'bad=')}, {feed:recent+older.replace('datetime=','x=')},
    {feed:recent+older.replace('garden_demo/status','friend/status')},
    {feed:recent+row(owner,"104",iso(-20))},
    {feed:recent+row(owner,"104","2026-02-29T10:00:00Z")},
    {feed:recent+row(owner,"104","1m")},
    {feed:recent+row(owner,"104","2026-02-01T10:00:00")},
    {feed:recent+older.replace('href="/garden_demo"','href="/other"')},
    {feed:recent+older.replace('href="/garden_demo"','href="#"')},
    {feed:recent+older.replace('href="/garden_demo/status/102"','href="#"')},
    {feed:recent+older.replace(/<time.+?<\/time>/,'')},
    {feed:feed+'<button>Retry</button>'},
    {feed:feed+'<button>显示 2 条帖子</button>'},
    {feed:feed+'<button>Show 3 posts</button>'}
  ];
  for(const opts of bad) {
    await assert.rejects(readLatest(tabs(opts,{}),owner),JSON.stringify(opts));
    await assert.rejects(readLatest(tabs({},opts),owner),JSON.stringify(opts));
  }
  const clock=Date.now;
  try {await assert.rejects(readLatest(tabs({},{jump:true}),owner),/超时/)}
  finally{Date.now=clock}
  let seq=0;
  const base=(changes={})=>({account:owner,session:"demo",id:"201",interval:70,
    valid_until:new Date(Date.now()+13000-(seq++)).toISOString(),latest_url:obs.items[0].url,
    latest_at:iso(80).replace('Z','+00:00'),ready_to_send:true,...changes});
  const check=(gate,opts={})=>checkBeforeClick(tabs(opts),owner,'demo','201',gate);
  const first=base();
  assert.equal((await check(first)).ready_to_send,true);
  assert.equal((await check(first)).ready_to_send,false);
  const invalid=[
   {account:"other"},{session:"other"},{id:"203"},{id:201},{ready_to_send:false},{interval:0},{interval:90},
   {interval:-1},{interval:1.5},{interval:"30"},
   {latest_at:iso(90)},{latest_url:obs.items[0].url+'0'},{valid_until:iso(1)},{valid_until:iso(-60)},
   {latest_at:iso(80).slice(0,-1)},{valid_until:"n/a"},{valid_until:iso(-5).slice(0,-1)},
   {valid_until:new Date(Date.now()+800).toISOString()}
  ];
  for(const opts of invalid)assert.equal((await check(base(opts))).ready_to_send,false,JSON.stringify(opts));
  assert.equal((await check(undefined)).ready_to_send,false);
  const newFeed={feed:foreign+row(owner,'105',iso(56))+older};
  const wait=await check(base(),newFeed);
  assert.equal(wait.ready_to_send,false);
  assert.equal(wait.latest.items[0].at,iso(56));
  assert.equal((await check(base({latest_url:wait.latest.items[0].url,latest_at:iso(56)}),newFeed)).ready_to_send,false);
  assert.equal((await check(base({interval:45,latest_url:wait.latest.items[0].url,latest_at:iso(56)}),newFeed)).ready_to_send,true);
  assert.equal((await check(base(),{feed:foreign+row(owner,"104",iso(75))+older})).ready_to_send,false);
  let attempted=0,blockedLatest;
  const click=(gate,opts,postOpts)=>clickTest(checkBeforeClick,tabs(opts,postOpts),owner,"demo","201",gate,
    {write:latest=>{blockedLatest=latest}},{async click({timeout}){assert.equal(timeout,1000);attempted++}});
  const once=base({interval:75});
  await click(once);
  assert.equal(attempted,1);
  await click(once);
  await click(base(),newFeed);
  assert.equal(blockedLatest.items[0].at,iso(56));
  await click(base(),{},justPosted);
  assert.deepEqual(blockedLatest.items,[newest,...obs.items]);
  await click(base(),justPosted,{});
  assert.deepEqual(blockedLatest.items,[newest,...obs.items]);
  await assert.rejects(click(base(),{name:"other"},{}));
  await assert.rejects(click(base(),{},{selected:false}));
  await assert.rejects(click(base(),{},{fail:true}));
  assert.equal(attempted,1);
  assert.deepEqual(blocked,[]);
  // The CLI checks freshness against real time, independent of the fixture clock.
  Date.now=realClock;
  const {execFileSync}=require("node:child_process");
  const firstPost={feed:pinned+row(profile,"304",iso(75))};
  const before=await readLatest(tabs({},firstPost),owner);
  const raw=execFileSync("python",["-B","-c",`
import tempfile,subprocess,json,sys
from pathlib import Path
with tempfile.TemporaryDirectory() as temp:
    def run(*args, data=None):
        raw=subprocess.run([sys.executable,'-B','scripts/garden.py','--home',temp,*args],
                           input=json.dumps(data),text=True,encoding='utf-8',capture_output=True,check=True)
        return json.loads(raw.stdout)
    payload={'account':'garden_demo','mode':'visits','as_of':'2026-01-01T01:01:01Z','items':[
        {'id':'201','user_id':'311','author':'bird','following':True,'replied':False,'text':'A short note.'}]}
    src=Path(temp)/'input.json'
    src.write_text(json.dumps(payload),encoding='utf-8')
    sid=run('plan',str(src),'--allow','comment')['session']
    key=run('edit',sid,'201','--draft','Tell me more about this note.')['items'][0]['check']
    gate=run('reserve',sid,'201','--confirm',key,'--latest','-',data=json.load(sys.stdin))['gate']
    print(json.dumps(gate))
`],{cwd:path.join(__dirname,'..'),input:JSON.stringify(before),env:{...process.env,PYTHONUTF8:"1"},encoding:'utf8'});
  const cliGate=JSON.parse(raw);
  assert.equal(cliGate.latest_url,home.toLowerCase()+"/status/304");
  assert.equal((await checkBeforeClick(tabs({},firstPost),owner,cliGate.session,'201',cliGate)).ready_to_send,true);
  assert.equal((await checkBeforeClick(tabs({},firstPost),owner,cliGate.session,'201',cliGate)).ready_to_send,false);
  console.log("PASS, real garden.py reserve via stdin accepted simulated browser observation and yielded a single-use gate.");
  console.log("PASS, "+calls+" synthetic refreshes, "+bad.length+" invalid cases on each timeline and "+invalid.length+" invalid gates, no external request.");
 }finally{Date.now=realClock;await browser.close()}
}
module.exports=runChecks;
if(require.main===module){
 require("playwright").chromium.launch({executablePath:process.env.CHROME,headless:true})
   .then(runChecks).catch(err=>{console.error(err);process.exitCode=1});
}
