const {chromium}=require("playwright");
const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
const src=fs.readFileSync(path.join(__dirname,"../references/browser-check.md"),"utf8");
const [helpers,action]=src.split("```js").slice(1).map(r=>r.split("```")[0]);
const {readLatest,checkBeforeClick}=new Function(helpers+"\nreturn {readLatest,checkBeforeClick}")();
const clickTest = new (Object.getPrototypeOf(async function(){}).constructor)(
  "checkBeforeClick","repliesTab","account","session","id","gate","nodeRepl","oneButton",action);
const now=Date.now();
Date.now=()=>now;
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
const location="https://x.com/"+profile+"/with_replies";
let calls=0;
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true});
 try{
  const page=await browser.newPage({offline:true});
  const blocked=[];
  await page.route("**/*",r=>{blocked.push(r.request().url()); return r.abort()});
  function tab(opts={}){
   let refreshed=false;
   return {
    async url(){return refreshed ? opts.after || location : opts.route || location},
    async reload(){
     calls++;
     if(opts.fail)throw Error("reload failed");
     const head='<a href="/'+(opts.name??profile)+'">Profile</a>';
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
  const obs=await readLatest(tab(),"@"+profile);
  assert.deepEqual(obs.items,[{url:"https://x.com/garden_demo/status/103",at:iso(80)}]);
  assert.equal(obs.account,owner);
  assert.ok(Date.parse(obs.checked_at)>=now);
  assert.equal(calls,1);
  const modern=(name,id)=>'<article><a href="/'+name+'">@'+name+'</a>'+
    '<a id="post-time" href="/'+name+'/status/'+id+'">1m</a></article>';
  const recentId=String((BigInt(now-81000)-1288834974657n)<<22n);
  const modernRow=modern(owner,recentId);
  assert.equal((await readLatest(tab({feed:foreign+modernRow}),owner)).items[0].at, iso(81));
  const wrapped='<div role="article">'+modernRow.replace('<article>', '<article role="none">')+'</div>';
  assert.equal((await readLatest(tab({feed:foreign+wrapped}),owner)).items[0].at, iso(81));
  for(const s of [modern(owner,'111'),modernRow.replace('post-time','post'),
    modernRow.replace('garden_demo/status','other/status'),modernRow.replace('>1m','>'),
    modernRow.replace('id="post-time"', 'style="display:none" id="post-time"'),
    modernRow.replace('</article>','<a id="extra-time" href="/garden_demo/status/'+recentId+'">now</a></article>')]){
    await assert.rejects(readLatest(tab({feed:foreign+s}),owner));
  }
  const loose=await readLatest(tab({feed:foreign+recent.replace("User-Name","Layout")}),owner);
  assert.deepEqual(loose.items,obs.items);
  const adjacent=await readLatest(tab({feed:foreign+recent.replace('Name</a><a','Name</a></div><div><a')}),owner);
  assert.deepEqual(adjacent.items,obs.items);
  const bad=[
    {route:"https://x.com/garden_demo"}, {route:location+".bad"}, {after:"https://x.com/home"},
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
  for(const opts of bad) await assert.rejects(readLatest(tab(opts),owner),JSON.stringify(opts));
  const clock=Date.now;
  try {await assert.rejects(readLatest(tab({jump:true}),owner),/超时/)}
  finally{Date.now=clock}
  let seq=0;
  const base=(changes={})=>({account:owner,session:"demo",id:"201",interval:70,
    valid_until:new Date(Date.now()+13000-(seq++)).toISOString(),latest_url:obs.items[0].url,
    latest_at:iso(80).replace('Z','+00:00'),ready_to_send:true,...changes});
  const check=(gate,opts={})=>checkBeforeClick(tab(opts),owner,'demo','201',gate);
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
  const click=(gate,opts)=>clickTest(checkBeforeClick,tab(opts),owner,"demo","201",gate,
    {write:latest=>{blockedLatest=latest}},{async click({timeout}){assert.equal(timeout,1000);attempted++}});
  const once=base({interval:75});
  await click(once);
  assert.equal(attempted,1);
  await click(once);
  await click(base(),newFeed);
  assert.equal(blockedLatest.items[0].at,iso(56));
  await assert.rejects(click(base(),{name:"other"}));
  assert.equal(attempted,1);
  assert.deepEqual(blocked,[]);
  const {execFileSync}=require("node:child_process");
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
`],{cwd:path.join(__dirname,'..'),input:JSON.stringify(await readLatest(tab(),owner)),env:{...process.env,PYTHONUTF8:"1"},encoding:'utf8'});
  const cliGate=JSON.parse(raw);
  assert.equal((await checkBeforeClick(tab(),owner,cliGate.session,'201',cliGate)).ready_to_send,true);
  assert.equal((await checkBeforeClick(tab(),owner,cliGate.session,'201',cliGate)).ready_to_send,false);
  console.log("PASS, real garden.py reserve via stdin accepted simulated browser observation and yielded a single-use gate.");
  console.log("PASS, isolated Chromium, "+calls+" synthetic refreshes, "+bad.length+" invalid pages and "+invalid.length+" invalid gates, no external request.");
 }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
