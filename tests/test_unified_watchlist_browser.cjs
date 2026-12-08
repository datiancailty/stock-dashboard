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
  const snapshot={stocks:rows.map((x,i)=>({code:x.code,name:x.name,price:10+i,quoteAsOf:dates,weeklyBoll:{asOf:dates,lower:7+i,middle:9.5+i,upper:11+i},positions:{asOf:dates},forwardBasis:{status:'missing',amount:null},confirmedBasis:{status:'ready',amount:1,windowStart:'2025-09-10',windowEnd:dates}})),events:[],updatedAt:dates+'T18:00:00+08:00'};
 // Keep the primary Part2 fixture intact; vary independent inputs on other cards.
 snapshot.stocks[1].confirmedBasis={status:'missing',amount:null};
 snapshot.stocks[2].confirmedBasis.amount=0;
 snapshot.stocks[3].price=null;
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
async function stripState(page,state,visible){
 const history=page.locator('#privateHistoryStrip');
 const actual={state:await history.getAttribute('data-state'),auth:await page.locator('#authStrip').isVisible(),history:await history.isVisible()};
 verify(`auth/history strips: ${state}`,actual.state===state&&actual.auth===visible&&actual.history===visible,actual);
}

async function part2Checks(page){
 const table=page.locator('#positions .boll-table').filter({hasText:'600000'});
 const headers=(await table.locator('th').allInnerTexts()).map(t=>t.replace(/\s/g,''));
 const rates=[2.5,3,3.5,4,5,5.5,6,6.5];
 const expected=['股票','现价/股息率','每股分红','周BOLL位置（下/中/上）',...rates.map(r=>`${r}%`)];
 verify('Part2: exact default columns in preview order',JSON.stringify(headers)===JSON.stringify(expected),headers);
 const row=code=>page.locator('#positions tbody tr').filter({hasText:code});
 const ready=row('600000'),missing=row('600008');
 const cells=(await ready.locator('td').allInnerTexts()).map(t=>t.replace(/\s/g,''));
 verify('Part2: stock, quote/yield and DPS occupy the first three cells',cells.length===12&&cells[0].includes('合成标的01')&&cells[0].includes('600000')&&cells[1]==='¥10.0010.00%'&&cells[2]==='1.000',cells.slice(0,4));
 const targets=rates.map(rate=>`¥${(100/rate).toFixed(2)}${rate>=5?'已达':`需涨${((100/rate/10-1)*100).toFixed(1)}%`}`);
 verify('Part2: each target price and status matches its rate',JSON.stringify(cells.slice(4))===JSON.stringify(targets),cells.slice(4));
 const card=ready.locator('td').nth(3),pending=missing.locator('td').nth(3);
 const text=(await card.innerText()).replace(/\s/g,'');
 verify('Part2: ready BOLL card shows zone, distance and ordered band labels',text.includes('中上轨之间')&&text.includes('距中轨+5.26%')&&/7\.00下轨9\.50中轨11\.00上轨/.test(text),text);
 const rail=card.locator('.boll-rail'),dot=card.locator('.boll-dot');
 const bar=await rail.count()?await rail.boundingBox():null,mark=await dot.count()?await dot.boundingBox():null;
 verify('Part2: visible ready rail and correctly placed price dot',bar&&mark&&bar.height>0&&bar.width>mark.width&&Math.abs(mark.x+mark.width/2-bar.x-bar.width*.75)<2,{bar,mark});
 const labels=await card.locator('.boll-nums > span').evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect()).map(r=>({left:r.left,right:r.right,height:r.height})));
 verify('Part2: three visible, nonoverlapping rail labels in reading order',labels.length===3&&labels.every((r,i)=>r.height>0&&r.right>r.left&&(!i||labels[i-1].right<=r.left)),labels);
 const pendingText=await pending.innerText();
 verify('Part2: missing BOLL shows pending, no invented rail or labels',/待.*更新|待补|缺失/.test(pendingText)&&!/[\d%]|下轨|中轨|上轨/.test(pendingText)&&await pending.locator('.boll-vis,.boll-rail,.boll-dot,.boll-nums,svg').count()===0,pendingText);
 // The preview is a local design artifact, not a runtime/CI dependency. Where
 // available, compare rendered styles at the same viewport (never copy its rows).
 if(fs.existsSync(path.join(ROOT,'ui-preview-part2.html'))){
  const reference=await page.context().newPage();
  try{
   await reference.setViewportSize(page.viewportSize());
   await reference.goto(new URL('/ui-preview-part2.html',page.url()).href);
   const sample=root=>root.evaluate(el=>{
    const specs={'.boll-group':['backgroundColor','borderRadius'],'.boll-group-head':['backgroundColor','padding'],'.boll-table':['tableLayout'],'.th-sell':['backgroundColor','color'],'.th-buy':['backgroundColor','color'],'.boll-rail':['height','backgroundImage'],'.boll-dot':['width','height'],'.buy-hit':['borderRadius','backgroundColor']};
    return Object.fromEntries(Object.entries(specs).flatMap(([selector,props])=>{
     const node=el.querySelector(selector);
     return props.map(p=>[`${selector} ${p}`,node?getComputedStyle(node)[p]:null]);
    }));
   });
   const ref=await sample(reference.locator('.page')),actual=await sample(page.locator('#positions'));
   const gaps=Object.keys(ref).filter(k=>ref[k]!==actual[k]).map(k=>({property:k,preview:ref[k],actual:actual[k]}));
   verify('1440px Part2: group card, headers, rail and target card match preview styles',!gaps.length,gaps);
  }finally{await reference.close();}
 }
 // Switch supported counts in memory; do not persist settings. Test both sides independently.
 for(const [buy,sell] of [[2,2],[4,4],[6,4],[4,8]]){
  const modes=await page.evaluate(([buy,sell])=>{
   const saved=bollSettings;
   try{
    bollSettings={...saved,buyCount:buy,sellCount:sell,sellStep:.25};renderBollGrid();
    return [...document.querySelectorAll('#positions .boll-table')].map(t=>{
     const w=t.parentElement;w.scrollLeft=w.scrollWidth;
     return {columns:t.tHead.rows[0].cells.length,scroll:w.scrollLeft,overflow:getComputedStyle(w).overflowX,pageFits:document.documentElement.scrollWidth===document.documentElement.clientWidth};
    });
   }finally{bollSettings=saved;renderBollGrid();}
  },[buy,sell]);
  const wide=Math.max(buy,sell)>=6;
  verify(`1440px Part2: buy ${buy}/sell ${sell} ${wide?'wrapper scroll only':'fits wrapper'}`,modes.length&&modes.every(m=>m.columns===4+buy+sell&&m.pageFits&&(wide?m.scroll>0&&['auto','scroll'].includes(m.overflow):m.scroll===0)),modes);
 }
}
async function desktopChecks(page,tab){
 const visible=await page.locator('.page:visible').evaluateAll(es=>es.map(e=>e.id));
 verify(`${tab}: only selected page visible`,visible.length===1&&visible[0]===tab,visible);
 if(tab==='holdings'){
  const cards=await page.locator('[data-watchlist-code]:visible').evaluateAll(es=>es.map(e=>Math.round(e.getBoundingClientRect().top)));
  const counts=Object.values(cards.reduce((o,y)=>(o[y]=(o[y]||0)+1,o),{}));
  verify('1440px: four cards per full row',counts.join(',')==='4,4,1',counts);
  const first=page.locator('[data-watchlist-code="600000"]');
  // Measure the visible text itself: a shared wrapper need not imply a shared line.
  const boxes=await first.evaluate(card=>{
   const result={};
   const walker=document.createTreeWalker(card,NodeFilter.SHOW_TEXT);
   for(let node;node=walker.nextNode();){
    for(const [key,pattern] of Object.entries({name:/合成标的01/,code:/600000/,remove:/移除/,price:/10\.00(?!%)/,yield:/10\.00%/})){
     const match=node.data.match(pattern);if(!match)continue;
     const range=document.createRange();range.setStart(node,match.index);range.setEnd(node,match.index+match[0].length);
     const {top,bottom,left,right}=range.getBoundingClientRect();result[key]={top,bottom,left,right,color:getComputedStyle(node.parentElement).color};
    }
   }
   return result;
  });
  const {name,code,remove,price,yield:rate}=boxes;
  const aligned=(...items)=>items.every(Boolean)&&Math.max(...items.map(r=>r.top))<Math.min(...items.map(r=>r.bottom));
  verify('Part1: identity and action share first line; price and yield share second',aligned(name,code,remove)&&aligned(price,rate)&&Math.max(name.bottom,code.bottom,remove.bottom)<=Math.min(price.top,rate.top)+1&&price.right<=rate.left,boxes);
  const rgb=rate?.color.match(/\d+/g)?.map(Number);
  verify('Part1: yield is orange',rgb&&rgb[0]>rgb[1]&&rgb[1]>rgb[2]+30&&rgb[1]>55&&rgb[0]>150,rate);

  const toggle=page.locator('#dashboardRefreshSummary'),details=page.locator('#dashboardRefreshDetails');
  const initial=await details.isVisible();await toggle.click();verify('health details toggle',await details.isVisible()!==initial);
  await desktopLayout(page,'health toggled');await toggle.click();verify('health details toggle back',await details.isVisible()===initial);
 }
 const rowSelector={positions:'.boll-table tbody tr:visible',grid:'#gridBody tr:visible',strategy:'#tradeHistoryBody tr:has([data-delete-trade])'}[tab];
 if(rowSelector){const expected=tab==='strategy'?8:9;await page.waitForFunction(({sel,n})=>document.querySelectorAll(sel).length===n,{sel:rowSelector.replace(':visible',''),n:expected},{timeout:5000}).catch(()=>{});const n=await page.locator(rowSelector).count();verify(`${tab}: synthetic populated rows`,n===expected,n);}
 await desktopLayout(page,tab);
 if(tab==='positions')await part2Checks(page);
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
 await stripState(page,'signed-out',true);
 check('signed out starts without private reads',calls.length===0);
 check('ordinary route has no real-looking private rows',await page.locator('#holdingList [data-watchlist-code]').count()===0);
 await page.locator('[data-tab=holdings]').click();
 check('signed-out private tab opens login',await page.locator('#loginDialog').evaluate(x=>x.open));
 await page.locator('#loginUsername').fill('synthetic');await page.locator('#loginPassword').fill('fixture-only');
 await page.locator('#loginForm button[type=submit]').click();
 await page.waitForFunction(()=>!document.querySelector('#loginDialog').open&&trackedStocks.length===8);
 assert.deepEqual(loginRequests,['POST']);
 const reads=calls.filter(n=>n==='personal_get_part1').length;
 await page.reload({waitUntil:'networkidle'});
 await page.waitForFunction(()=>authSession&&trackedStocks.length===8);
 const migration=await page.evaluate(()=>personalMigrationState);
 try{
  for(const [state,value] of [['unavailable',null],['empty',{source_files:0}]]){
   await page.evaluate(v=>{personalMigrationState=v;updateAuthUI();},value);
   await stripState(page,state,true);
  }
 }finally{await page.evaluate(v=>{personalMigrationState=v;updateAuthUI();},migration);}
 await stripState(page,'ready',false);
 check('reload restores session and rereads holdings',calls.filter(n=>n==='personal_get_part1').length>reads);
 check('Part1 removes portfolio overview and cost form',await page.locator('#summaryCards,#addShares,#addCost').count()===0);
 const card=code=>page.locator(`[data-watchlist-code="${code}"]`);
 const cardText=async code=>(await card(code).innerText()).replace(/\s/g,'');
 check('Part1 omits Part2/3 statuses and dates',!/Part\s*[23]|BOLL|股息网格|已就绪|2026-09-10/i.test(await page.locator('#holdingList').innerText()));
 check('Part1: a missing basis leaves the known price',/11\.00.*待采集/.test(await cardText('600001'))&&!/\d%/.test(await cardText('600001')));
 check('Part1: zero dividend is not missing',/12\.00.*0\.00%/.test(await cardText('600002'))&&!/待采集/.test(await cardText('600002')));
 const missingQuote=await cardText('600003');
 verify('Part1: missing quote has two placeholders but only one collection hint',/最新价.*—.*股息率.*—/.test(missingQuote)&&missingQuote.match(/待采集/g)?.length===1,missingQuote);
 const unavailable=await page.evaluate(()=>{
  const saved=market,loaded=marketLoaded;
  try{market={stocks:[],events:[]};marketLoaded=false;renderHoldings();return [...document.querySelectorAll('[data-watchlist-code]')].map(e=>e.innerText.replace(/\s/g,''));}
  finally{market=saved;marketLoaded=loaded;renderHoldings();}
 });
 verify('Part1: unreadable snapshot is not per-stock missing data',unavailable.length===8&&unavailable.every(t=>/最新价.*—.*股息率.*—/.test(t)&&!t.includes('待采集')),unavailable);
 await page.locator('#stockSearch').fill('hczj');
 await page.locator('[data-pick="600008"]').click();
 await page.locator('#showAdd').click();
 check('search add remains draft',await page.evaluate(()=>trackedStocks.length===8&&watchlistDraft.length===9));
 await page.locator('[data-delete-watchlist="600000"]').click();
 check('removal is reversible draft',await card('600000').getByRole('button',{name:/撤销/}).isVisible());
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
   if(tab==='holdings')check(`${width}px Part1: every removal button is inside the visible card`,await page.locator('#holdingList [data-watchlist-code]').evaluateAll(cards=>cards.length===9&&cards.every(card=>{const bounds=card.getBoundingClientRect(),box=card.querySelector('button')?.getBoundingClientRect();return box?.width>0&&box.right<=bounds.right+1&&box.left>=bounds.left-1&&box.top>=bounds.top-1&&box.bottom<=bounds.bottom+1;})));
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
 check('sign-out removes private rows',await page.locator('#holdingList [data-watchlist-code]').count()===0);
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
