from pathlib import Path
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from cloud_teacher import PublicationConflict, principal, read_import, validated_publication, verify_pooler


def find(elements, label):
    return next(element for element in elements if element.label == label)


class MemoryStore:
    def __init__(self):
        self.docs = {}
        self.registrations = []
        self.permitted = True

    identity = ("https://issuer.test", "s")

    def drafts(self):
        return [{"name":name,"title":record["document"].get("meta",{}).get("title",""),
                 "saved_date":"2026-12-20"} for (kind,name),record in self.docs.items() if kind=="draft"]

    def four_stage_ready(self): return True

    def call(self, action, payload=None):
        if not self.permitted:
            raise PermissionError("此帳號沒有教師權限")
        if action == "authorize":
            return True
        if action == "list":
            return [name for kind, name in self.docs if kind == payload["kind"]]
        if action in ("read", "save"):
            key = payload["kind"], payload["name"]
            if action == "save":
                previous = self.docs.get(key, {"revision": 0})
                self.docs[key] = {"revision": previous["revision"] + 1, "document": payload["document"]}
                return self.docs[key]["revision"]
            return self.docs[key]
        if action == "versions":
            return [{"id":"IT_fixture","version":"v1"}]
        if action == "practice":
            return [{"session_id":"fixture-session","incorrect_answers":1}]
        if action == "answers":
            return [{"selected":"錯誤","correct_server":False}]
        self.registrations.append((action, payload))
        return True


class TeacherTests(unittest.TestCase):
    def app(self):
        return AppTest.from_file(str(Path(__file__).resolve().parents[1] / "teacher_app.py"), default_timeout=12)

    def teacher(self):
        app = self.app()
        app.secrets["teacher"] = {"issuer": "https://issuer.test", "dsn": "synthetic",
                                  "test_branch": "codex/vocab-cloud-test-synthetic",
                                  "project_url": "https://fixture.supabase.co",
                                  "publishable_key": "sb_publishable_fixture", "github_token": "fixture-token"}
        return app

    def test_moodle_gift_still_generates_category_and_questions(self):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15).run()
        for box in app.checkbox:
            box.set_value(False)
        app.run()
        find(app.button, "🔄 點此生成/更新題庫 (需向 Google 獲取語音)").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.get("download_button"))
        self.assertIn("$CATEGORY:", app.session_state["generated_gift"])
        self.assertIn("鞏固", app.session_state["generated_gift"])

    def test_missing_settings_and_unlisted_teacher_are_blocked(self):
        app = self.app().run()
        self.assertTrue(app.info)
        self.assertFalse(app.tabs)
        store = MemoryStore()
        store.permitted = False
        class Claims(dict):
            is_logged_in = True
        with patch("streamlit.user", Claims(iss="https://issuer.test", sub="s")), patch("cloud_teacher.TeacherStore", return_value=store):
            app = self.teacher().run()
            self.assertFalse(app.exception)
            self.assertIn("沒有教師權限", app.error[0].value)
            self.assertFalse(app.tabs)

    def test_actual_teaching_day_bulk_assignment_and_pending_default(self):
        class Claims(dict):
            is_logged_in = True
        store = MemoryStore()
        store.docs["book","intro"]={"revision":1,"document":[
            {"冊":"一","課":"一","對話1生詞":["甲","乙","丙"],"對話1":"這裡有甲乙丙。"}]}
        with patch("streamlit.user",Claims(iss="https://issuer.test",sub="s")), patch("cloud_teacher.TeacherStore",return_value=store):
            app=self.teacher().run()
            find(app.button,"產生練習題").click().run()
            find(app.checkbox,"先導研究：跨週累進練習與第四週延宕").check().run()
            self.assertFalse(app.exception)
            self.assertEqual([w.value for w in app.selectbox if w.label=="實際授課日"],[None,None,None])
            find(app.multiselect,"批次選擇本次已教生詞").set_value([0,1]).run()
            find(app.selectbox,"這批生詞實際授課日").select(1).run()
            find(app.button,"批次指定授課日").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([w.value for w in app.selectbox if w.label=="實際授課日"],[1,1,None])
            self.assertEqual([w.value for w in app.selectbox if w.label=="第二週保留至"],[0,0,0])
            find(app.multiselect,"批次選擇要調整複習的生詞").set_value([0,1]).run()
            find(app.selectbox,"這批生詞第二週保留至").select(3).run()
            find(app.button,"批次指定複習保留日").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([w.value for w in app.selectbox if w.label=="第二週保留至"],[3,3,0])
            find(app.multiselect,"批次選擇要調整複習的生詞").set_value([1]).run()
            find(app.selectbox,"這批生詞第二週保留至").select(0).run()
            find(app.button,"批次指定複習保留日").click().run()
            self.assertEqual([w.value for w in app.selectbox if w.label=="第二週保留至"],[3,0,0])
            self.assertEqual([w.value for w in app.selectbox if w.label=="實際授課日"],[1,1,None])

    def test_vocab_picker_and_append_preserves_teacher_edits(self):
        class Claims(dict):
            is_logged_in = True
        store = MemoryStore()
        store.docs["book","catalog"]={"revision":1,"document":[
            {"冊":"一","課":"一","course_id":"B01_L01","對話1生詞":["甲","乙"],"對話1":"這是甲。這是乙。",
             "teacher_vocabulary":[{"word":"甲","pinyin":"jiǎ","meanings":{"en":"first","vi":"one-vi","id":"one-id"}},
                                   {"word":"乙","pinyin":"yǐ","meanings":{"en":"second","vi":"two-vi","id":"two-id"}}]}]}
        with patch("streamlit.user",Claims(iss="https://issuer.test",sub="s")), patch("cloud_teacher.TeacherStore",return_value=store):
            app=self.teacher().run()
            find(app.checkbox,"乙").uncheck().run()
            find(app.text_area,"補充生詞（每行一詞，也可用逗號分隔）").set_value("丙").run()
            find(app.button,"產生練習題").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([w.value for w in app.text_input if w.label=="生詞"],["甲","丙"])
            self.assertEqual(find(app.text_input,"英語").value,"first")
            find(app.text_input,"英語").set_value("first revised")
            [w for w in app.checkbox if w.label=="乙"][-1].check().run()
            find(app.button,"自動產生追加詞題目").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([w.value for w in app.text_input if w.label=="生詞"],["甲","丙","乙"])
            self.assertEqual(find(app.text_input,"英語").value,"first revised")
            self.assertEqual([w.value for w in app.text_input if w.label=="英語"][-1],"second")

    def test_edit_reload_and_publish_with_private_alias_only(self):
        class Claims(dict):
            is_logged_in = True
        store = MemoryStore()
        store.docs["book", "intro"] = {"revision": 1, "document": [
            {"冊": "一", "課": "一", "對話1生詞": ["甲"], "對話1": "這裡有甲。"},
            {"冊": "二", "課": "二", "對話1生詞": ["乙"], "對話1": "這裡有乙。"},
        ]}
        with patch("streamlit.user", Claims(iss="https://issuer.test", sub="s")), patch("cloud_teacher.TeacherStore", return_value=store), patch("github_publish.publish", return_value=("synthetic.json", {})) as push:
            app = self.teacher().run()
            find(app.selectbox, "冊次").select("二").run()
            find(app.button, "產生練習題").click().run()
            self.assertEqual(find(app.text_input, "生詞").value, "乙")
            self.assertIn("＿＿", find(app.text_input, "填空句").value)
            find(app.selectbox, "生詞類別").select("topic")
            find(app.text_input, "詞性（教師確認，選填）").set_value("名詞")
            for label, value in [("草稿名稱","synthetic"),("課程 ID","IT_gui"),("課程名稱","合成教材"),
                                 ("拼音","yǐ"),("英語","beta"),("越南語","beta-vi"),("印尼語","beta-id")]:
                find(app.text_input, label).set_value(value)
            find(app.text_area, "其他可接受答案（選填，每行一個）").set_value("第二")
            find(app.button, "儲存私人草稿").click().run()
            self.assertFalse(app.exception)
            app = self.teacher().run()
            find(app.selectbox, "開啟已儲存的課程草稿").select("synthetic").run()
            find(app.button, "開啟草稿").click().run()
            self.assertEqual(find(app.text_area, "其他可接受答案（選填，每行一個）").value, "第二")
            self.assertEqual(find(app.text_input, "越南語").value, "beta-vi")
            self.assertEqual(find(app.selectbox, "生詞類別").value, "topic")
            self.assertEqual(find(app.text_input, "詞性（教師確認，選填）").value, "名詞")
            find(app.button, "登錄並發布合成測試教材").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(store.registrations[-1][1]["document"]["words"][0]["accepted"], ["第二"])
            self.assertNotIn("accepted", push.call_args.args[1]["words"][0])
            self.assertEqual(store.registrations[-1][1]["document"]["words"][0]["category"], "topic")
            self.assertEqual(store.registrations[-1][1]["document"]["words"][0]["part_of_speech"], "名詞")
            self.assertNotIn("part_of_speech", push.call_args.args[1]["words"][0])
            find(app.text_input, "詞性（教師確認，選填）").set_value("")
            original_call = store.call

            def legacy_call(action, payload=None):
                if action == "course" and "category" in payload["document"]["words"][0]:
                    store.registrations.append((action, payload))
                    raise PublicationConflict("legacy")
                return original_call(action, payload)

            store.call = legacy_call
            find(app.button, "登錄並發布合成測試教材").click().run()
            first, retry = [payload for _, payload in store.registrations[-2:]]
            self.assertEqual(first["manifest"], retry["manifest"])
            self.assertNotIn("category", retry["document"]["words"][0])
            store.call = original_call
            push.side_effect = RuntimeError("測試 GitHub 失敗")
            find(app.button, "登錄並發布合成測試教材").click().run()
            self.assertIn("Supabase 私人答案鍵已確認", app.info[-1].value)
            self.assertIn("測試 GitHub 失敗", app.error[-1].value)

    def test_teacher_student_and_research_widgets(self):
        class Claims(dict):
            is_logged_in = True
        store = MemoryStore()
        with patch("streamlit.user", Claims(iss="https://issuer.test", sub="s")), patch("cloud_teacher.TeacherStore", return_value=store), patch("github_publish.set_visibility") as visibility:
            app = self.teacher().run()
            find(app.text_input, "新學生代碼").set_value("IT_S")
            find(app.text_input, "學生 PIN").set_value("fixture-participant-pin")
            find(app.button, "建立測試學生").click().run()
            self.assertEqual(store.registrations[0][0], "student")
            find(app.checkbox, "查閱已登錄版本及練習紀錄").check().run()
            find(app.selectbox, "作答明細").select("fixture-session").run()
            self.assertEqual(len(app.dataframe), 3)
            find(app.checkbox, "在測試教材清單顯示").uncheck()
            find(app.button, "更新測試版本顯示狀態").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([name for name, _ in store.registrations[1:]], ["can_manage_version", "visibility"])
            self.assertEqual(visibility.call_args.args[1:3], ("IT_fixture__v1.json", False))

    def test_teacher_research_views_and_delayed_schedule(self):
        from research_ui import PAGES

        class Claims(dict):
            is_logged_in = True

        class ResearchStore(MemoryStore):
            def study_metadata(self, filters):
                return {"students":[],"words":[]}

            def delayed(self, packet):
                if packet["operation"] == "history":
                    return {"events":[]}
                if packet["operation"] == "read":
                    return {"tests":[],"answers":[]}
                self.registrations.append(("delayed", packet))
                return True

            def research(self, filters):
                return {"sessions":[],"events":[],"words":[]}

        store = ResearchStore()
        with patch("streamlit.user", Claims(iss="https://issuer.test", sub="s")), patch("cloud_teacher.TeacherStore", return_value=store):
            app = self.teacher().run()
            find(app.text_input, "安排學生代碼").set_value("IT_STUDENT")
            find(app.text_input, "安排課程 ID").set_value("IT_COURSE")
            find(app.text_input, "指定教材版本").set_value("v1")
            find(app.button, "儲存延宕測驗安排").click().run()
            self.assertEqual(store.registrations[-1][1]["operation"],"assign")
            find(app.checkbox, "先導研究：第四週全班延宕測驗").check().run()
            from datetime import date
            find(app.date_input,"原課進課週週一").set_value(date(2026,12,7))
            find(app.date_input,"教師指定第四週測驗日期").set_value(date(2026,12,31))
            find(app.text_area,"學生代碼（每行一位；可一次安排全班）").set_value("\n".join(f"IT_S{i:02}" for i in range(17)))
            find(app.text_input,"原課課程 ID").set_value("IT_COURSE")
            find(app.text_input,"全課延宕版本（如 v1-w4）").set_value("v1-w4")
            find(app.button,"安排第四週延宕測驗").click().run()
            self.assertEqual(len(store.registrations[-1][1]["students"]),17)
            self.assertEqual(store.registrations[-1][1]["regular_test_date"],"2026-12-31")
            find(app.button, "查詢研究紀錄").click().run()
            for page in PAGES:
                find(app.radio, "研究頁面").set_value(page).run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
            self.assertTrue(app.get("download_button"))
            self.assertFalse(app.get("link_button"))

    def test_oidc_enrollment_shows_subject_only_to_exact_verified_test_account(self):
        from cloud_teacher import enrollment_subject
        identity = ("https://accounts.google.com", "12345")
        claims = {"email": "teacher@example.test", "email_verified": True}
        config = {"enrollment_email": claims["email"], "project_url": "https://pcqzkpuxolmfvcfvwxyg.supabase.co"}
        self.assertEqual(enrollment_subject(claims, identity, config), "12345")
        self.assertIsNone(enrollment_subject(claims | {"email_verified": False}, identity, config))
        self.assertIsNone(enrollment_subject(claims | {"email": "other@example.test"}, identity, config))
        self.assertIsNone(enrollment_subject(claims, identity, config | {"project_url": "https://another.supabase.co"}))
        self.assertIsNone(enrollment_subject(claims, identity, config | {"dsn": "configured"}))

    def test_input_boundaries(self):
        with self.assertRaises(PermissionError):
            principal({"iss":"different", "sub":"teacher"}, "https://issuer.test")
        with self.assertRaises(ValueError):
            validated_publication({"test_branch":"main"})
        with self.assertRaises(ValueError):
            read_import(b'{"rows":[]}',"draft")
        verify_pooler({"host":"aws-0-fixture.pooler.supabase.com", "user":"vocab_teacher_web.fixture",
                       "dbname":"postgres", "sslmode":"verify-full"}, "https://fixture.supabase.co")
        with self.assertRaises(ValueError):
            verify_pooler({"host":"aws-0-fixture.pooler.supabase.com", "user":"postgres.fixture",
                           "dbname":"postgres", "sslmode":"verify-full"}, "https://fixture.supabase.co")
        self.assertEqual(read_import(b'{"rows":[],"meta":{}}',"draft")["rows"], [])


if __name__ == "__main__":
    unittest.main()
