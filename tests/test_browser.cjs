const fs = require("node:fs"), path = require("node:path"), assert = require("node:assert/strict");
const src = fs.readFileSync(path.join(__dirname,"../references/browser-check.md"),"utf8");
const [helpers,action] = src.split("```js").slice(1).map(r=>r.split("```")[0]);
const init = new Function("cua", helpers +
  "\nreturn {enterGarden,recoverGardenOpening,readLatest,checkBeforeClick,finishGarden,execute:async(work,gate,prepareOne,nodeRepl)=>{" +
  action + "}}");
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

  const page=await browser.newPage({offline:true}), blocked=[];
  await page.route("**/*",r=>{blocked.push(r.request().url()); return r.abort()});
  const list="https://x.com/home", target="https://x.com/bird/status/201";
  const job={account:owner,session:"demo",kind:"comment",id:"201",url:target};
  const ack={...job, demo:false, status:"done",receipt:"https://x.com/garden_demo/status/543"};
  const postsURL=home.toLowerCase(), repliesURL=location.toLowerCase();
  function makeTab(reply={},post=reply, initial=list, afterBack){
    const log=[], history=[];
    let here=initial, inNavigation=false, closed=false;
    async function change(url){
      assert.ok(!inNavigation,"no concurrent page changes");
      assert.ok(!closed);
      inNavigation=true;
      try{
        const opts=url===postsURL?post:url===repliesURL?reply:
          url===list&&log.length&&afterBack?afterBack:{};
        const label=url===postsURL?"Posts":"Replies";
        if(!url)throw Error("no navigation");
        log.push(url);
        if(opts.fail)throw Error("navigation error");
        if(url===postsURL || url===repliesURL)calls++;
        here=opts.after||opts.route||url;
        const head='<a href="/'+(opts.name??profile)+'">Profile</a>'+
          '<button role="tab" aria-selected="'+(opts.selected??true)+'">'+(opts.label??label)+'</button>';
        await page.setContent('<!doctype html><body>'+head+'<main>'+(opts.feed??feed)+'</main></body>');
        if(opts.shift)await page.evaluate(()=>{document.body.style.height="2400px";document.documentElement.scrollTop=600;});
        if(opts.jump)Date.now=()=>now+17000;
      } finally {inNavigation=false}
    }
    return {
      log, async url(){return here}, async getAXState(){return ""},
      async goto(url){history.push(here);await change(url)},
      async back(){await change(history.pop())},
      async close(){assert.ok(!closed);closed=true;log.push("close")},
      async boot(){await change(initial);log.length=0;return this},
      playwright:{evaluate:fn=>page.evaluate(fn),getByRole(role,opt){
        const loc=page.getByRole(role,opt);
        return role!=="article"?loc:{
          nth(n){return {waitFor({state,timeout}){assert.equal(timeout,8000);return loc.nth(n).waitFor({state,timeout:Math.min(300,timeout)})}}},
          evaluateAll(fn){return loc.evaluateAll(fn)}
        }
      }}
    };
  }
  const tabs=(reply={},post=reply)=>makeTab(reply,post);
  const readLatest=async tab=>{
    const ops=init();
    const item=await ops.enterGarden(job,await tab.boot());
    const latest=await ops.readLatest(item);
    assert.equal(await tab.url(),target);
    await ops.finishGarden(item);
    assert.equal(await tab.url(),list);
    return latest;
  };
  const prepare=async(tab,item)=>{
    assert.equal(await tab.url(),item.url);
    return {count:async()=>1,isEnabled:async()=>true,async click({timeout}){assert.equal(timeout,1000);attempted++}};
  };
  const pair=makeTab();
  const ops=init();
  for(const invalid of [{posts:pair,replies:pair},pair,null,{}])await assert.rejects(ops.readLatest(invalid));
  for(const invalid of [{url:"https://x.com/other"}, {id:"202"},{kind:"like"},{account:"invalid!"}]){
    await assert.rejects(ops.enterGarden({...job,...invalid},pair));
  }
  assert.equal(calls,0);
  const serial=await pair.boot();
  const starting=ops.enterGarden(job,serial);
  await assert.rejects(ops.enterGarden(job,serial));
  const item=await starting;
  await assert.rejects(ops.enterGarden(job));
  const reading=ops.readLatest(item);
  await assert.rejects(ops.readLatest(item));
  await assert.rejects(ops.finishGarden(item,ack));
  const obs=await reading;
  assert.deepEqual(obs.items,[{url:"https://x.com/garden_demo/status/103",at:iso(80)}]);
  assert.equal(obs.account,owner);
  assert.ok(Date.parse(obs.checked_at)>=now);
  assert.deepEqual(serial.log,[target,postsURL,repliesURL,postsURL,target]);
  assert.equal(await ops.finishGarden(item),"returned");
  assert.equal(await serial.url(),list);
  assert.ok(!serial.log.includes("close"));
  await assert.rejects(ops.finishGarden(item));
  const dirty=await makeTab().boot();
  await page.setContent('<a href="/garden_demo">Profile</a><textarea>unsaved</textarea>');
  await assert.rejects(ops.enterGarden(job,dirty),/草稿/);
  assert.deepEqual(dirty.log,[]);
  for (const draft of ['<div data-testid="attachments"><img alt="preview"></div>',
    '<input type="text" name="pollChoice" value="A">','<div role="dialog"></div>']){
    await page.setContent('<a href="/garden_demo">Profile</a><form><div contenteditable="true"></div>'+draft+'</form>');
    await assert.rejects(ops.enterGarden(job,dirty),/草稿/);
    assert.deepEqual(dirty.log,[]);
  }
  await page.setContent('<a href="/garden_demo">Profile</a><form><textarea></textarea></form><article><img alt="post"></article>');
  assert.equal(await ops.finishGarden(await ops.enterGarden(job,dirty)),"returned");
  const source=await makeTab({},{},target.replace("bird","Bird")).boot();
  const same=await ops.enterGarden(job,source);
  assert.equal(await ops.finishGarden(same,ack),"unchanged");
  assert.deepEqual(source.log,[]);
  const feedShift=await makeTab({},{},list,{feed:foreign}).boot();
  const displaced=await ops.enterGarden(job,feedShift);
  assert.equal(await ops.finishGarden(displaced,ack,"https://x.com/friend/status/1010"),"position-changed");
  await assert.rejects(ops.enterGarden(job,feedShift),/禁止多开/);
  assert.equal(await ops.finishGarden(displaced,ack,"https://x.com/friend/status/1011"),"position-changed");
  assert.equal(await ops.finishGarden(displaced,ack,"https://x.com/friend/status/1010"),"returned");
  assert.deepEqual(feedShift.log,[target,list]);
  const lost=await makeTab({},{},list,{feed:pinned}).boot();
  await page.setContent('<a href="/garden_demo">Profile</a><main>'+pinned+row('Bird','201',iso(80))+'</main>');
  const relocating=await ops.enterGarden(job,lost);
  assert.equal(await ops.finishGarden(relocating,ack),"position-changed");
  await page.setContent('<a href="/garden_demo">Profile</a><main>'+row('bird','201',iso(80))+'</main>');
  assert.equal(await ops.finishGarden(relocating,ack),"returned");
  assert.deepEqual(lost.log,[target,list]);
  let inventory=[{id:"user"}];
  const failure=init({listTabs:async()=>inventory,async createBrowserTab(){throw Error("interrupted")}});
  await assert.rejects(failure.enterGarden(job),/interrupted/);
  await assert.rejects(failure.enterGarden(job),/禁止多开/);
  inventory.push({id:"unknown"});
  await assert.rejects(failure.recoverGardenOpening(),/新增页签/);
  inventory.pop();
  assert.equal(await failure.recoverGardenOpening(),"not-open");
  assert.equal(await failure.finishGarden(await failure.enterGarden(job,await makeTab().boot())),"returned");
  await assert.rejects(failure.recoverGardenOpening());
  // Owned tabs only, even when the result of a click is uncertain.
  let opened=0;
  const owned=init({listTabs:async()=>inventory,async createBrowserTab(browser,url,opts){
    assert.equal(browser,"iab");assert.deepEqual(opts,{visible:false});opened++;
    return makeTab({},{},url).boot();
  }});
  const temp=await owned.enterGarden(job);
  await assert.rejects(owned.enterGarden(job));
  assert.equal(opened,1);
  temp.attempted=true;
  await assert.rejects(owned.finishGarden(temp));
  for (const bad of [{session:"other"},{id:"999"},{account:"other"},{kind:"like"},{status:"reserved"},
    {receipt:"https://x.com/other/status/543"},{receipt:"https://x.com/garden_demo/status/201"},{demo:true}]){
    await assert.rejects(owned.finishGarden(temp,{...ack,...bad}));
  }
  assert.deepEqual(temp.tab.log,[]);
  assert.equal(await owned.finishGarden(temp,ack),"closed");
  assert.deepEqual(temp.tab.log,["close"]);
  for (const variant of [{kind:"follow",id:"212",url:"https://x.com/quiet_seed"},
    {kind:"like",id:"like:201",url:"https://x.com/quiet_seed/status/201"}]){
    const subject={...job,...variant};
    const next=await owned.enterGarden(subject);
    const receipt=subject.url.replace("quiet_seed","Quiet_Seed");
    await next.tab.goto(receipt);
    for (const wrong of [receipt+"0",receipt+"?foo",receipt.replace("Quiet","other")]){
      await assert.rejects(owned.finishGarden(next,{...ack,...subject,receipt:wrong}));
    }
    assert.equal(await owned.finishGarden(next,{...ack,...subject,receipt}),"closed");
  }
  const other=await ops.enterGarden(job,await makeTab().boot());
  await other.tab.goto("https://x.com/someone");
  await assert.rejects(ops.finishGarden(other,ack));
  assert.equal(await other.tab.url(),"https://x.com/someone");
  await other.tab.goto(ack.receipt);
  assert.equal(await ops.finishGarden(other,ack),"returned");
  assert.equal(await other.tab.url(),list);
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
  const base=(changes={})=>({...job,interval:70,
    valid_until:new Date(Date.now()+13000-(seq++)).toISOString(),latest_url:obs.items[0].url,
    latest_at:iso(80).replace('Z','+00:00'),ready_to_send:true,...changes});
  const shared=init();
  const check=async(gate,opts={})=>{
    const item=await shared.enterGarden(job,await makeTab(opts).boot());
    const result=await shared.checkBeforeClick(item,gate,prepare);
    await shared.finishGarden(item,{...ack,status:"skipped",receipt:""});
    return result;
  };
  const first=base();
  assert.equal((await check(first)).ready_to_send,true);
  assert.equal((await check(first)).ready_to_send,false);
  const invalid=[
   {account:"other"},{session:"other"},{id:"203"},{id:201},{kind:"like"},{url:"https://x.com/other/status/201"},{ready_to_send:false},{interval:0},{interval:90},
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
  const click=async(gate,opts={},postOpts=opts)=>{
    const item=await shared.enterGarden(job,await makeTab(opts,postOpts).boot());
    await shared.execute(item,gate,prepare,{write:v=>{blockedLatest=v.latest}});
    if(item.attempted){
      await assert.rejects(shared.finishGarden(item));
      await assert.rejects(shared.enterGarden(job));
      await assert.rejects(shared.readLatest(item));
    }
    await shared.finishGarden(item,ack);
  };
  for(const prepareBad of [async()=>null,async()=>({count:async()=>2}),
      async()=>({count:async()=>1,isEnabled:async()=>false}),
      async tab=>{await tab.goto("https://x.com/home");return {count:async()=>1,isEnabled:async()=>true}}]){
    const fail=init();
    const current=await fail.enterGarden(job,await makeTab().boot());
    await assert.rejects(fail.execute(current,base(),prepareBad,{}));
    await assert.rejects(fail.finishGarden(current));
  }
  const timed=init(), live=await timed.enterGarden(job,await makeTab().boot());
  await timed.execute(live,base(),async(...args)=>{Date.now=()=>now+15000;return prepare(...args)},{write:()=>{}});
  Date.now=clock;
  assert.equal(live.attempted,false);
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
  // Failure retains the current item. Test each subsequent failure in a new REPL.
  await assert.rejects(readLatest(tabs({},{selected:false})));
  await assert.rejects(readLatest(tabs({},{fail:true})));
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
    slot=run('focus',sid,'201')
    gate=run('reserve',sid,'201','--confirm',key,'--focus',slot['focus'],'--latest','-',data=json.load(sys.stdin))['gate']
    result=run('record',sid,'201','--url','https://x.com/garden_demo/status/532')['navigation']
    assert run('focus',sid,'201','--release',slot['focus'])['released']
    print(json.dumps([gate,result]))
`],{cwd:path.join(__dirname,'..'),input:JSON.stringify(before),env:{...process.env,PYTHONUTF8:"1"},encoding:'utf8'});
  const [cliGate,nav]=JSON.parse(raw);
  assert.equal(cliGate.latest_url,home.toLowerCase()+"/status/304");
  const session=init();
  const ready=await session.enterGarden({...job,session:cliGate.session},await makeTab({},firstPost).boot());
  assert.equal((await session.checkBeforeClick(ready,cliGate,prepare)).ready_to_send,true);
  assert.equal((await session.checkBeforeClick(ready,cliGate,prepare)).ready_to_send,false);
  assert.equal(await session.finishGarden(ready,nav),"returned");
  console.log("PASS, real garden.py reserve via stdin accepted simulated browser observation and yielded a single-use gate.");
  console.log("PASS, "+calls+" synthetic refreshes, "+bad.length+" invalid cases on each timeline and "+invalid.length+" invalid gates, no external request.");
 }finally{Date.now=realClock;await browser.close()}
}
module.exports=runChecks;
if(require.main===module){
 require("playwright").chromium.launch({executablePath:process.env.CHROME,headless:true})
   .then(runChecks).catch(err=>{console.error(err);process.exitCode=1});
}
