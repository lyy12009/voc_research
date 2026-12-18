import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { after, before, test } from 'node:test';
import { fixture, seed, teacher, words } from './fixture.mjs';
let db, today, start, weekday;
const pin='synthetic-pin';
const offset=(day,n)=>new Date(Date.parse(day+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
const scoped=(packet,subject='teacher-A')=>db.query('select vocab_teacher.delayed($1,$2,$3) as r',['https://issuer.test',subject,packet]).then(r=>r.rows[0].r);
const packet=(operation,studentCode,courseVersion,extras={})=>({operation,protocol:'supabase-v1',requestId:randomUUID(),studentCode,pin,courseId:'IT_WEEK4',courseVersion,...extras});
const rpc=(name,args)=>db.query('select public.'+name+'($1) as r',[args]).then(r=>r.rows[0].r);
before(async()=>{
 today="2026-12-29"; // fixed Tuesday, exercises regular submission even on weekends
 db=await fixture(undefined,today);
 for(const s of ['IT_W4A','IT_W4B','IT_W4C'])await seed(db,'IT_WEEK4',s,pin);
 weekday=(new Date(today+'T00:00:00Z').getUTCDay()+6)%7;
 start=offset(today,-weekday-21);
 for(const [version,role,day] of [['v1-w4','delayed',null],['v1-today','intro',today],['v1-tomorrow','review',offset(today,1)]]){
   await teacher(db,'course',{document:{id:'IT_WEEK4',version,title:'週次合成測試',scheduleRole:role,studyWeekStart:start,practiceDate:day,words},manifest:{fixture:true}});
 }
});
after(async()=>await db?.close());
test('scheduled practice is restricted to the actual Taiwan date; delayed and legacy versions cannot start',async()=>{
 for(const ver of ['v1-w4','v1-tomorrow','v1']){
  const r=await rpc('vocab_request',packet('daily_start','IT_W4A',ver,{practiceDate:today,sessionId:randomUUID()}));
  assert.equal(r.error,'practice_not_scheduled_today');
 }
 const r=await rpc('vocab_request',packet('daily_start','IT_W4A','v1-today',{practiceDate:today,sessionId:randomUUID()}));
 assert.equal(r.status,'in_progress');
});
test('teacher schedules a single weekday in week 4 for the whole authorized group; wrong week and scope rejected',async()=>{
 const chosen=offset(start,21+Math.min(weekday,4));
 const base={operation:'assign_week4',students:['IT_W4A','IT_W4B'],course:'IT_WEEK4',version:'v1-w4',end_date:offset(start,4),regular_test_date:chosen};
 await assert.rejects(scoped({...base,regular_test_date:offset(start,14)}),/invalid_delayed_date/);
 await assert.rejects(scoped({...base,version:'v1-today'}),/invalid_delayed_version/);
 await assert.rejects(scoped(base,'teacher-B'),/teacher_denied/);
 await assert.rejects(scoped({...base,students:['IT_W4A','NOT_AUTHORIZED']}),/teacher_denied/);
 assert.equal((await scoped({operation:'read'})).tests.length,0);
 assert.equal(await scoped(base),true);
 assert.equal(await scoped(base),true);
 const view=await scoped({operation:'read'});
 assert.equal(view.tests.length,2);
 assert.ok(view.tests.every(t=>t.regular_test_date===chosen));
 const r=await rpc('vocab_delayed',packet('delayed_status','IT_W4A','v1-w4'));
 assert.equal(r.opens,chosen);assert.equal(r.closes,chosen);
 assert.equal(r.status,'open');
 {
   const first=await rpc('vocab_delayed',packet('delayed_submit','IT_W4A','v1-w4',{answers:{W1:'甲',W2:''}}));
   assert.equal(first.status,'submitted');assert.equal(Object.hasOwn(first,'grades'),false);
   const twice=await rpc('vocab_delayed',packet('delayed_submit','IT_W4A','v1-w4',{answers:{W1:'乙',W2:'乙'}}));
   assert.equal(twice.status,'submitted');
   const saved=await scoped({operation:'read',student:'IT_W4A'});
   assert.equal(saved.tests[0].is_makeup,false);
   assert.equal(saved.answers.find(a=>a.word_id==='W1').actual_answer,'甲');
 }
});
