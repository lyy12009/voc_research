import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
from sandbox_store import Store, initial, publish, start, answer


class DemoTests(unittest.TestCase):
    def test_daily(self):
        data = initial()
        run = start(data, '2026-12-25')
        rows = [row[:] for row in data['words']]
        rows[0][4] = '早飯'
        publish(data, rows)
        self.assertIs(start(data, '2026-12-25'), run)
        self.assertEqual(run['version'], 1)
        second = start(data, '2026-12-26')
        for entry in ['', '', '', '早餐', '公車', '鉛筆', '早餐', '公車', '鉛筆', '錯', '早飯', '公車', '鉛筆']:
            answer(second, entry)
        self.assertTrue(second['events'][6]['首次'])
        self.assertFalse(second['events'][7]['首次'])
        self.assertFalse(second['events'][7]['原目標'])
        self.assertEqual(second['events'][7]['原始作答'], '早飯')
        with self.assertRaises(ValueError):
            answer(second, '鉛筆')

    def test_editor(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, VOCAB_SANDBOX_TEST_DB=str(Path(tmp)/'db')):
            app = AppTest.from_file(str(Path.cwd() / 'sandbox_app.py'))
            app.secrets['demo'] = dict(teacher='teacher', teacher_password='sample',
                                       student='student', student_password='sample2')
            app.run()
            app.text_input[0].set_value('teacher')
            app.text_input[1].set_value('invalid')
            app.button[0].click().run()
            self.assertTrue(app.error)
            app.text_input[0].set_value('teacher')
            app.text_input[1].set_value('sample')
            app.button[0].click().run()
            app.text_input(key='draft-B1L1-1-0-4').set_value('早飯')
            next(b for b in app.button if b.label=='發布測試教材').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(Store(os.environ['VOCAB_SANDBOX_TEST_DB']).read()[1]['words'][0][4], '早飯')

class VoiceTests(unittest.TestCase):
    def test_new_word_stored_once(self):
        from demo_voice import prepare, clip
        data = {}
        with patch('gtts.gTTS') as speech:
            speech.return_value.stream.return_value = [b'ID3sample']
            prepare(data, [['測試']])
            prepare(data, [['測試']])
            self.assertEqual(clip(data, '測試'), b'ID3sample')
            speech.assert_called_once_with('測試', lang='zh-TW', timeout=8)

    def test_no_device_fallback(self):
        from demo_voice import prepare
        with patch('gtts.gTTS', side_effect=OSError):
            with self.assertRaises(ValueError):
                prepare({}, [['測試']])

class PinyinDemoTests(unittest.TestCase):
    def test_context(self):
        from demo_pinyin import suggest, blank, alternatives
        self.assertIn('hàn', alternatives('和', [])[0])
        self.assertIn('yuè', alternatives('音樂', [])[1])
        self.assertEqual(suggest('垃圾', '這是垃圾。', [])[0], 'lè sè')
        self.assertEqual(suggest('行', '我在銀行工作。', ['xíng','háng']),
                         ('háng', 'wǒ zài yín háng gōng zuò。'))
        self.assertEqual(blank('銀行','我在銀行工作。'),'我在＿＿工作。')
        with self.assertRaises(ValueError):
            blank('銀行','我們去商店。')

    def test_extra(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, VOCAB_SANDBOX_TEST_DB=str(Path(tmp)/'db')), patch('demo_translate.translate', side_effect=['bank','ngân hàng']), patch('demo_pinyin.lookup', return_value=['yín háng']), patch('demo_voice.clip', return_value=b'ID3sample'):
            app = AppTest.from_file(str(Path.cwd() / 'sandbox_app.py'))
            app.secrets['demo'] = dict(teacher='teacher', teacher_password='sample',
                                       student='student', student_password='sample2')
            app.session_state['role']='teacher'
            app.run()
            def click(label):
                next(b for b in app.button if b.label==label).click().run()
                self.assertFalse(app.exception)
            click('＋ 新增補充生詞')
            def field(i):
                return app.text_input(key='draft-B1L1-1-3-'+str(i))
            field(0).set_value('銀行').run()
            field(3).set_value('我在銀行工作。').run()
            self.assertEqual(field(1).value,'yín háng')
            self.assertEqual(field(6).value,'wǒ zài yín háng gōng zuò。')
            click('xíng')
            self.assertEqual(field(6).value, 'wǒ zài yín xíng gōng zuò。')
            click('háng')
            self.assertEqual(field(1).value, 'yín háng')
            field(1).set_value('yínháng').run()
            field(3).set_value('他在銀行工作。').run()
            self.assertEqual(field(6).value,'tā zài yínháng gōng zuò。')
            self.assertEqual(field(2).value,'bank')
            self.assertEqual(field(5).value,'ngân hàng')
            field(2).set_value('bank office')
            field(5).set_value('ngân hàng')
            click('發布測試教材')
            self.assertEqual(app.text_input(key='draft-B1L1-2-3-1').value,'yínháng')
            row=Store(os.environ['VOCAB_SANDBOX_TEST_DB']).read()[1]['words'][3]
            self.assertEqual(row[2], 'bank office')
            self.assertEqual(row[3],'他在＿＿工作。')
            self.assertEqual(row[6],'tā zài yínháng gōng zuò。')

class TranslationTests(unittest.TestCase):
    def test_retry_keeps_previous_result_for_same_word_only(self):
        from demo_translate import suggestions, fill_translation
        state = {}
        with patch('demo_translate.translate', side_effect=['bank', 'ngân hàng', '', '', '', '']):
            self.assertEqual(suggestions(state, 'a', '銀行', False), {})
            first = suggestions(state, 'a', '銀行', True)
            self.assertEqual(suggestions(state, 'a', '銀行', True, True), first)
            self.assertEqual(suggestions(state, 'a', '郵局', True)[2], '')
        fill_translation(state, 'en', '', 'bank')
        state['en'] = 'a bank'
        fill_translation(state, 'en', '', 'financial institution')
        self.assertEqual(state['en'], 'a bank')

class LessonTests(unittest.TestCase):
    def test_lesson_drafts_publishing_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, VOCAB_SANDBOX_TEST_DB=str(Path(tmp)/'db')), patch('demo_pinyin.lookup',return_value=[]), patch('demo_translate.translate',return_value=''):
            app = AppTest.from_file(str(Path.cwd() / 'sandbox_app.py'))
            app.secrets['demo'] = dict(teacher='teacher', teacher_password='sample',
                                       student='student', student_password='sample2')
            app.session_state['role'] = 'teacher'
            app.run()
            def click(label):
                next(b for b in app.button if b.label == label).click().run()
                self.assertFalse(app.exception)
            add = '＋ 新增補充生詞'
            self.assertEqual(app.button[-1].label, add)
            click(add)
            app.text_input(key='draft-B1L1-1-3-0').set_value('銀行').run()
            click(add)
            self.assertEqual(app.button[-1].label, add)
            self.assertEqual(app.text_input(key='draft-B1L1-1-4-0').value, '')
            app.selectbox[1].select('第 2 課　買水果').run()
            self.assertEqual(app.multiselect[0].value, ['蘋果','香蕉','西瓜'])
            app.multiselect[0].unselect('香蕉').run()
            app.selectbox[0].select('第 2 冊').run()
            self.assertEqual(app.multiselect[0].value, ['捷運','車站','地圖'])
            app.selectbox[0].select('第 1 冊').run()
            app.selectbox[1].select('第 2 課　買水果').run()
            self.assertEqual(app.multiselect[0].value, ['蘋果','西瓜'])
            click('發布測試教材')
            app.selectbox[1].select('第 1 課　日常生活').run()
            self.assertEqual(app.text_input(key='draft-B1L1-1-3-0').value, '銀行')
            state=Store(os.environ['VOCAB_SANDBOX_TEST_DB']).read()[1]
            self.assertEqual([w[0] for w in state['courses']['B1L2']['words']], ['蘋果','西瓜'])
            self.assertEqual(len(state['words']), 3)
            app.session_state['role']='student'
            app.run()
            click('開始練習')
            click('下一張')
            app.selectbox[1].select('第 2 課　買水果').run()
            click('開始練習')
            self.assertEqual(app.text[0].value, '蘋果')
            app.selectbox[1].select('第 1 課　日常生活').run()
            self.assertEqual(app.text[0].value, '公車')
