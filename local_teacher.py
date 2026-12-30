"""Dedicated teacher username login. The database enforces every access decision."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st
from cloud_teacher import TeacherStore

SESSION_KEY = "local_teacher_session"
AUTH_ERRORS = {
    "invalid_login": "帳號或密碼不正確，或帳號已停用。",
    "try_later": "嘗試次數過多，請10分鐘後再試，或聯絡管理者。",
    "password_change_required": "首次登入請自行設定新密碼。",
    "invalid_new_password": "新密碼須至少12字元，含英文字母與數字，且不得與帳號或目前密碼相同。",
}


def _transport(settings, identity):
    return TeacherStore(settings.get("dsn", ""), identity, settings.get("project_url", ""),
                        settings.get("ssl_root_cert_pem"))


def auth(settings, username, operation, payload):
    # Auth credentials travel only through the existing server-side TLS pooler.
    return _transport(settings, (username, operation))._query(
        "select vocab_teacher.local_teacher_auth(%s, %s, %s)", (), payload)


class LocalTeacherStore:
    def __init__(self, settings, token):
        self._store = _transport(settings, (token,))
        self.profile = self.call("authorize")

    def call(self, action, payload=None):
        return self._store._query("select vocab_teacher.local_teacher_request(%s, %s, %s)", (action,), payload)

    def review(self, action, payload=None):
        return self._store._query("select vocab_teacher.local_teacher_review(%s, %s, %s)", (action,), payload)

    def drafts(self):
        return self.call("draft_catalog")

    def four_stage_ready(self):
        return self.call("four_stage_ready")


def login(settings):
    """Authenticate directly; temporary passwords require self-service change, no activation code."""
    st.subheader("教師帳號登入")
    change_user = st.session_state.get("local_teacher_change_user")
    if change_user:
        st.info("首次登入或密碼已重設，請自行設定新密碼。不需要向管理員索取啟用碼。")
        with st.form("local_teacher_change", clear_on_submit=True):
            st.caption(f"教師帳號：{change_user}")
            current = st.text_input("目前密碼", type="password")
            new = st.text_input("新密碼（至少12字元，含字母及數字）", type="password")
            confirm = st.text_input("再次輸入新密碼", type="password")
            if st.form_submit_button("修改密碼並登入"):
                if new != confirm:
                    st.error("兩次新密碼不同。")
                else:
                    try:
                        result = auth(settings, change_user, "change_password", {
                            "password": current, "new_password": new})
                        if result.get("ok") and result.get("token"):
                            st.session_state.pop("local_teacher_change_user", None)
                            st.session_state[SESSION_KEY] = result["token"]
                            st.rerun()
                        st.error(AUTH_ERRORS.get(result.get("error"), "修改密碼未確認，請重試。"))
                    except (RuntimeError, PermissionError) as error:
                        st.error(str(error))
        if st.button("返回登入"):
            st.session_state.pop("local_teacher_change_user", None)
            st.rerun()
        return

    with st.form("local_teacher_login", clear_on_submit=True):
        username = st.text_input("教師帳號")
        password = st.text_input("教師密碼", type="password")
        if st.form_submit_button("教師帳密登入"):
            try:
                result = auth(settings, username, "login", {"password": password})
                if result.get("ok") and result.get("token"):
                    st.session_state[SESSION_KEY] = result["token"]
                    st.rerun()
                if result.get("error") == "password_change_required":
                    st.session_state["local_teacher_change_user"] = username.strip().lower()
                    st.rerun()
                st.error(AUTH_ERRORS.get(result.get("error"), "登入未確認，請重試。"))
            except (RuntimeError, PermissionError) as error:
                st.error(str(error))


def logout(store):
    try:
        store.call("logout")
    except (RuntimeError, PermissionError):
        pass
    st.session_state.pop(SESSION_KEY, None)
    for key in list(st.session_state):
        if key.startswith("teacher_"):
            del st.session_state[key]
    st.rerun()


def recommendation(row,size):
    paired = row.get("paired_n", 0)
    both = row.get("paired_correct", 0)
    latest = row["cloze_n"]
    # A sufficiently observed low score supports extra review even when only one day is available.
    if not size or latest < .8 * size:
        return ("資料不足，先保留", "週五（待補足紀錄）")
    if row["cloze_correct"] / latest < .7:
        return ("推估尚不熟悉，需加強", "週四或週五")
    if paired < .8 * size:
        return ("資料不足，先保留", "週五（待補足紀錄）")
    if both >= .9 * size and row["cloze_correct"] >= .9 * size:
        return ("推估已熟悉，可優先減量", "週一")
    return ("建議保留再複習", "週二或週三")

def word_review(store, classes, today):
    st.subheader("生詞學習歷程與複習決策")
    st.caption("選擇班級、日期及課程，即可查看哪些生詞可優先減量、哪些建議繼續練習。系統只提供建議，教師自行決定。")
    with st.form("teacher_review_scope"):
        group = st.selectbox("分析班級", classes)
        start = st.date_input("歷程起始日期", today-timedelta(days=6))
        end = st.date_input("歷程結束日期", today)
        if st.form_submit_button("載入可分析課程"):
            for key in ("teacher_review_courses", "teacher_review_result", "teacher_review_course"):
                st.session_state.pop(key, None)
            if end < start or (end-start).days > 30:
                st.error("請選擇最多31天的日期範圍。")
            else:
                scope = {"class_name": group, "date_from": str(start), "date_to": str(end)}
                courses = store.review("courses", scope)
                st.session_state["teacher_review_courses"] = (scope, courses)
    saved = st.session_state.get("teacher_review_courses")
    if not saved:
        return
    scope, courses = saved
    st.caption(f"已查詢範圍：{scope['class_name']}，{scope['date_from']} 至 {scope['date_to']}")
    if not courses:
        st.info("此班在這段期間尚無練習工作階段。")
        return
    selected = st.selectbox("分析課程 ID", [c["course_id"] for c in courses], key="teacher_review_course")
    if st.button("查看生詞學習歷程"):
        st.session_state.pop("teacher_review_result", None)
        st.session_state["teacher_review_result"] = (selected, store.review("summary", {**scope, "course_id": selected}))
    saved_result = st.session_state.get("teacher_review_result")
    if not saved_result or saved_result[0] != selected:
        return
    result = saved_result[1]
    records = result.get("words", [])
    st.caption(f"班級帳號數：{result['class_size']} 人；已開始練習：{result['session_count']} 個工作階段")
    if result.get("truncated"):
        st.warning("目前顯示前500個生詞；請縮短日期範圍。")
    if not records:
        st.info("此課尚無可分析的詞彙。")
        return
    def score(row, stage):
        n = row[stage+"_n"]
        return f"{row[stage+'_correct']}/{n}（{row[stage+'_correct']/n:.0%}）" if n else "無首答資料"
    def pair_score(row):
        n=row.get("paired_n",0)
        return f"{row.get('paired_correct',0)}/{n}（{row.get('paired_correct',0)/n:.0%}）" if n else "資料不足"
    recommendations = [(row,*recommendation(row,result["class_size"])) for row in records]
    priority = ("推估已熟悉，可優先減量","建議保留再複習","推估尚不熟悉，需加強","資料不足，先保留")
    recommendations.sort(key=lambda item: priority.index(item[1]))
    st.dataframe([{
        "生詞": row["word"], "複習建議": advice, "建議第二週保留至": day,
        "最近填空一次答對": score(row, "cloze"),
        "兩個練習日皆一次答對": pair_score(row),
        "有兩日資料人數": f"{row.get('paired_n',0)}/{result['class_size']}",
    } for row,advice,day in recommendations], hide_index=True)
    st.info("「週一」表示第二週週一仍複習，週二起可將該詞移出後續複習。建議並不會刪除詞彙、改變已發布版本，或影響第四週全課延宕測驗。")
    with st.expander("判斷依據及詳細統計"):
        st.caption("每題型第一次作答（即研究用語「首答」）可能在當日字卡或其他題型後發生。最近一次有明確記錄者的正確人數／有記錄人數，不等於當天反覆練習至全對。")
        st.caption("兩個練習日＝每位學生最近兩次已開始且版本含此詞的不同練習日（不必是相鄰日曆日）；須各有唯一明確標記的第一次填空作答。缺漏或歧義會中斷連續紀錄；完全未開始的日期無法判定。平均間隔以實際有判分填空的相鄰日期差計算。")
        st.caption("先導研究暫定門檻：最近填空紀錄涵蓋至少全班80%，但正確率低於70%者建議加強；若要優先減量，最近及近兩日資料都須涵蓋至少80%，且兩日均一次答對及最近一次答對者皆達全班90%。最近或兩日資料不足時暫保留，其餘建議保留至週二或週三。門檻只是教師決策參考，並非已證實的長期記憶標準。")
        st.dataframe([{
            "生詞": row["word"], "有作答人數": row["respondents"], "題組涵蓋人數": row["assigned_students"],
            "最近填空一次答對": score(row,"cloze"), "最近詞義一次答對":score(row,"meaning"),
            "最近聽音一次答對":score(row,"audio"), "連續至少3練習日一次答對人數":row.get("streak3_n",0),
            "平均填空間隔（日）":row.get("mean_gap_days"), "間隔筆數":row.get("gap_n",0),
            "累計錯誤次數":row["errors"], "累計判分作答次數":row["attempts"], "最近作答日":row["latest_day"],
        } for row in records],hide_index=True)
    with st.expander("按生詞查看逐日作答趨勢"):
        by_id = {row["word_id"]:row for row in records}
        chosen = st.selectbox("趨勢生詞", list(by_id), format_func=lambda x: by_id[x]["word"])
        trend=by_id[chosen].get("trend", [])
        if trend:
            st.dataframe([{"練習日期":d["day"],"開始且題組含詞人數":d["started_n"],
                "有明確第一次填空紀錄人數":d["first_n"],"一次答對人數":d["first_correct"],
                "一次答對率":f"{d['first_correct']/d['first_n']:.0%}" if d["first_n"] else "資料不足"} for d in trend],hide_index=True)
        else:
            st.info("尚無逐日趨勢。")
    st.info("若大部分學生已能直接提取該詞，可回到該課草稿，將「第二週保留至」提前；錯誤多或資料不足的詞宜保留較久。已發布的版本不會被改寫。")



def practice_records(store, settings):
    st.header("學生練習紀錄")
    classes = store.profile.get("classes", [])
    if not classes:
        st.info("尚未指定可查看班級。請聯絡管理者。")
        return
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    word_review(store, classes, today)
    st.divider()
    st.subheader("個別練習與作答明細")
    st.caption("僅顯示您被授權班級的日常練習。此頁不能建立學生、調整延宕測驗或匯出完整研究資料。")
    with st.form("teacher_local_practice_filter"):
        selected_class = st.selectbox("班級", [""] + classes, format_func=lambda x: x or "全部授權班級")
        start = st.date_input("起始日期", today-timedelta(days=6))
        end = st.date_input("結束日期", today)
        student = st.text_input("學生代碼（選填）")
        if st.form_submit_button("查詢學生練習紀錄"):
            # Fail closed: no cached results remain after an unsuccessful query.
            st.session_state.pop("teacher_local_results", None)
            if end < start or (end-start).days > 30:
                st.error("請選擇最多31天的日期範圍。")
            else:
                st.session_state["teacher_local_results"] = store.call("practice", {
                    "class_name": selected_class, "student_code": student.strip(),
                    "date_from": str(start), "date_to": str(end)})
                st.session_state.pop("teacher_local_session_detail", None)
    result = st.session_state.get("teacher_local_results")
    if result is None:
        return
    records = result.get("sessions", [])
    if result.get("truncated"):
        st.warning("目前顯示前500筆；請縮短日期範圍或指定班級／學生。")
    if not records:
        st.info("此查詢範圍尚無練習紀錄。")
        return
    st.caption(f"查詢結果：{len(records)} 筆練習")
    st.dataframe([{
        "班級": row["class_name"], "學生代碼": row["student_code"],
        "課程": row["course_id"], "版本": row["course_version"], "日期": row["practice_date"],
        "狀態": "達標" if row["completed_at"] else "未達標",
        "錯誤次數": row["incorrect_answers"],
    } for row in records], hide_index=True)
    by_session = {row["session_id"]: row for row in records}
    def label(key):
        if not key:
            return "選擇練習"
        row = by_session[key]
        return f"{row['class_name']}｜{row['student_code']}｜{row['course_id']}｜{row['practice_date']}"
    selected = st.selectbox("作答與字卡明細", [""] + list(by_session),
                            format_func=label, key="teacher_local_session_detail")
    if selected:
        matched = store.call("answers", {"session_id": selected})
        st.dataframe([{
            "時間": event["recorded_at"], "階段": event["stage"], "事件": event["action"],
            "詞彙ID": event["word_id"], "作答": event["selected"], "是否正確": event["correct"],
        } for event in matched], hide_index=True)
