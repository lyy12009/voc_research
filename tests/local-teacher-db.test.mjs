import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { fixture, teacher, words } from './fixture.mjs';
let db, token, initial;
const iss='https://accounts.google.com', admin='11111111111', other='22222222222';
const sql=(q,params)=>db.query(q,params).then(r=>r.rows[0].r);
const accounts=(op,packet={},sub=admin)=>sql('select vocab_teacher.manage_accounts($1,$2,$3,$4) r',[iss,sub,op,packet]);
const manage=(op,packet={},sub=admin)=>sql('select vocab_teacher.local_teacher_admin($1,$2,$3,$4) r',[iss,sub,op,packet]);
const auth=(op,p={},username='teacher01')=>sql('select vocab_teacher.local_teacher_auth($1,$2,$3) r',[username,op,p]);
const request=(op,p={},t=token)=>sql('select vocab_teacher.local_teacher_request($1,$2,$3) r',[t,op,p]);
const pw='SyntheticNewPass12';
const doc={id:'synthetic-local',version:'v1',title:'合成',words};
const query={date_from:'2026-12-20',date_to:'2026-12-21'};
before(async()=>{
 db=await fixture();
 for(const sub of [admin,other]){
   await db.query('insert into vocab_teacher.identities values ($1,$2,true)',[iss,sub]);
   await db.query('insert into vocab_teacher.account_operators values ($1,$2)',[iss,sub]);
 }
 await accounts('import_students',{students:[
  {class_name:'Q',student_code:'synthetic-q',password:'fixture-old1'},
  {class_name:'A',student_code:'synthetic-a',password:'fixture-old2'},
  {class_name:'C',student_code:'synthetic-c',password:'fixture-old3'}]});
 await accounts('import_students',{students:[{class_name:'Q',student_code:'synthetic-other',password:'fixture-old4'}]},other);
 await db.query('select vocab_private.register_course($1)',[doc]);
 for(const s of ['q','a','c','other']){
  await db.query("insert into vocab_private.daily(student_code,course_id,practice_date,course_version,session_id) values($1,'synthetic-local','2026-12-21','v1',$2)",['synthetic-'+s,'session-'+s]);
  await db.query("insert into vocab_private.events(event_id,session_id,correct_server,payload) values($1,$2,false,$3)",['event-'+s,'session-'+s,{action:'answer',wordId:'W1',selected:'錯誤'}]);
 }
});
after(async()=>{await db?.close()});
test('admin creates directly usable accounts with private initial passwords and only owned classes',async()=>{
 assert.deepEqual((await manage('list')).classes,['A','C','Q']);
 await assert.rejects(manage('create',{usernames:['teacher05'],classes:['outside']}),/invalid_teacher_class/);
 const created=await manage('create',{usernames:['teacher01','teacher02','teacher03','teacher04'],classes:['Q','A']});
 assert.equal(created.created,4);
 initial=Object.fromEntries(created.accounts.map(a=>[a.username,a.initial_password]));
 assert.equal(new Set(Object.values(initial)).size,4);
 for(const p of Object.values(initial)) assert.match(p,/^Vt9-[0-9a-f]{24}$/);
 await assert.rejects(manage('create',{usernames:['teacher05','teacher01'],classes:['Q']}),/teacher_account_exists/);
 const t=(await manage('list')).teachers;
 assert.equal(t.length,4);
 for(const row of t){assert.equal(row.enabled,true);assert.equal(row.needs_activation,true);assert.deepEqual(row.classes,['A','Q']);assert.equal(row.initial_password,undefined)}
 assert.equal((await manage('list',{},other)).teachers.length,0);
 await assert.rejects(manage('reset_password',{username:'teacher01'},other),/teacher_denied/);
 assert.equal((await auth('login',{password:'teacher01'})).ok,false);
});
test('temporary password prompts self-service change without codes; no teacher access before change',async()=>{
 const pending=await auth('login',{password:initial.teacher01});
 assert.equal(pending.error,'password_change_required');
 assert.equal(pending.token,undefined);
 assert.equal((await auth('change_password',{password:'wronginitial',new_password:pw})).ok,false);
 assert.equal((await auth('change_password',{password:initial.teacher01,new_password:'short'})).error,'invalid_new_password');
 assert.equal((await auth('activate',{password:initial.teacher01,new_password:pw})).ok,false);
 token=(await auth('change_password',{password:initial.teacher01,new_password:pw})).token;
 assert.match(token,/^[0-9a-f]{64}$/);
 assert.equal((await auth('login',{password:initial.teacher01})).ok,false);
 assert.deepEqual(await request('authorize'),{username:'teacher01',classes:['A','Q']});
 await assert.rejects(request('authorize',{},'0'.repeat(64)),/teacher_denied/);
});
test('class scope and owner scope enforced; no records from other classes or owners',async()=>{
 const result=await request('practice',query);
 assert.deepEqual(result.sessions.map(x=>x.student_code).sort(),['synthetic-a','synthetic-q']);
 assert.equal(result.sessions[0].incorrect_answers,1);
 assert.equal((await request('practice',{...query,class_name:'A'})).sessions.length,1);
 assert.equal((await request('practice',{...query,student_code:'synthetic-c'})).sessions.length,0);
 await assert.rejects(request('practice',{...query,class_name:'C'}),/teacher_denied/);
 await assert.rejects(request('practice',{date_from:'2026-01-01',date_to:'2026-12-21'}),/invalid_teacher_date/);
 assert.equal((await request('answers',{session_id:'session-a'}))[0].word_id,'W1');
 await assert.rejects(request('answers',{session_id:'session-other'}),/teacher_denied/);
 for(const op of ['student','research','delayed','versions','visibility','can_manage_version','manage_accounts'])
  await assert.rejects(request(op),/teacher_denied/);
 await assert.rejects(request('save',{kind:'book'}),/teacher_denied/);
});
test('allowed operations use shared administrator workspace',async()=>{
 assert.deepEqual(await request('list',{kind:'book'}),[]);
 assert.deepEqual(await request('draft_catalog'),[]);
 assert.equal(await request('four_stage_ready'),true);
 await request('save',{kind:'draft',name:'synthetic-draft',document:{meta:{title:'合成'}},expected:0});
 assert.equal((await request('draft_catalog'))[0].name,'synthetic-draft');
 assert.equal((await request('read',{kind:'draft',name:'synthetic-draft'})).document.meta.title,'合成');
 await request('course',{document:{...doc,id:'synthetic-published'},manifest:{fixture:true}});
 assert.equal((await db.query("select count(*)::int n from vocab_teacher.resources where kind='course' and issuer=$1 and subject=$2",[iss,admin])).rows[0].n,1);
});
test('anonymous cannot call teacher RPCs; administrator disable revokes sessions',async()=>{
 await db.exec('set role anon');
 try{
  await assert.rejects(request('authorize'),/permission denied/i);
  await assert.rejects(auth('login',{password:pw}),/permission denied/i);
  await assert.rejects(manage('list'),/permission denied/i);
  await assert.rejects(db.query('select * from vocab_teacher.local_teacher_credentials'),/permission denied/i);
 }finally{await db.exec('reset role')}
 await manage('disable',{username:'teacher01'});
 await assert.rejects(request('authorize'),/teacher_denied/);
 assert.equal((await auth('login',{password:pw})).ok,false);
});
test('rate limit protects first-login change; reset revokes sessions and gives private temporary password',async()=>{
 for(let i=0;i<5;i++) assert.equal((await auth('login',{password:'badpassword'},'teacher02')).ok,false);
 assert.equal((await auth('login',{password:initial.teacher02},'teacher02')).error,'try_later');
 await db.query("update vocab_teacher.local_teacher_credentials set blocked_until=now()-interval '1 second' where username='teacher02'");
 const oldToken=(await auth('change_password',{password:initial.teacher02,new_password:pw},'teacher02')).token;
 assert.match(oldToken,/^[0-9a-f]{64}$/);
 const reset=await manage('reset_password',{username:'teacher02'});
 assert.notEqual(reset.initial_password,initial.teacher02);
 await assert.rejects(request('authorize',{},oldToken),/teacher_denied/);
 assert.equal((await auth('login',{password:pw},'teacher02')).ok,false);
 assert.equal((await auth('login',{password:reset.initial_password},'teacher02')).error,'password_change_required');
 const newToken=(await auth('change_password',{password:reset.initial_password,new_password:'SyntheticOtherPass13'},'teacher02')).token;
 assert.match(newToken,/^[0-9a-f]{64}$/);
});
