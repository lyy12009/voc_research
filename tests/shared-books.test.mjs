import {test} from 'node:test';
import assert from 'node:assert/strict';
import {fixture,teacher} from './fixture.mjs';

test('shared catalog is read-only across identities and preserves private drafts',async t=>{
 const db=await fixture();
 t.after(()=>db.close());
 const book={kind:'book',name:'Shared'};
 const draft={kind:'draft',name:'Shared'};
 const document=Array.from({length:57},(_,i)=>({lesson:i+1}));
 await db.query("insert into vocab_teacher.shared_books values ('Shared',1,$1)",[JSON.stringify(document)]);
 await db.exec('set role vocab_teacher_runtime');
 await assert.rejects(db.query('select * from vocab_teacher.shared_books'),/permission denied/);
 for(const op of ['list','read','save'])
   await assert.rejects(teacher(db,op,book,'unknown'),/teacher_denied/);
 await teacher(db,'save',{...book,name:'Private',document:[],expected:0});
 await teacher(db,'save',{...draft,document:{a:1},expected:0});
 assert.deepEqual(await teacher(db,'list',book),['Shared','Private']);
 assert.deepEqual(await teacher(db,'list',book,'teacher-B'),['Shared']);
 assert.equal((await teacher(db,'read',draft,'teacher-B')).document,null);
 for(const sub of ['teacher-A','teacher-B']){
   await assert.rejects(teacher(db,'save',{...book,expected:0,document:[]},sub),/shared_book_read_only/);
   assert.deepEqual(await teacher(db,'read',book,sub),{document,revision:1});
 }
});
