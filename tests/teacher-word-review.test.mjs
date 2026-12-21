import assert from 'node:assert/strict';
import {after,before,test} from 'node:test';
import {fixture,words} from './fixture.mjs';
let db,token;
const iss='https://accounts.google.com',admin='11111111111',other='22222222222',username='teacher01';
const sql=(q,p)=>db.query(q,p).then(r=>r.rows[0].r);
const accounts=(p,sub=admin)=>sql('select vocab_teacher.manage_accounts($1,$2,$3,$4) r',[iss,sub,'import_students',p]);
const manage=(op,p)=>sql('select vocab_teacher.local_teacher_admin($1,$2,$3,$4) r',[iss,admin,op,p]);
const auth=(op,p)=>sql('select vocab_teacher.local_teacher_auth($1,$2,$3) r',[username,op,p]);
const review=(op,p,t=token)=>sql('select vocab_teacher.local_teacher_review($1,$2,$3) r',[t,op,p]);
const scope={class_name:'A',date_from:'2026-12-20',date_to:'2026-12-21'};
const course='synthetic-course';
before(async()=>{
  db=await fixture();
  for(const sub of [admin,other]){
    await db.query('insert into vocab_teacher.identities values ($1,$2,true)',[iss,sub]);
    await db.query('insert into vocab_teacher.account_operators values ($1,$2)',[iss,sub]);
  }
  await accounts({students:[
    {student_code:'s-one',class_name:'A',password:'fixture-old1'},
    {student_code:'s-two',class_name:'A',password:'fixture-old2'},
    {student_code:'s-absent',class_name:'A',password:'fixture-old3'},
    {student_code:'s-q',class_name:'Q',password:'fixture-old4'},
    {student_code:'s-c',class_name:'C',password:'fixture-old5'}]});
  await accounts({students:[{student_code:'s-outsider',class_name:'A',password:'fixture-other'}]},other);
  for(const id of [course,'outsider-course']) await db.query('select vocab_private.register_course($1)',[{id,version:'v1',title:'合成',words:[...words,{id:'W3',word:'丙',meanings:{vi:'c'}}]}]);
  for(const [student,day,sid,c] of [
    ['s-one','2026-12-20','one-old',course],['s-one','2026-12-21','one-new',course],
    ['s-two','2026-12-21','two-new',course],['s-q','2026-12-21','q-new',course],
    ['s-c','2026-12-21','c-new',course],['s-outsider','2026-12-21','other-new',course],
    ['s-outsider','2026-12-21','other-private','outsider-course']])
    await db.query('insert into vocab_private.daily(student_code,course_id,practice_date,course_version,session_id) values($1,$2,$3,\'v1\',$4)',[student,c,day,sid]);
  const answer = (sid,i,w,type,first,correct)=>db.query('insert into vocab_private.events(event_id,session_id,correct_server,payload) values($1,$2,$3,$4)',[
    sid+'-'+i,sid,correct,{action:'answer',wordId:w,word:'client label ignored',questionType:type,firstAttempt:first,sequence:i}]);
  await answer('one-old',1,'W1','context_cloze',true,true);
  await answer('one-new',1,'W1','context_cloze',true,false);
  await answer('one-new',2,'W1','context_cloze',false,true);
  await answer('two-new',1,'W1','context_cloze',true,true);
  await answer('one-new',3,'W1','audio_match',true,true);
  await answer('two-new',2,'W1','meaning_match',true,false);
  await answer('one-new',4,'W2','context_cloze',undefined,false);
  // Excluded: nonassigned classes, another owner, and a word not in the version.
  for(const sid of ['q-new','c-new','other-new','other-private']) await answer(sid,1,'W1','context_cloze',true,false);
  await answer('one-new',5,'NOT_A_WORD','context_cloze',true,false);
  await db.query("insert into vocab_private.events(event_id,session_id,correct_server,payload) values('flip-1','one-new',null,$1)",[{action:'card_flip',wordId:'W3'}]);
  await manage('create',{usernames:[username],classes:['A','Q']});
  const a=await manage('prepare_activation',{username});
  const p='SyntheticTeacher12';
  assert.equal((await auth('activate',{password:username,activation_code:a.activation_code,new_password:p})).ok,true);
  token=(await auth('login',{password:p})).token;
});
after(async()=>{await db?.close()});
test('course list and word summary are scoped to one granted class and owner',async()=>{
  assert.deepEqual((await review('courses',scope)).map(c=>c.course_id),[course]);
  const result=await review('summary',{...scope,course_id:course});
  assert.equal(result.class_size,3);
  assert.equal(result.session_count,3);
  assert.equal(result.words.length,3);
  assert.equal(result.truncated,false);
  const w=result.words.find(x=>x.word_id==='W1');
  assert.equal(w.word,'甲');
  assert.equal(w.assigned_students,2);
  assert.equal(w.respondents,2);
  // Earlier successful response and final retry do not mask latest first error.
  assert.equal(w.cloze_n,2);
  assert.equal(w.cloze_correct,1);
  assert.equal(w.audio_n,1);
  assert.equal(w.audio_correct,1);
  assert.equal(w.meaning_n,1);
  assert.equal(w.meaning_correct,0);
  assert.equal(w.attempts,6);
  assert.equal(w.errors,2);
  const q=(await review('summary',{...scope,class_name:'Q',course_id:course})).words.find(x=>x.word_id==='W1');
  assert.equal(q.respondents,1);assert.equal(q.cloze_correct,0);
});
test('unattempted and missing first-answer data remain distinguishable',async()=>{
  const r=await review('summary',{...scope,course_id:course});
  const b=r.words.find(x=>x.word_id==='W2'),c=r.words.find(x=>x.word_id==='W3');
  assert.equal(b.respondents,1);assert.equal(b.cloze_n,0);assert.equal(b.errors,1);
  assert.equal(c.respondents,0);assert.equal(c.attempts,0);assert.equal(c.cloze_n,0);
  assert.equal(c.assigned_students,2);
  const no=await review('summary',{...scope,course_id:'outsider-course'});
  assert.equal(no.session_count,0);assert.deepEqual(no.words,[]);
  assert.deepEqual(await review('courses',{...scope,date_from:'2026-12-19',date_to:'2026-12-19'}),[]);
});
test('cross-day evidence excludes same-day retries and breaks on missing or ambiguous firsts',async()=>{
  const id='spacing-fixture';
  await db.query('select vocab_private.register_course($1)',[{id,version:'v1',title:'合成',words:[...words,{id:'W3',word:'丙',meanings:{vi:'c'}}]}]);
  const dates=['2026-12-10','2026-12-12','2026-12-15'];
  for(const name of ['s-one','s-two']){
    for(let k=0;k<dates.length;k++){
      const sid=name+'-spacing-'+k;
      await db.query("insert into vocab_private.daily(student_code,course_id,practice_date,course_version,session_id) values($1,$2,$3,'v1',$4)",[name,id,dates[k],sid]);
      let count=0;
      const ans=(word,first,correct)=>db.query('insert into vocab_private.events(event_id,session_id,correct_server,payload) values($1,$2,$3,$4)',[
        sid+'-'+(++count),sid,correct,{action:'answer',wordId:word,questionType:'context_cloze',firstAttempt:first,sequence:count}]);
      // one has three consecutive correct dates; two is wrong at first then retries.
      await ans('W1',true,name==='s-one'||k!==2);
      if(name==='s-two'&&k===2) await ans('W1',false,true);
      // Missing middle-day explicit first prevents a three-day streak and paired eligibility.
      await ans('W2',k===1?undefined:true,true);
      if(k===2) { await ans('W3',true,true); await ans('W3',true,true); }
      else await ans('W3',true,true);
    }
  }
  const result=await review('summary',{class_name:'A',date_from:dates[0],date_to:dates[2],course_id:id});
  const a=result.words.find(x=>x.word_id==='W1'),b=result.words.find(x=>x.word_id==='W2'),c=result.words.find(x=>x.word_id==='W3');
  assert.deepEqual([a.paired_n,a.paired_correct,a.streak3_n,a.gap_n,Number(a.mean_gap_days)],[2,1,1,4,2.5]);
  assert.deepEqual(a.trend.map(x=>[x.day,x.first_n,x.first_correct]),[[dates[0],2,2],[dates[1],2,2],[dates[2],2,1]]);
  assert.deepEqual([b.paired_n,b.paired_correct,b.streak3_n],[0,0,0]);
  assert.deepEqual([c.paired_n,c.paired_correct,c.streak3_n],[0,0,0]);
  assert.equal(c.trend[2].first_n,0);
});
test('denies non-granted class, invalid date and expired or forged tokens',async()=>{
  await assert.rejects(review('summary',{...scope,class_name:'C',course_id:course}),/teacher_denied/);
  await assert.rejects(review('courses',{...scope,class_name:''}),/teacher_denied/);
  await assert.rejects(review('courses',{...scope,date_from:'2026-01-01'}),/invalid_teacher_date/);
  await assert.rejects(review('courses',scope,'0'.repeat(64)),/teacher_denied/);
  await db.exec('set role anon');
  try{await assert.rejects(review('courses',scope),/permission denied/i)}
  finally{await db.exec('reset role')}
  await manage('disable',{username});
  await assert.rejects(review('courses',scope),/teacher_denied/);
});
