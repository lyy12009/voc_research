"""Standalone test app. Never import the teacher administration entry point."""
import hmac
import os
from demo_pinyin import blank, lookup, suggest, alternatives, select_reading
from spacing_metrics import cross_day_first
from demo_translate import suggestions, fill_translation
from demo_catalog import CATALOG, lesson_data
from demo_voice import clip, prepare
import streamlit as st
from sandbox_store import Store, Cloud, answer, publish, start, today

st.set_page_config(page_title='華語練習室｜測試模式', page_icon='📚')
st.caption('VOCAB RESEARCH　/　雲端測試模式')
st.title('華語練習室')
st.info('共用測試區 • 僅限模擬資料，請勿輸入個資或正式教材。')
s = st.session_state
cfg = st.secrets['demo']
if 'role' not in s:
    with st.form('login', clear_on_submit=True):
        name = st.text_input('帳號', max_chars=32)
        password = st.text_input('密碼', type='password', max_chars=64)
        if st.form_submit_button('登入', type='primary'):
            for role in ('teacher', 'student'):
                if name and name == cfg[role] and hmac.compare_digest(
                        password.encode(), cfg[role + '_password'].encode()):
                    s.role = role
                    st.rerun()
            st.error('帳號或密碼錯誤')
    st.stop()

if st.button('登出'):
    s.clear()
    st.rerun()

local = os.getenv('VOCAB_SANDBOX_TEST_DB')
store = Store(local) if local else Cloud(cfg)
stamp = today()
try:
    revision, workspace = store.read()
except RuntimeError:
    st.error('測試服務暫時無法連線，請稍後重新整理。')
    st.stop()


def commit(expected, message=''):
    try:
        if today() != stamp or not store.save(expected, workspace):
            message = '資料已更新，請確認最新進度。'
    except RuntimeError:
        message = '未收到儲存確認，請重新整理查看最新進度。'
    s.notice = message
    st.rerun()


st.caption('模擬教材 • 依冊課分開保存練習進度')
left, right = st.columns(2)
book = left.selectbox('冊別', list(CATALOG))
lesson = right.selectbox('課次', list(CATALOG[book]), key='lesson-'+book)
course, data = lesson_data(workspace, book, lesson)
run = data['days'].get(stamp)
st.caption(f'臺灣日期　{stamp}　·　{book}　{lesson}')
if s.get('notice'):
    st.info(s.pop('notice'))

if s.role == 'teacher':
    st.subheader('教師 • 練習紀錄')
    st.button('重新整理')
    for date, record in sorted(data['days'].items(), reverse=True):
        logs = record['events']
        done = record['step'] == len(record['words']) * 4
        st.text(f"{date}  {cfg['student']}  v{record['version']}  "
                f"{'已完成' if done else '進行中'}  錯誤 {sum(not x['正確'] for x in logs)} 次")
        if logs:
            st.dataframe(logs, hide_index=True)
    history = {}
    for date, record in data['days'].items():
        for event in record['events']:
            if event['活動'] == '填空':
                history.setdefault(event['生詞'], []).append(dict(
                    practice_date=date, session_id=date, first_attempt=event['首次'],
                    correct_server=event['正確']))
    if history:
        st.write('跨日填空 • 首次作答')
        for term, events in history.items():
            metrics = cross_day_first(events)
            st.text(f"{term}　最近連續首次答對 {metrics['prior_latest_first_streak']} 天")
    if not run:
        st.caption('今天還沒有練習紀錄。')
    elif st.button('重設今日測試練習', key='reset'+course+revision):
        del data['days'][stamp]
        commit(revision, '已重設今日練習，學生可重新開始。')
    st.subheader('編輯測試教材')
    st.caption('發布時只將缺少音檔的生詞傳給 Google 翻譯生成中文語音，請勿填入個資。')
    st.caption('每題保留一處 ＿＿，備選答案以逗號分隔。已開始的練習沿用原版本。')
    translate_on = st.toggle('自動查詢英文與越南語', value=True)
    st.caption('新增或更換生詞時只將詞語傳給 Google 翻譯。候選詞義請依語境確認，可直接修改。')
    online = st.toggle('用萌典核對補充生詞', value=True)
    st.caption('開啟時僅送出生詞。整句拼音由本程式產生。請核對多音字及輕聲。')
    version = f"{course}-{data['version']}"
    bank = data.get('bank', data['words'][:len(CATALOG[book][lesson])])
    base = len(bank)
    selected = data.get('selected', list(range(base)))
    supplements = data['words'][len(selected):]
    # Streamlit removes inactive widget values. Keep each lesson's edits until logout.
    for key in list(s):
        parts = key.split('-')
        if key.startswith('draft-') and (key.endswith('-selected') or
                                         (len(parts) == 5 and parts[-1].isdigit())):
            s[key] = s[key]
    selection_key = f'draft-{version}-selected'
    if selection_key not in s:
        s[selection_key] = [bank[j][0] for j in selected]
    chosen = st.multiselect('本課生詞', [r[0] for r in bank], key=selection_key)
    count_key = f'extra-{version}'
    if count_key not in s:
        s[count_key] = len(supplements)
    st.caption(f'已選課內生詞 {len(chosen)} 個，補充生詞 {s[count_key]} 個')
    rows = []
    edited = list(bank)
    included = []
    for i in range(base + s[count_key]):
        extra = i >= base
        if not extra and bank[i][0] not in chosen:
            continue
        if extra:
            row = supplements[i-base] if i-base < len(supplements) else [''] * 7
        else:
            row = bank[i]
        prefix = f'draft-{version}-{i}-'

        def field(j, label, value, limit=100):
            key = prefix + str(j)
            if key not in s:
                s[key] = value
            return st.text_input(label, max_chars=limit, key=key).strip()

        title = f'補充生詞 {i-base+1}　{row[0]}' if extra else f'{i+1}　{row[0]}'
        with st.expander(title, expanded=extra):
            word = field(0, '生詞', row[0])
            if extra:
                sentence = field(3, '情境句子（可直接輸入完整句）', row[3].replace('＿＿', row[0]))
                if online and word and s.get(prefix+'query') != word:
                    s[prefix+'readings'] = lookup(word)
                    s[prefix+'query'] = word
                options = s.get(prefix+'readings', []) if online and word else []
                if word:
                    st.caption('萌典讀音：' + '、'.join(options) if options else '使用離線拼音候選，請確認讀音。')

                def auto(j, label, initial, candidate):
                    key = prefix + str(j)
                    previous = s.get(key+'-auto', '')
                    if key not in s:
                        s[key] = initial or candidate
                    elif not s[key].strip() or s[key] == previous:
                        s[key] = candidate
                    s[key+'-auto'] = candidate
                    return field(j, label, '', 800)

                suggestion, _ = suggest(word, sentence, options)
                pin = auto(1, '拼音', row[1], suggestion)
                _, line = suggest(word, sentence, options, pin)
                roman = auto(6, '整句漢語拼音', row[6], line)
                if word:
                    choices = alternatives(word, options)
                    if len(options) > 1 or any(len(c) > 1 for c in choices):
                        with st.expander('選擇破音字讀音'):
                            st.caption('點選會更新生詞並重算整句拼音。若有手動修改，請先選音再修訂。')
                            def choose(label, value, code):
                                st.button(label, key=prefix+'choose-'+code,
                                          on_click=select_reading,
                                          args=(s, prefix, word, sentence, value))
                            if len(options) > 1:
                                for k, value in enumerate(options):
                                    choose(value, value, f'phrase-{k}')
                            units = pin.split()
                            if len(units) != len(word):
                                units = suggest(word, sentence, [])[0].split()
                            for pos, sounds in enumerate(choices):
                                if len(sounds) < 2 or len(units) != len(word):
                                    continue
                                st.text(f'第 {pos+1} 字　{word[pos]}')
                                cols = st.columns(min(len(sounds), 4))
                                for k, sound in enumerate(sounds):
                                    target = units.copy()
                                    target[pos] = sound
                                    with cols[k % len(cols)]:
                                        choose(sound, ' '.join(target), f'{pos}-{k}')
                try:
                    prompt = blank(word, sentence)
                    st.text('填空預覽　' + prompt)
                except ValueError as error:
                    prompt = ''
                    if sentence:
                        st.warning(str(error))
            else:
                pin = field(1, '拼音', row[1])
                prompt = field(3, '例句', row[3])
            retry = translate_on and bool(word) and st.button('查詢英、越翻譯', key=prefix+'retry')
            fetch = retry or word != row[0] or not row[2] or not row[5]
            options = suggestions(s, prefix, word, translate_on and fetch, retry)
            if not fetch and translate_on and s.get(prefix+'translations', {}).get('word') == word:
                options = s[prefix+'translations']
            translations = []
            for j, label in ((2, '英文'), (5, '越南語')):
                key = prefix + str(j)
                if options:
                    candidate = options[j]
                    if word != row[0] and s.get(key) == row[j]:
                        s[key] = ''
                    fill_translation(s, key, row[j] if word == row[0] else '', candidate)
                    if not candidate:
                        st.caption(label + '暫時查不到，請重查或手動輸入。')
                    elif s[key] != candidate and st.button('採用' + label + '：' + candidate, key=key+'-use'):
                        s[key] = candidate
                translations.append(field(j, label, row[j]))
            en, vi = translations
            aliases = field(4, '其他可接受答案', row[4])
            if not extra:
                included.append(i)
                edited[i] = [word, pin, en, prompt, aliases, vi]
            rows.append([word, pin, en, prompt, aliases, vi] + ([roman] if extra else []))
    if s[count_key] and st.button('移除最後一筆補充生詞'):
        s[count_key] -= 1
        removed = f'draft-{version}-{base+s[count_key]}-'
        for key in list(s):
            if key.startswith(removed):
                del s[key]
        st.rerun()

    def add_word():
        s[count_key] += 1

    if st.button('發布測試教材', type='primary'):
        try:
            if len(rows) < 2:
                raise ValueError('配對活動至少需要兩個生詞，請再選詞或新增補充生詞。')
            if len({r[0] for r in edited}) != base:
                raise ValueError('課內生詞重複，請確認未勾選的詞。')
            publish(data, rows)
            data.update(bank=edited, selected=included)
            prepare(data, rows)
        except ValueError as exc:
            st.error(str(exc))
        else:
            commit(revision, '測試教材已更新。')
    st.button('＋ 新增補充生詞', on_click=add_word, use_container_width=True)
    st.stop()

st.subheader('學生 • 每日練習')
if not data['version']:
    st.info('本課尚未發布，請選擇其他課次。')
    st.stop()
if not run:
    if st.button('開始練習', type='primary', key='start'+course+revision):
        start(data, stamp)
        commit(revision)
    st.stop()

words = run['words']
if run['step'] < 4 * len(words):
    if st.button('保留進度並結束'):
        s.clear()
        st.rerun()
review = s.get('review')
if review and review[4] == course and review[:3] == (stamp, run['version'], run['step']):
    st.success('答對了！')
    st.text(review[3])
    st.caption('可重播中文發音，或直接前往下一題。')
    try:
        st.audio(clip(data, review[3]), format='audio/mpeg')
    except ValueError:
        st.caption('暫時無法播放，可以繼續練習。')
    if st.button('下一題', type='primary'):
        del s.review
        st.rerun()
    st.stop()
s.pop('review', None)
stage, pos = divmod(run['step'], len(words))
st.progress(run['step'] / (4 * len(words)))
if stage == 4:
    st.success('今天已完成，明天再來練習！')
    if st.button('結束', type='primary'):
        s.clear()
        st.rerun()
    st.stop()
word, pinyin, meaning, prompt, _, vi = words[pos][:6]
st.caption(f"{['字卡','語音配對','母語配對','填空'][stage]}　{pos+1} / {len(words)}　·　v{run['version']}")
raw = None
if stage in (0, 1):
    try:
        st.audio(clip(data, word), format='audio/mpeg')
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
if stage == 0:
    st.text(word)
    with st.expander('翻面看拼音與翻譯'):
        st.text(pinyin + '　·　' + vi + '　·　' + meaning)
        if len(words[pos]) > 6:
            st.text(prompt.replace('＿＿', word))
            st.text(words[pos][6])
    if st.button('下一張' if pos+1<len(words) else '開始配對', key='card'+course+revision):
        raw = ''
elif stage in (1, 2):
    st.text('播放中文後選出漢字' if stage == 1 else vi)
    if stage == 2:
        st.caption('選出相符的漢字，答對後可聽中文發音。')
    for choice in sorted(row[0] for row in words):
        if st.button(choice, key='match'+course+revision+choice):
            raw = choice
else:
    st.text(prompt)
    with st.form('answer'+course+revision, clear_on_submit=True):
        value = st.text_input('填入生詞', max_chars=100)
        if st.form_submit_button('送出') and value.strip():
            raw = value
if raw is not None:
    correct = answer(run, raw)
    if correct and stage == 2:
        s.review = (stamp, run['version'], run['step'], word, course)
    commit(revision, '' if correct else '再試一次，答對就能繼續。')
