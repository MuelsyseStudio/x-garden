const assert=require('node:assert/strict');
const path=require('node:path'),fs=require('node:fs'),{pathToFileURL}=require('node:url');
const {chromium}=require('playwright');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true});
 try{
  const page=await browser.newPage({offline:true,viewport:{width:1366,height:900}});
  const file=pathToFileURL(path.resolve(process.argv[2])).href, requests=[],errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("request",r=>{if(!r.url().startsWith("file:"))requests.push(r.url())});
  await page.goto(file,{waitUntil:'load'});
  const raw=JSON.parse(await page.locator('#data').textContent());
  assert.deepEqual(errors,[]);
  for(const width of [1366,390]){
    await page.setViewportSize({width,height:width===390?844:900});
    const nav=page.locator('nav button');
    for(const [i,name] of ['home','daily','detail','friends','peers'].entries()){
      await nav.nth(i).click();
      assert.equal(await page.locator('main > section:visible').getAttribute('id'),name);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width+name);
      if(process.argv[3] && (i===0 || width>400 && (i===2 || i===3)))await page.screenshot({path:process.argv[3]+'-'+name+'-'+width+'.png'});
      if(i===2){
        await page.selectOption('#scope','all');
        assert.equal(await page.locator('#count').innerText(),raw.coverage.receipts+' 条');
        if(raw.coverage.receipts>15){
          await page.click('#next'); assert.match(await page.locator('#pos').innerText(),/^2 /);
          await page.click('#prev');
        }
        await page.fill('#q',raw.receipts[0].id);
        assert.equal(await page.locator('#rows tbody tr').count(),1);
        await page.fill('#q','');
        await page.selectOption('#scope','diff');
        assert.equal(await page.locator('#count').innerText(),raw.coverage.zero_with_public+' 条');
        if(raw.focus_labels.length)await page.selectOption('#scope','focus');
      }
      if(i===3){
        await page.selectOption('#kind','quiet');
        assert.equal(await page.locator('#graph .rel').count(),raw.relationships.filter(r=>r.quiet).length);
        await page.selectOption('#kind','');
        assert.equal(await page.locator('#graph .rel').count(),raw.relationships.length);
      }
      if(i===4&&raw.demo)assert.ok((await page.locator('#peers').innerText()).includes('达到阈值'));
    }
  }
  assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
  console.log('Offline checks passed for 5 views, desktop/mobile, filters, privacy, '+raw.coverage.receipts+' receipts.');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
