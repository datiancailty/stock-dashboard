/* Isolated browser acceptance: synthetic fixtures only, external requests blocked.
   Requires playwright on NODE_PATH and a configured Playwright browser cache. */
const fs=require('node:fs'),path=require('node:path'),http=require('node:http');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const ROOT=path.resolve(__dirname,'..');
const OUT=process.env.DASHBOARD_TEST_OUTPUT;
if(!OUT||!path.isAbsolute(OUT))throw new Error('Set an absolute DASHBOARD_TEST_OUTPUT outside the repository');
fs.mkdirSync(OUT,{recursive:true});
const contentTypes={'.html':'text/html','.css':'text/css','.js':'application/javascript','.json':'application/json'};
const server=http.createServer((req,res)=>{
 const route=decodeURIComponent(new URL(req.url,'http://local.invalid').pathname);
 const file=path.resolve(ROOT,'.'+(route==='/'?'/index.html':route));
 if(!file.startsWith(ROOT+path.sep)||!fs.existsSync(file)||!fs.statSync(file).isFile()){res.writeHead(404);res.end();return;}
 res.setHeader('Content-Type',contentTypes[path.extname(file)]||'application/octet-stream');res.end(fs.readFileSync(file));
});
let browser;
const checks=[],errors=[],external=[],regressions=[],browserDiagnostics=[];
const verify=(label,ok,detail)=>{if(ok)checks.push(label);else regressions.push({label,detail});};
const check=(label,value)=>{assert.ok(value,label);checks.push(label);};
// Runs in the isolated page instead of the network SDK. Reads use the real app loaders.
const rows=Array.from({length:8},(_,i)=>({code:String(600000+i),name:'合成标的'+String(i+1).padStart(2,'0'),shares:i===0?100:0,cost:i===0?9:0}));
const catalog=[...rows.map(x=>({...x,market:'SH'})),{code:'600008',name:'合成追加',market:'SH',initials:'hczj'}];
function installSyntheticClient(rows){
  const dates='2026-09-10';
  const snapshot={stocks:rows.map((x,i)=>({code:x.code,name:x.name,price:10+i,quoteAsOf:dates,weeklyBoll:{asOf:dates,lower:8+i,middle:10+i,upper:12+i},positions:{asOf:dates},forwardBasis:{status:'missing',amount:null},confirmedBasis:{status:'ready',amount:1,windowStart:'2025-09-10',windowEnd:dates}})),events:[],updatedAt:dates+'T18:00:00+08:00'};
 let saved=structuredClone(rows), callback;
 const session={user:{id:'synthetic-only'}};
 window.supabase={createClient:()=>({auth:{
  onAuthStateChange:fn=>{callback=fn;},
  getSession:async()=>({data:{session:sessionStorage.syntheticLogin?session:null}}),
  setSession:async()=>{sessionStorage.syntheticLogin='1';callback('SIGNED_IN',session);return {error:null};},
  signOut:async()=>{sessionStorage.removeItem('syntheticLogin');callback('SIGNED_OUT',null);}
 },rpc:async(name,args={})=>{
  await window.recordSyntheticRpc(name);
  const trades=rows.map((s,i)=>({id:`synthetic-${i}`,code:s.code,name:s.name,date:dates,price:10+i,shares:100,action:'买入',learning:'合成复盘：观察周轨与股息率变化。',context:{asOf:dates,yield:5.25}}));
  const responses={personal_get_part1:{watchlist:saved},personal_get_part2:{groups:[],extraStocks:[]},personal_get_part4_v4:snapshot,personal_get_part5:{items:[]},personal_get_part6:{trades:{records:trades},feedback:{records:[]},analysis:{status:'waiting'},recommendations:{records:[]}},app_get_current_username:'本地合成验收',personal_get_migration_state:{source_files:1,watchlist_count:saved.length},personal_get_refresh_health:null};
  if(name==='personal_replace_watchlist'){saved=structuredClone(args.p_items);return {data:{count:saved.length}};}
  if(!Object.hasOwn(responses,name))throw Error('Unexpected RPC: '+name);
  return {data:structuredClone(responses[name]),error:null};
 }})};
}
// Measure rendered boxes, not CSS declarations (overflow:hidden can mask a wide table).
async function desktopLayout(page,label){
 const issues=await page.evaluate(()=>{
  const bad=[],vw=document.documentElement.clientWidth;
  if(document.documentElement.scrollWidth>vw)bad.push({page:document.documentElement.scrollWidth,viewport:vw});
  for(const t of document.querySelectorAll('.page.active table')){
   if(!t.getClientRects().length)continue;
   const wrap=t.parentElement,box=t.getBoundingClientRect(),frame=wrap.getBoundingClientRect();
   if(wrap.scrollWidth>wrap.clientWidth+1||box.right>frame.right+1||box.left<frame.left-1)
    bad.push({table:t.className||t.id,wrapper:wrap.className,scroll:wrap.scrollWidth,client:wrap.clientWidth});
  }
  for(const e of document.querySelectorAll('.page.active :is(button,input,select,article,section,table),header,nav')){
   const r=e.getBoundingClientRect();if(r.width&&(r.right>vw+1||r.left < -1))bad.push({element:e.id||e.className,left:r.left,right:r.right});
  }
  return bad.slice(0,20);
 });
 verify(`${label}: visible tables fit wrappers and controls fit viewport`,!issues.length,issues);
}
const strategyIds=`exportTradesCsv importTradesCsv tradeCsvFile refreshStrategy showTradeRecord strategyPrivateStatus strategyApiHealth strategyFreshness profileAuditStatus externalRules behaviorEvidence nonExecutableSuggestions evolutionStatus evolutionHeadline evolutionOverall evolutionThoughts evolutionEvidence evolvedRules nextObservations focusedStudyMeta focusedStudyGrid evolutionDisclaimer strategyStage strategyProgress strategyStats strategyPerformance learnedRules briefCommandTitle briefCommandBadge briefCommandReason briefCommandFacts briefFeedbackActions briefFeedbackStatus strategyAdvice tradeRecordCount tradeHistoryBody`.split(' ');
async function desktopChecks(page,tab){
 const visible=await page.locator('.page:visible').evaluateAll(es=>es.map(e=>e.id));
 verify(`${tab}: only selected page visible`,visible.length===1&&visible[0]===tab,visible);
 if(tab==='holdings'){
  const cards=await page.locator('[data-watchlist-code]:visible').evaluateAll(es=>es.map(e=>Math.round(e.getBoundingClientRect().top)));
  const counts=Object.values(cards.reduce((o,y)=>(o[y]=(o[y]||0)+1,o),{}));
  verify('1440px: nine watchlist cards in rows of 3–4 except last',cards.length===9&&counts.slice(0,-1).every(n=>n===3||n===4)&&counts.length>=3&&counts.at(-1)<=4,counts);
  const toggle=page.locator('#dashboardRefreshSummary'),details=page.locator('#dashboardRefreshDetails');
  const initial=await details.isVisible();await toggle.click();verify('health details toggle',await details.isVisible()!==initial);
  await desktopLayout(page,'health toggled');await toggle.click();verify('health details toggle back',await details.isVisible()===initial);
 }
 const rowSelector={positions:'.boll-table tbody tr:visible',grid:'#gridBody tr:visible',strategy:'#tradeHistoryBody tr:has([data-delete-trade])'}[tab];
 if(rowSelector){const expected=tab==='strategy'?8:9;await page.waitForFunction(({sel,n})=>document.querySelectorAll(sel).length===n,{sel:rowSelector.replace(':visible',''),n:expected},{timeout:5000}).catch(()=>{});const n=await page.locator(rowSelector).count();verify(`${tab}: synthetic populated rows`,n===expected,n);}
 await desktopLayout(page,tab);
 if(tab==='positions'){
  // Settings persistence is disabled. Exercise only the in-memory layout override.
  const dense=await page.evaluate(()=>{const saved=bollSettings;try{bollSettings={...saved,buyCount:8,sellCount:8,sellStep:.25};renderBollGrid();const w=document.querySelector('.boll-table-wrap'),n=w.querySelector('thead tr').cells.length;w.scrollLeft=w.scrollWidth;return {columns:n,scroll:w.scrollLeft,overflow:getComputedStyle(w).overflowX,page:document.documentElement.scrollWidth,client:document.documentElement.clientWidth};}finally{bollSettings=saved;renderBollGrid();}});
  verify('dense BOLL override scrolls inside wrapper, not page',dense.columns>=16&&dense.scroll>0&&['auto','scroll'].includes(dense.overflow)&&dense.page===dense.client,dense);
 }
 if(tab==='strategy'){
  const missing=await page.evaluate(ids=>ids.filter(id=>document.querySelectorAll(`#${id}`).length!==1),strategyIds);verify('Part6 legacy IDs remain unique',!missing.length,missing);
  const anchors=['tradeHistoryBody','strategyAdvice','evolutionHeadline'];
  const subtabs=page.locator('#strategy [role=tablist] [role=tab]');
  const count=await subtabs.count();verify('Part6 has three subtabs',count===3,count);
  if(count===3)for(const i of [0,1,2,0]){
   await subtabs.nth(i).click();const states=await Promise.all(anchors.map(id=>page.locator(`#${id}`).evaluateAll(es=>es.some(e=>e.checkVisibility()))));
   verify(`Part6 subtab ${i+1} shows only its content`,states.every((v,j)=>v===(i===j)),states);await desktopLayout(page,`Part6 subtab ${i+1}`);
  }
 }
}
async function main(){
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const origin=`http://127.0.0.1:${server.address().port}`;
 browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE}:{})});
 const context=await browser.newContext({viewport:{width:1500,height:1080},deviceScaleFactor:1});
 const calls=[],intervals=[],loginRequests=[];
 await context.exposeBinding('recordSyntheticRpc',(_,name)=>calls.push(name));
 await context.exposeBinding('recordInterval',(_,ms)=>intervals.push(ms));
 await context.addInitScript(()=>{const original=window.setInterval;window.setInterval=(fn,ms,...args)=>{void window.recordInterval(ms);return original(fn,ms,...args);};});
 await context.route('**/*',async route=>{
  const url=new URL(route.request().url());
  if(url.origin!==origin){external.push(url.origin);await route.abort();return;}
  if(url.pathname==='/assets/runtime-config.js')return route.fulfill({contentType:'application/javascript',body:'window.STOCK_DASHBOARD_SUPABASE_CONFIG={url:location.origin,anonKey:"synthetic"};'});
  if(url.pathname.startsWith('/assets/supabase-js.'))return route.fulfill({contentType:'application/javascript',body:`(${installSyntheticClient})(${JSON.stringify(rows)});`});
  if(url.pathname==='/functions/v1/username-login'){
   loginRequests.push(route.request().method());return route.fulfill({json:{access_token:'synthetic',refresh_token:'synthetic'}});
  }
  if(url.pathname==='/data/stock-catalog.json'){await route.fulfill({json:catalog});return;}
  await route.continue();
 });
 const page=await context.newPage();page.on('pageerror',error=>errors.push(error.message));
 page.on('console',msg=>{
  if(msg.type()!=='error')return;
  // Chromium reports this document-policy diagnostic at error level; it is not JS.
  if(msg.text()==="The Content Security Policy directive 'frame-ancestors' is ignored when delivered via a <meta> element.")browserDiagnostics.push(msg.text());
  else errors.push(msg.text());
 });
 await page.clock.install();
 await page.goto(origin,{waitUntil:'networkidle'});
 const tabs=['holdings','positions','grid','calendar','news','strategy'];
 assert.deepEqual(await page.locator('.tab').evaluateAll(nodes=>nodes.map(n=>n.dataset.tab)),tabs);
 check('signed out starts without private reads',calls.length===0);
 check('ordinary route has no real-looking private rows',await page.locator('#watchlistBody tr').count()===0);
 await page.locator('[data-tab=holdings]').click();
 check('signed-out private tab opens login',await page.locator('#loginDialog').evaluate(x=>x.open));
 await page.locator('#loginUsername').fill('synthetic');await page.locator('#loginPassword').fill('fixture-only');
 await page.locator('#loginForm button[type=submit]').click();
 await page.waitForFunction(()=>!document.querySelector('#loginDialog').open&&trackedStocks.length===8);
 assert.deepEqual(loginRequests,['POST']);
 const reads=calls.filter(n=>n==='personal_get_part1').length;
 await page.reload({waitUntil:'networkidle'});
 await page.waitForFunction(()=>authSession&&trackedStocks.length===8);
 check('reload restores session and rereads holdings',calls.filter(n=>n==='personal_get_part1').length>reads);
 check('Part1 removes portfolio overview and cost form',await page.locator('#summaryCards,#addShares,#addCost').count()===0);
 check('real middle BOLL is ready',await page.locator('[data-watchlist-code="600000"]').innerText().then(t=>t.includes('BOLL已就绪')));
 check('mid-only is not ready',await page.evaluate(()=>{const b=market.stocks[0].weeklyBoll;market.stocks[0].weeklyBoll={asOf:b.asOf,lower:b.lower,mid:b.middle,upper:b.upper};const ok=watchlistDataStatus('600000',2).tone==='warning';market.stocks[0].weeklyBoll=b;return ok;}));
 await page.locator('#stockSearch').fill('hczj');
 await page.locator('[data-pick="600008"]').click();
 await page.locator('#showAdd').click();
 check('search add remains draft',await page.evaluate(()=>trackedStocks.length===8&&watchlistDraft.length===9));
 await page.locator('[data-delete-watchlist="600000"]').click();
 check('removal is reversible draft',await page.locator('[data-watchlist-code="600000"]').evaluate(x=>x.classList.contains('removed')));
 await page.locator('[data-delete-watchlist="600000"]').click();
 await page.locator('#saveChanges').click();
 check('save opens scoped confirmation',await page.locator('#watchlistSaveDialog').evaluate(x=>x.open));
 check('no write before confirmation',!calls.includes('personal_replace_watchlist'));
 await page.locator('#confirmWatchlistSave').click();
 await page.waitForFunction(()=>trackedStocks.length===9&&!watchlistSaving);
 check('single confirmed write',calls.filter(n=>n==='personal_replace_watchlist').length===1);
 check('saved original metadata preserved',await page.evaluate(()=>trackedStocks.find(x=>x.code==='600000').cost===9));
 await page.screenshot({path:path.join(OUT,'part1-synthetic.png'),fullPage:true});
 for(const width of [1440,1500,1024,390]){
  await page.setViewportSize({width,height:1080});
  for(const tab of tabs){
   await page.locator(`[data-tab=${tab}]`).click();
   if(width===1440)await desktopChecks(page,tab);
   const size=await page.evaluate(()=>({scroll:document.documentElement.scrollWidth,client:document.documentElement.clientWidth}));
   if(size.scroll>size.client){
    const detail=await page.evaluate(()=>[...document.querySelectorAll('.page.active *')].map(e=>({tag:e.tagName,id:e.id,cls:e.className,x:e.getBoundingClientRect().x,right:e.getBoundingClientRect().right,width:e.getBoundingClientRect().width,style:{minWidth:getComputedStyle(e).minWidth,display:getComputedStyle(e).display,overflow:getComputedStyle(e).overflow}})).filter(e=>e.right>innerWidth).slice(0,30));
    console.log(JSON.stringify({overflow:{width,tab,size,detail}}));
    await page.screenshot({path:path.join(OUT,'overflow-synthetic.png'),fullPage:true});
   }
   check(`${width}px ${tab}: no page overflow`,size.scroll<=size.client);
   check(`${width}px ${tab}: active page visible`,await page.locator(`#${tab}`).isVisible());
   if(tab==='holdings')check(`${width}px Part1: every removal button is inside the visible card`,await page.evaluate(()=>{const bounds=document.querySelector('#holdingList').getBoundingClientRect();return [...document.querySelectorAll('[data-delete-watchlist]')].every(x=>{const box=x.getBoundingClientRect();return box.right<=bounds.right&&box.left>=bounds.left;});}));
   if(width===390&&tab==='holdings')await page.screenshot({path:path.join(OUT,`${tab}-mobile-synthetic.png`),fullPage:true});
  }
 }
 check('Part2 uses full saved universe',await page.evaluate(()=>bollItems().length===9));
 check('Part3 includes pending new symbol',await page.locator('#gridBody tr').count()===9);
 check('Part5 selector follows saved identities',await page.locator('#newsStockFilter option').count()===10);
 check('Part6 stock selector follows saved identities',await page.locator('#tradeStock option').count()===9);
 await page.locator('[data-tab=holdings]').click();const before=calls.filter(n=>n==='personal_get_part1').length;
 await page.locator('#refreshWatchlist').click();await page.waitForFunction(()=>!watchlistOperation);
 check('manual refresh rereads holdings',calls.filter(n=>n==='personal_get_part1').length>before);
 const idle=calls.length;await page.clock.fastForward(31*60*1000);
 await page.evaluate(()=>new Promise(r=>queueMicrotask(r)));
 check('31 idle minutes do not trigger private reads',calls.length===idle);
 await page.locator('#loginButton').click();
 check('sign-out removes private rows',await page.locator('#watchlistBody tr').count()===0);
 check('no private data localStorage writes',await page.evaluate(()=>localStorage.length===0));
 check('no external requests',external.length===0);
 check('no page JavaScript errors',errors.length===0);
 check('no dashboard poll registered',intervals.length===0);
 const allowed=new Set(['app_get_current_username','personal_get_migration_state','personal_get_refresh_health','personal_get_part1','personal_get_part2','personal_get_part4_v4','personal_get_part5','personal_get_part6','personal_replace_watchlist']);
 check('no Part0 or unexpected RPC',calls.every(n=>allowed.has(n)));
 for(const n of ['personal_get_part1','personal_get_part2','personal_get_part4_v4','personal_get_part5','personal_get_part6'])assert.ok(calls.includes(n),n);
 assert.deepEqual(regressions,[], 'Desktop layout/interaction regressions: '+JSON.stringify(regressions));
 const result={status:'passed',checks:checks.length,details:checks,syntheticOnly:true,hostedWrites:false,externalRequests:external.length,rpcNames:[...new Set(calls)],intervals,browserDiagnostics,pageErrors:errors};
 fs.writeFileSync(path.join(OUT,'verification.json'),JSON.stringify(result,null,2));console.log(JSON.stringify(result));
}
main().catch(error=>{console.error(error);fs.writeFileSync(path.join(OUT,'failure.json'),JSON.stringify({error:error.message,checks,regressions,errors,browserDiagnostics,external},null,2));process.exitCode=1;}).finally(async()=>{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));});
