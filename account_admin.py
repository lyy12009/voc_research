"""Private account administration for the authenticated Google account operator."""
import csv
import io
import re

import streamlit as st

from cloud_teacher import TeacherStore, principal
from student_roster import parse_school_ids

HEADERS = ["班", "學號", "密碼"]


def parse_students(raw):
    if len(raw) > 512_000:
        raise ValueError("CSV 大小超過上限")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if reader.fieldnames != HEADERS:
            raise ValueError("CSV 欄位須依序為：班,學號,密碼")
        result = []
        seen = set()
        for row in reader:
            if None in row or any(row.get(key) is None for key in HEADERS):
                raise ValueError(f"CSV 第 {reader.line_num} 列欄位數不正確")
            group, code, password = row["班"].strip(), row["學號"].strip(), row["密碼"]
            if (not 1 <= len(group) <= 80 or not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", code)
                    or not password.strip() or not 8 <= len(password) or len(password.encode()) > 72):
                raise ValueError(f"CSV 第 {reader.line_num} 列有無效班級、學號或密碼")
            if code in seen:
                raise ValueError(f"CSV 第 {reader.line_num} 列學號重複")
            seen.add(code)
            result.append({"class_name":group,"student_code":code,"password":password})
        if not 1 <= len(result) <= 500:
            raise ValueError("每批須包含 1 至 500 位學生")
        return result
    except (UnicodeError, csv.Error):
        raise ValueError("請使用 Excel 匯出的 UTF-8 CSV") from None


def local_teachers(store):
    st.subheader("教師帳號（非 Google 登入）")
    saved = store.local_admin("list")
    available_classes = saved["classes"]
    with st.form("local_teacher_create", clear_on_submit=True):
        codes = st.text_area("教師帳號（每行一個）")
        classes = st.multiselect("可查看學生練習紀錄的班級", available_classes)
        st.caption("帳號建立後即可登入，系統一次性顯示隨機初始密碼。請私下交給教師；首次登入由教師自行修改密碼。")
        if st.form_submit_button("建立教師帳號"):
            users = [part.strip().lower() for part in re.split(r"[\s,，]+", codes) if part.strip()]
            if not users or not classes:
                raise ValueError("請輸入教師帳號並指定班級")
            result = store.local_admin("create", {"usernames": users, "classes": classes})
            st.success(f"已建立 {result['created']} 位教師帳號，可直接登入。請私下交付以下初始密碼。")
            for account in result["accounts"]:
                st.code(f"{account['username']}：{account['initial_password']}")
            saved = store.local_admin("list")
    teachers = saved["teachers"]
    if not teachers:
        st.info("尚未建立帳密登入教師。")
        return
    st.dataframe([{
        "教師帳號": row["username"], "授權班級": "、".join(row["classes"]),
        "狀態": ("可登入" if not row["needs_activation"] else "可登入（首次改密碼）") if row["enabled"] else "停用",
    } for row in teachers], hide_index=True)
    selected = st.selectbox("教師帳號管理", [row["username"] for row in teachers])
    with st.form("local_teacher_reset"):
        confirmed = st.checkbox("確認重設密碼（既有登入將失效，停用帳號將恢復使用）")
        if st.form_submit_button("重設初始密碼"):
            if not confirmed:
                raise ValueError("請確認重設密碼")
            result = store.local_admin("reset_password", {"username": selected})
            st.success(f"{selected} 的新初始密碼，請私下交給該教師；教師可直接登入。")
            st.code(result["initial_password"])
    if st.button("停用所選教師帳號"):
        store.local_admin("disable", {"username": selected})
        st.success(f"{selected} 已停用，現有登入已失效。")
        st.rerun()


def render():
    st.title("私人帳號管理")
    try:
        settings = st.secrets["teacher"]
    except (FileNotFoundError, KeyError):
        st.info("教師端尚未設定")
        return
    if not st.user.is_logged_in:
        st.button("管理者登入", on_click=st.login)
        return
    try:
        identity = principal(st.user, settings.get("issuer"))
        store = TeacherStore(settings.get("dsn", ""), identity, settings.get("project_url", ""),
                             settings.get("ssl_root_cert_pem"))
        store.accounts("authorize")
    except (PermissionError, RuntimeError):
        st.error("此帳號沒有帳號管理權限")
        return
    st.sidebar.button("管理者登出", on_click=st.logout)
    try:
        with st.form("account_invite", clear_on_submit=True):
            email = st.text_input("出題教師 Google 電子郵件")
            if st.form_submit_button("邀請出題教師"):
                store.accounts("invite", {"email":email})
                st.success("已加入出題邀請。測試期也須在 Google Auth Platform 登記該使用者。")
        with st.form("account_csv", clear_on_submit=True):
            upload = st.file_uploader("學生 CSV（班、學號、密碼）", type=["csv"])
            if st.form_submit_button("匯入學生帳號"):
                if upload is None:
                    raise ValueError("請選擇 CSV 檔")
                n = store.accounts("import_students", {"students":parse_students(upload.getvalue())})
                st.success(f"已匯入 {n} 位學生")
        with st.form("account_school_ids", clear_on_submit=True):
            st.subheader("依學號批次建立初始帳號")
            class_name = st.text_input("班級名稱")
            school_ids = st.text_area("學號（每行一個，也可逗號分隔）")
            st.caption("學號將同時作為學生代碼及初始 PIN；請學生首次登入後修改密碼。若有任何學號已存在，整批不會覆蓋既有帳號。")
            confirmed = st.checkbox("確認以學號作為初始 PIN，並提醒學生修改密碼")
            if st.form_submit_button("批次建立學生帳號"):
                if not confirmed:
                    raise ValueError("請確認初始密碼設定")
                n = store.accounts("import_students", {"students":parse_school_ids(class_name, school_ids)})
                st.success(f"已建立 {n} 位學生帳號")
        try:
            local_teachers(store)
        except (ValueError, RuntimeError, PermissionError) as error:
            st.error(str(error))
        accounts = store.accounts("list")
        st.subheader("出題教師")
        st.dataframe(accounts["teachers"], hide_index=True)
        st.subheader("學生（最多顯示 500 筆）")
        st.dataframe(accounts["students"], hide_index=True)
    except (ValueError, RuntimeError, PermissionError) as error:
        st.error(str(error))

if __name__ == '__main__':
    render()
