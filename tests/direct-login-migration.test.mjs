import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import { fixture } from './fixture.mjs';
test('migration preserves changed credentials, student records, grants and explicit disables', async()=>{
 const db=await fixture(undefined,undefined,true);
 try{
 const iss='https://issuer.test',sub='direct-login-admin';
 await db.query('insert into vocab_teacher.identities values($1,$2,true)',[iss,sub]);
 await db.query('insert into vocab_teacher.account_operators values($1,$2)',[iss,sub]);
 const admin=(op,p)=>db.query('select vocab_teacher.local_teacher_admin($1,$2,$3,$4) r',[iss,sub,op,p]).then(x=>x.rows[0].r);
 const auth=(u,op,p)=>db.query('select vocab_teacher.local_teacher_auth($1,$2,$3) r',[u,op,p]).then(x=>x.rows[0].r);
 await db.query('select vocab_teacher.manage_accounts($1,$2,$3,$4)',[iss,sub,'import_students',{students:[{class_name:'Q',student_code:'synthetic-test',password:'studentOld123'}]}]);
 await admin('create',{usernames:['teacher01','teacher02','teacher03','teacher04'],classes:['Q']});
 await admin('disable',{username:'teacher02'});
 const act=await admin('prepare_activation',{username:'teacher03'});
 await auth('teacher03','activate',{password:'teacher03',activation_code:act.activation_code,new_password:'ExistingPass123'});
 await admin('prepare_activation',{username:'teacher04'});
 const before=(await db.query('select username,password_hash from vocab_teacher.local_teacher_credentials order by username')).rows;
 const grants=(await db.query('select * from vocab_teacher.local_teacher_class_grants order by username')).rows;
 await db.exec(await readFile(new URL('../supabase/migrations/202612300013_direct_teacher_login.sql',import.meta.url),'utf8'));
 assert.deepEqual((await db.query('select username,password_hash from vocab_teacher.local_teacher_credentials order by username')).rows,before);
 assert.deepEqual((await db.query('select * from vocab_teacher.local_teacher_class_grants order by username')).rows,grants);
 assert.equal((await auth('teacher01','login',{password:'teacher01'})).error,'password_change_required');
 assert.equal((await auth('teacher02','login',{password:'teacher02'})).error,'invalid_login');
 assert.ok((await auth('teacher03','login',{password:'ExistingPass123'})).token);
 assert.equal((await auth('teacher04','login',{password:'teacher04'})).error,'password_change_required');
 assert.ok((await auth('teacher01','change_password',{password:'teacher01',new_password:'NewSelfService123'})).token);
 assert.equal((await db.query("select count(*)::int n from vocab_private.students where code='synthetic-test'")).rows[0].n,1);
 }finally{await db.close()}
});
