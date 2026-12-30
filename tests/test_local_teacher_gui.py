"""UI routing uses only synthetic in-memory transport; no cloud writes."""
from pathlib import Path
import unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

ROOT=Path(__file__).resolve().parents[1]
def find(elements,label):
    return next(item for item in elements if item.label==label)

class Claims(dict):
    is_logged_in=False

class LocalBackend:
    def __init__(self):
        self.requests=[]
    def _query(self,statement,arguments,payload):
        self.requests.append((statement,arguments,payload))
        if 'local_teacher_auth' in statement:
            return {"ok":True,"token":"test-local-token"} if payload.get("password")=="SyntheticPass12" else {"ok":False,"error":"invalid_login"}
        operation=arguments[0]
        if 'local_teacher_review' in statement:
            if operation=="courses": return [{"course_id":"fixture","last_day":"2026-12-21"}]
            if operation=="summary": return {"class_size":18,"session_count":15,"truncated":False,"words":[
                 {"word":"甲","word_id":"W1","respondents":15,"assigned_students":16,"cloze_n":12,"cloze_correct":9,
                  "meaning_n":14,"meaning_correct":10,"audio_n":15,"audio_correct":13,"errors":8,
                  "attempts":40,"latest_day":"2026-12-21","paired_n":9,"paired_correct":8,"streak3_n":4,"gap_n":12,"mean_gap_days":1.5,
                  "trend":[{"day":"2026-12-21","started_n":16,"first_n":12,"first_correct":9}]}]}
            raise AssertionError(operation)
        if operation=="authorize": return {"username":"teacher01","classes":["A","Q"]}
        if operation in ("list","draft_catalog"): return []
        if operation=="practice":
            return {"truncated":False,"sessions":[{"class_name":"A","student_code":"synthetic-a","course_id":"fixture","course_version":"v1","practice_date":"2026-12-21","session_id":"test-session","completed_at":None,"incorrect_answers":1}]}
        if operation=="answers": return [{"recorded_at":"2026-12-21","stage":"meaning","action":"answer","word_id":"W1","selected":"錯","correct":False}]
        if operation=="logout":return True
        raise AssertionError(operation)

class OperatorBackend:
    def __init__(self):
        self.teachers=[]
    def accounts(self,op,payload=None):
        return {"students":[],"teachers":[]} if op=="list" else True
    def local_admin(self,op,payload=None):
        if op=="list":
            return {"teachers":self.teachers,"classes":["A","Q"]}
        if op=="create":
            self.teachers=[{"username":name,"classes":payload["classes"],"enabled":True,"needs_activation":True} for name in payload["usernames"]]
            return {"created":len(self.teachers),"accounts":[{"username":t["username"],"initial_password":"SyntheticTempPass12"} for t in self.teachers]}
        raise AssertionError(op)

class LocalTeacherGUI(unittest.TestCase):
    def app(self,file):
        app=AppTest.from_file(str(ROOT/file),default_timeout=15)
        app.secrets["teacher"]={"issuer":"https://issuer.test","project_url":"https://fixture.supabase.co","dsn":"fixture"}
        return app

    def test_local_login_routing_and_scoped_records(self):
        backend=LocalBackend()
        with patch("streamlit.user",Claims()),patch("local_teacher.TeacherStore",return_value=backend):
            app=self.app("teacher_app.py").run()
            self.assertFalse(app.exception)
            self.assertFalse(app.tabs)
            find(app.text_input,"教師帳號").set_value("teacher01")
            find(app.text_input,"教師密碼").set_value("SyntheticPass12")
            find(app.button,"教師帳密登入").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([t.label for t in app.tabs],["建立練習題","學生練習紀錄"])
            self.assertNotIn("教材庫維護",[t.label for t in app.tabs])
            find(app.selectbox,"班級").select("A")
            find(app.button,"查詢學生練習紀錄").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[0].value.iloc[0]["班級"],"A")
            find(app.selectbox,"作答與字卡明細").select("test-session").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[1].value.iloc[0]["作答"],"錯")
            find(app.button,"教師帳號登出").click().run()
            self.assertFalse(app.tabs)

    def test_first_login_changes_password_without_admin_code(self):
        class PendingBackend(LocalBackend):
            def _query(self,statement,arguments,payload):
                if "local_teacher_auth" in statement:
                    if payload.get("password")=="SyntheticInitial12" and payload.get("new_password")=="SyntheticChanged13":
                        return {"ok":True,"token":"test-local-token"}
                    if payload.get("password")=="SyntheticInitial12":
                        return {"ok":False,"error":"password_change_required"}
                return super()._query(statement,arguments,payload)
        with patch("streamlit.user",Claims()),patch("local_teacher.TeacherStore",return_value=PendingBackend()):
            app=self.app("teacher_app.py").run()
            find(app.text_input,"教師帳號").set_value("teacher01")
            find(app.text_input,"教師密碼").set_value("SyntheticInitial12")
            find(app.button,"教師帳密登入").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.tabs)
            self.assertFalse(any("啟用碼" in x.label for x in app.text_input))
            find(app.text_input,"目前密碼").set_value("SyntheticInitial12")
            find(app.text_input,"新密碼（至少12字元，含字母及數字）").set_value("SyntheticChanged13")
            find(app.text_input,"再次輸入新密碼").set_value("SyntheticChanged13")
            find(app.button,"修改密碼並登入").click().run()
            self.assertFalse(app.exception)
            self.assertEqual([t.label for t in app.tabs],["建立練習題","學生練習紀錄"])

    def test_word_review_uses_saved_class_filter_and_explicit_course(self):
        backend=LocalBackend()
        with patch("streamlit.user",Claims()),patch("local_teacher.TeacherStore",return_value=backend):
            app=self.app("teacher_app.py").run()
            find(app.text_input,"教師帳號").set_value("teacher01")
            find(app.text_input,"教師密碼").set_value("SyntheticPass12")
            find(app.button,"教師帳密登入").click().run()
            find(app.selectbox,"分析班級").select("A")
            find(app.button,"載入可分析課程").click().run()
            find(app.selectbox,"分析課程 ID").select("fixture")
            find(app.button,"查看生詞學習歷程").click().run()
            self.assertFalse(app.exception)
            result=app.dataframe[0].value.iloc[0]
            self.assertEqual(result["生詞"],"甲")
            self.assertEqual(result["最近填空一次答對"],"9/12（75%）")
            detail=app.dataframe[1].value.iloc[0]
            self.assertEqual(detail["有作答人數"],15)
            self.assertEqual(detail["累計錯誤次數"],8)
            self.assertEqual(result["兩個練習日皆一次答對"],"8/9（89%）")
            self.assertEqual(detail["平均填空間隔（日）"],1.5)
            self.assertEqual(result["複習建議"],"資料不足，先保留")
            self.assertEqual(result["建議第二週保留至"],"週五（待補足紀錄）")
            self.assertEqual(app.dataframe[2].value.iloc[0]["一次答對人數"],9)
            review_requests=[r for r in backend.requests if "local_teacher_review" in r[0]]
            self.assertEqual(review_requests[-1][2]["class_name"],"A")
            self.assertEqual(review_requests[-1][2]["course_id"],"fixture")

    def test_admin_creates_direct_login_accounts(self):
        operator=OperatorBackend()
        class GoogleClaims(dict):
            is_logged_in=True
        with patch("streamlit.user",GoogleClaims(iss="https://issuer.test",sub="admin")),patch("cloud_teacher.TeacherStore",return_value=operator):
            app=self.app("account_admin.py").run()
            self.assertFalse(app.exception)
            find(app.text_area,"教師帳號（每行一個）").set_value("teacher01\nteacher02\nteacher03\nteacher04")
            find(app.multiselect,"可查看學生練習紀錄的班級").set_value(["A","Q"])
            find(app.button,"建立教師帳號").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(operator.teachers),4)
            self.assertTrue(all(t["enabled"] for t in operator.teachers))
            self.assertTrue(any("已建立 4 位教師帳號" in x.value for x in app.success))

if __name__=="__main__":
    unittest.main()
