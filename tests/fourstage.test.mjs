import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import test from 'node:test';
import { fixture,teacher,words } from './fixture.mjs';

test('four-stage protocol, isolated 19-member class, mobile viewport and teacher records', {timeout:240000}, async t=>{
 const db=await fixture();t.after(()=>db.close());
 const id='IT_FOUR_STAGE',pin='fixture-only-2026', code='IT_TEST_00';
 const ws=words.map((w,i)=>({...w,meanings:{vi:i?'thứ hai':'thứ nhất',en:i?'beta':'alpha'}}));
 const course={id,version:'v1',title:'四階段合成驗收',practiceStages:'four_stage_v1',words:ws};
 await teacher(db,'course',{document:course,manifest:{fixture:true}});
 await assert.rejects(teacher(db,'course',{document:{...course,id:'IT_BAD',words:words},manifest:{fixture:true}}),/invalid_four_stage_course/);
 await teacher(db,'save',{kind:'draft',name:'IT_DRAFT',expected:0,document:{lesson:{冊:'一',課:'二'},meta:{title:'合成草稿'}}});
 const drafts=(await db.query("select vocab_teacher.draft_catalog('https://issuer.test','teacher-A','{}') x")).rows[0].x;
 assert.equal(drafts[0].title,'合成草稿');assert.equal(drafts[0].book,'一');
 assert.equal((await db.query("select vocab_teacher.draft_catalog('https://issuer.test','teacher-B','{}') x")).rows[0].x.length,0);
 const codes=Array.from({length:19},(_,i)=>'IT_TEST_'+String(i).padStart(2,'0'));
 for(const c of codes)await teacher(db,'student',{code:c,pin});
 const rpc=async packet=>(await db.query('select public.vocab_request($1) x',[packet])).rows[0].x;
 const request=(operation,extra={})=>rpc({protocol:'supabase-v1',requestId:randomUUID(),operation,studentCode:code,pin,courseId:id,courseVersion:'v1',...extra});
 const day=(await request('daily_status')).practiceDate;
 assert.equal((await request('version')).fourStage,true);
 await t.test('nineteen isolated accounts have distinct reservations; missing audio blocks completion',async()=>{
  const other=codes.slice(1);
  const starts=await Promise.all(other.map(studentCode=>request('daily_start',{studentCode,practiceDate:day,sessionId:randomUUID()})));
  assert.equal(new Set(starts.map(s=>s.sessionId)).size,18);
  assert.ok(starts.every(s=>s.status==='in_progress'));
  const studentCode=other[0],sessionId=starts[0].sessionId,submissionId=randomUUID();
  const make=extra=>({eventId:randomUUID(),sessionId,practiceDate:day,studentCode,courseId:id,courseVersion:'v1',study:'vocab',mode:'practice',meaningLanguage:'vi',round:1,...extra});
  const match=ws.map(w=>make({action:'answer',stage:'match',questionType:'meaning_match',wordId:w.id,selectedWordId:w.id,selected:w.word}));
  const cloze=ws.map(w=>make({action:'answer',stage:'cloze',questionType:'context_cloze',wordId:w.id,selected:w.word,submissionId}));
  const data=[...match,make({action:'stage_pass',stage:'match'}),...cloze,make({action:'stage_pass',stage:'cloze',submissionId}),make({action:'session_complete',stage:'cloze',submissionId})];
  assert.equal((await request('events',{studentCode,events:data})).error,'daily_completion_not_verified');
  assert.equal((await request('daily_status',{studentCode,sessionId})).status,'in_progress');
 });
 const assets=new Map();
 for(const [file,type] of [['index.html','text/html'],['app.js','text/javascript'],['style.css','text/css']])assets.set('/'+file,[type,await readFile(new URL('../student/'+file,import.meta.url))]);
 const json=(path,data)=>assets.set(path,['application/json',JSON.stringify(data)]);
 json('/backend.json',{projectUrl:'https://fixture.supabase.co',publishableKey:'sb_publishable_fixture'});
 json('/lessons/index.json',{files:['course.json']});
 json('/lessons/course.json',{...course,schema:'vocab-research-1',availableLanguages:['vi','en'],clozeGrading:'server'});
 const server=createServer((req,res)=>{const asset=assets.get(new URL(req.url,'http://localhost').pathname);if(!asset){res.writeHead(404).end();return;}res.writeHead(200,{'Content-Type':asset[0]+'; charset=utf-8'}).end(asset[1]);});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const { chromium }=await import('playwright-core');
 const browser=await chromium.launch({executablePath:process.env.VOCAB_E2E_CHROME,headless:true,args:['--no-sandbox']});
 t.after(async()=>{await browser.close();await new Promise(r=>{server.close(r);server.closeAllConnections()})});
 const context=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
 await context.route('https://fixture.supabase.co/rest/v1/rpc/vocab_request',async r=>r.fulfill({json:await rpc(r.request().postDataJSON().packet)}));
 // Mock speech output to test interface without claiming audible hardware output.
 await context.addInitScript(()=>{window.__spoken=[];Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{lang:'zh-TW'}],cancel(){},speak(u){window.__spoken.push(u.text)}}});window.SpeechSynthesisUtterance=class{constructor(text){this.text=text}};});
 const page=await context.newPage();
 const url='http://127.0.0.1:'+server.address().port+'/index.html';
 const start=async()=>{await page.goto(url);await page.locator('#course option').waitFor({state:'attached'});assert.equal(await page.locator('#language').inputValue(),'vi');assert.equal(await page.locator('#language option').count(),2);await page.fill('#student',code);await page.fill('#pin',pin);await page.click('#start');};
 await t.test('flashcard both directions, audio-only prompt, wrong match and resume',async()=>{
  await start();await page.locator('#flip').waitFor();await page.click('#flip');assert.match(await page.locator('#flip').innerText(),/thứ nhất/);await page.click('#flip');await page.click('#audio');await page.click('#next');await page.click('#next');
  assert.match(await page.locator('#stepLabel').innerText(),/聽音/);
  assert.equal(await page.locator('[data-left]').count(),2);assert.match(await page.locator('[data-left]').first().innerText(),/^🔊 語音/);assert.ok(!(await page.locator('[data-left]').allTextContents()).join('').includes('甲'));
  await page.locator('[data-left]').first().click();const spoken=await page.evaluate(()=>window.__spoken.at(-1));
  await page.getByRole('button',{name:spoken==='甲'?'乙':'甲',exact:true}).click();assert.match(await page.locator('#matchFeedback').innerText(),/錯誤/);
  await page.locator('[data-left]').first().click();await page.getByRole('button',{name:spoken,exact:true}).click();
  await start();await page.locator('[data-left]').waitFor();assert.equal(await page.locator('[data-left]').count(),1);assert.match(await page.locator('#matchStatus').innerText(),/1／2/);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await page.locator('[data-left]').click();const second=await page.evaluate(()=>window.__spoken.at(-1));await page.getByRole('button',{name:second,exact:true}).click();await page.click('#nextGroup');
 });
 await t.test('meaning prompt is Vietnamese; both matching types and final cloze saved',async()=>{
  for(const [meaning,word] of [['thứ nhất','甲'],['thứ hai','乙']]){await page.getByRole('button',{name:meaning,exact:true}).click();await page.getByRole('button',{name:word,exact:true}).click();}
  await page.click('#nextGroup');await page.locator('[data-fill="W1"]').fill('甲');await page.locator('[data-fill="W2"]').fill('乙');await page.click('#submitCloze');
  await page.waitForFunction(()=>document.querySelector('#sync').textContent.includes('已確認'),null,{timeout:25000});
  assert.equal((await request('daily_status')).status,'completed');
  const data=(await db.query("select vocab_teacher.research('https://issuer.test','teacher-A',$1) x",[{from:day,to:day,student:code}])).rows[0].x;
  const events=data.events;
  assert.deepEqual(events.filter(e=>e.action==='card_flip').map(e=>e.face),['back','front']);
  assert.ok(events.some(e=>e.action==='card_next'&&Number(e.card_elapsed_ms)>=0));
  for(const q of ['audio_match','meaning_match','context_cloze'])assert.equal(events.filter(e=>e.question_type===q&&e.correct_server).length,2);
  assert.equal(events.filter(e=>e.question_type==='audio_match'&&e.correct_server===false).length,1);
 });
});
