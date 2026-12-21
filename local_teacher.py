"""Dedicated teacher username login. The database enforces every access decision."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st
from cloud_teacher import TeacherStore

SESSION_KEY = "local_teacher_session"
AUTH_ERRORS = {
    "invalid_login": "帳號、密碼或啟用碼不正確，或帳號尚未啟用。",
    "try_later": "嘗試次數過多，請10分鐘後再試，或聯絡管理者。",
    "activation_required": "請先完成下方的首次啟用與修改密碼。",
    "invalid_new_password": "新密碼須至少12字元，含英文字母與數字，且不得與帳號或初始密碼相同。",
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

    def drafts(self):
        return self.call("draft_catalog")

    def four_stage_ready(self):
        return self.call("four_stage_ready")


def login(settings):
    """Login and activation are separate; the initial password cannot open the teacher UI."""
    st.subheader("教師帳號登入")
    with st.form("local_teacher_login", clear_on_submit=True):
        username = st.text_input("教師帳號")
        password = st.text_input("教師密碼", type="password")
        if st.form_submit_button("教師帳密登入"):
            try:
                result = auth(settings, username, "login", {"password": password})
                if result.get("ok") and result.get("token"):
                    st.session_state[SESSION_KEY] = result["token"]
                    st.rerun()
                st.error(AUTH_ERRORS.get(result.get("error"), "登入未確認，請重試。"))
            except (RuntimeError, PermissionError) as error:
                st.error(str(error))
    with st.expander("首次啟用／管理者重設後"):
        st.caption("向管理者取得一次性啟用碼（48小時有效）。初始密碼為帳號本身，啟用時必須設定新密碼。")
        with st.form("local_teacher_activate", clear_on_submit=True):
            user = st.text_input("啟用帳號")
            initial = st.text_input("初始密碼", type="password")
            code = st.text_input("一次性啟用碼", type="password")
            new = st.text_input("新密碼（至少12字元，含字母及數字）", type="password")
            confirm = st.text_input("再次輸入新密碼", type="password")
            if st.form_submit_button("啟用並修改密碼"):
                if new != confirm:
                    st.error("兩次新密碼不同。")
                else:
                    try:
                        result = auth(settings, user, "activate", {
                            "password": initial, "activation_code": code, "new_password": new})
                        if result.get("activated"):
                            st.success("已啟用。請在上方使用新密碼登入。")
                        else:
                            st.error(AUTH_ERRORS.get(result.get("error"), "啟用未確認，請重試。"))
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


def practice_records(store, settings):
    st.header("學生練習紀錄")
    classes = store.profile.get("classes", [])
    if not classes:
        st.info("尚未指定可查看班級。請聯絡管理者。")
        return
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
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
