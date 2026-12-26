import {chromium} from 'playwright-core';
import {spawn,execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {setTimeout as delay} from 'node:timers/promises';

test('two browsers share a sandbox lesson and can reset today',async t=>{
  const env={...process.env};
  if(process.argv[2]!=='--cloud') env.VOCAB_SANDBOX_TEST_DB=join(tmpdir(),randomUUID()+'.sqlite');
  const cfg=JSON.parse(execFileSync('python',['-c',"import sys,json,pathlib; toml=__import__('tomllib' if sys.version_info >= (3,11) else 'toml'); d=toml.loads(pathlib.Path('.streamlit/secrets.toml').read_text(encoding='utf8'))['demo']; print(json.dumps({k:d[k] for k in ['teacher','student','teacher_password','student_password']}))"]));
  const url='http://127.0.0.1:18539';
  const server=spawn('python',['-m','streamlit','run','sandbox_app.py','--server.headless=true','--server.port=18539','--server.address=127.0.0.1'],{env,stdio:'ignore'});
  t.after(()=>server.kill());
  for(let i=0;i<40;i++){
    if(server.exitCode!==null) throw Error('server failed');
    if(await fetch(url).catch(()=>null))break;
    await delay(250);
  }
  const browser=await chromium.launch({channel:'chrome'});
  t.after(()=>browser.close());
  const click=async(p,name)=>p.getByRole('button',{name,exact:true}).click({timeout:12000});
  const show=async(p,text)=>p.getByText(text,{exact:false}).first().waitFor({timeout:12000});
  async function play(p){
    const el=p.locator('audio');
    await el.waitFor({state:'visible'});
    await el.evaluate(async a=>{
      a.muted=true;
      await a.play();
      if(!Number.isFinite(a.duration)||a.duration<=0)throw Error('no MP3 duration');
      a.pause();
    });
  }
  async function login(role){
    const p=await browser.newPage();
    await p.goto(url);
    await p.getByLabel('帳號',{exact:true}).fill(cfg[role]);
    await p.getByLabel('密碼',{exact:true}).fill(cfg[role+'_password']);
    await click(p,'登入');
    return p;
  }
  const teacher=await login('teacher');
  await show(teacher,'今天還沒有練習紀錄');
  const pick=async(p,index,label)=>{
    await p.getByRole('combobox').nth(index).click();
    await p.getByRole('option',{name:label,exact:true}).click({timeout:6000});
  };
  await pick(teacher,0,'第 2 冊');
  await show(teacher,'1　捷運');
  await pick(teacher,1,'第 2 課　週末活動');
  await show(teacher,'1　游泳');
  await pick(teacher,0,'第 1 冊');
  await show(teacher,'1　早餐');
  const add='＋ 新增補充生詞';
  for(const n of [1,2]){
    await click(teacher,add);
    await show(teacher,'補充生詞 '+n);
    const inputs=teacher.getByLabel('情境句子（可直接輸入完整句）');
    if(await inputs.count()!==n)throw Error('supplement count');
    const button=await teacher.getByRole('button',{name:add}).boundingBox();
    const last=await inputs.last().boundingBox();
    if(button.y<=last.y)throw Error('add must follow last row');
  }
  for(const n of [1,0]){
    await click(teacher,'移除最後一筆補充生詞');
    await show(teacher,'補充生詞 '+n+' 個');
  }
  if(process.argv.includes('--dictionary')){
    await click(teacher,'＋ 新增補充生詞');
    await show(teacher,'移除最後一筆補充生詞');
    const word=teacher.getByLabel('生詞',{exact:true}).last();
    await word.fill('銀行',{timeout:2500});
    await word.press('Tab');
    await show(teacher,'萌典讀音：yín háng');
    const sentence=teacher.getByLabel('情境句子（可直接輸入完整句）');
    await sentence.fill('我在銀行工作。');
    await sentence.press('Tab');
    await show(teacher,'我在＿＿工作。');
    for(const [label,expected] of [['英文','bank'],['越南語','ngân hàng']]){
      const input=teacher.getByLabel(label,{exact:true}).last();
      let actual='';
      for(let i=0;i<50&&!actual;i++){
        actual=await input.inputValue();
        if(!actual)await delay(150);
      }
      if(actual.toLowerCase()!==expected)throw Error('missing '+label);
    }
    if(await teacher.getByLabel('整句漢語拼音').inputValue()!=='wǒ zài yín háng gōng zuò。')throw Error('sentence pinyin');
    await teacher.getByText('選擇破音字讀音',{exact:true}).click();
  await click(teacher,'xíng');
  await teacher.locator('input').and(teacher.getByLabel('整句漢語拼音')).evaluate(el=>new Promise((ok,fail)=>{let i=0;const timer=setInterval(()=>{if(el.value==='wǒ zài yín xíng gōng zuò。'){clearInterval(timer);ok()}else if(++i>80){clearInterval(timer);fail(Error('selection'))}},100)}));

    await click(teacher,'移除最後一筆補充生詞');
  }
  let p=await login('student');
  await click(p,'開始練習');
  for(const [word,next] of [['早餐','下一張'],['公車','下一張'],['鉛筆','開始配對']]){
    await show(p,word);
    await play(p);
    await click(p,next);
  }
  for(const stage of ['語音配對','母語配對']){
    for(const [i,word] of ['早餐','公車','鉛筆'].entries()){
      await show(p,stage+'　'+(i+1)+' /');
      if(stage==='語音配對')await play(p);
      if(stage==='母語配對'&&i===0){
        await click(p,'保留進度並結束');
        await show(p,'登入');
        p=await login('student');
        await show(p,'母語配對　1 /');
      }
      await click(p,word);
      if(stage==='母語配對'){
        await show(p,'答對了！');
        await play(p);
        await click(p,'下一題');
      }
    }
  }
  for(const [prompt,word] of [['七點','錯'],['七點','早餐'],['去學校','公車'],['寫字','鉛筆']]){
    await show(p,prompt);
    await p.getByLabel('填入生詞').fill(word);
    await click(p,'送出');
    if(word==='錯')await show(p,'再試一次');
  }
  await show(p,'今天已完成');
  await click(p,'結束');
  await show(p,'登入');
  await show(await login('student'),'今天已完成');
  await click(teacher,'重新整理');
  await show(teacher,'錯誤 1 次');
  await click(teacher,'重設今日測試練習');
  await show(teacher,'已重設今日練習');
});
