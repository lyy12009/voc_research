"""Teacher-only research workspace."""
import csv
from datetime import date, datetime, timedelta
import hashlib
import hmac
import io
import re
import secrets
from zipfile import ZipFile, ZIP_DEFLATED
from zoneinfo import ZoneInfo

import streamlit as st
import pandas as pd

from study_data import build_study
from research_metrics import integer, retrieval_stats
from weekly_plan import delayed_packet

PAGES = ("研究總覽", "學生學習歷程", "不同類別生詞的比較分析", "主動提取練習與延宕記憶分析", "研究資料匯出")


def export_zip(linked, events, tests, tables=None, initial=(), rounds=(), course=(), cards=(), time_rows=()):
    salt = secrets.token_bytes(32)

    def pseudonym(kind, value):
        return hmac.new(salt, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:24]

    def safe(value):
        return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value

    def encode(rows, fields):
        text = io.StringIO(newline="")
        writer = csv.DictWriter(text, fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: safe(row.get(key)) for key in fields})
        return text.getvalue().encode("utf-8-sig")

    def identity(row):
        return {"student": pseudonym("student", row["student_code"]), "course": row["course_id"],
                "version": row["course_version"]}

    cost_fields = ("prior_retrievals","prior_practice_days","prior_errors","prior_error_rate",
                   "initial_day_retrievals","initial_day_error_rate","prior_average_gap_days",
                   "prior_observed_session_elapsed_seconds","prior_explicit_first_days","prior_latest_first_streak","prior_latest_gap_days","initial_target_hit","initial_acceptable",
                   "errors_before_first_correct","retrievals_to_first_correct","retrievals_to_first_target")
    delayed = [identity(r) | {k: r[k] for k in ("word_id", "target_hit", "correct_server", "answer_type",
                                                           "is_makeup", "delay_days")} | {k:r.get(k) for k in cost_fields} |
               {"schedule_protocol":r.get("schedule_protocol","legacy"), "scheduled_delay_days":r.get("scheduled_delay_days"),
                "actual_retention_days": r.get("actual_retention_days"), "lesson_practice_days":r.get("lesson_practice_days"),
                "intervening_other_course_retrievals":r.get("intervening_other_course_retrievals"),
                "post_review_retrievals":r.get("post_review_retrievals"),"same_day_exposure_uncertain":r.get("same_day_exposure_uncertain")} |
               {"initial_event": pseudonym("event", r["initial_event"]) if r.get("initial_event") else None,
                "prior_practice_events":" ".join(pseudonym("event",e) for e in r.get("prior_practice_event_ids",[])),
                "last_lesson_practice_events":" ".join(pseudonym("event",e) for e in r.get("last_lesson_practice_event_ids",[])),
                "interim_events": " ".join(pseudonym("event", e) for e in r.get("interim_practice_event_ids", [])),
                "timing_uncertain_events": " ".join(pseudonym("event", e) for e in r.get("boundary_time_uncertain_event_ids", []))}
               for r in linked]
    assessments = [identity(r) | {"status": r["status"], "delay_days": r["delay_days"], "schedule_protocol":"week4" if r.get("regular_test_date") else "legacy", "missed_regular_window": r.get("missed_regular_window")} for r in tests]
    dated = {}
    for event in events:
        student, day = event["student_code"], event["practice_date"]
        dated[student] = min(day, dated.get(student, day))
    practice = [identity(r) | {
        "word_id": r.get("word_id"), "event": pseudonym("event", r["event_id"]),
        "day": (date.fromisoformat(r["practice_date"]) - date.fromisoformat(dated[r["student_code"]])).days,
        "correct_server": r["correct_server"], "target_hit": r.get("target_hit"),
        "word_attempt": integer(r.get("word_attempt")), "session": pseudonym("session", r["session_id"]),
        "submission": pseudonym("submission", r["submission_id"]) if r.get("submission_id") else None,
        "stage": r["stage"] if r["stage"] in ("card", "audio", "match", "cloze", "system") else None,
        "action": r["action"] if r["action"] in ("answer", "audio_play", "card_audio", "card_flip", "card_next", "stage_pass", "stage_start", "round_end", "session_start", "session_complete") else "other",
        **{k:r.get(k) for k in ("question_type","meaning_language","face","selected_word_id","sequence","first_attempt")},
        **{k:integer(r.get(k)) for k in ("card_elapsed_ms","selection_latency_ms","elapsed_match_ms","elapsed_cloze_round_ms","elapsed_session_ms")},
    } for r in events]
    summary = tables or {}
    initial_export = [{"student":pseudonym("student",r["student_code"]),"word_id":r["word_id"],
                       **{k:r.get(k) for k in ("initial_target_hit","initial_acceptable","target_status",
                          "retrievals_to_first_target","retrievals_to_first_correct","observed_retrievals")}}
                      for r in initial]
    rounds_export = [identity(r) | {"session":pseudonym("session",r["session_id"]),
                     "completed":r["completed"],"first_all_correct_round":r["first_all_correct_round"]} for r in rounds]
    course_export = [{k:v for k,v in r.items() if k!="student_code"} |
                     {"student":pseudonym("student",r["student_code"])} for r in course]
    card_export = [identity(r) | {"session":pseudonym("session",r["session_id"]),
                        **{k:r.get(k) for k in ("word_id","flips","to_back","to_front","unknown_face",
                                                "audio_requests","next_count","observed_dwell_ms")}} for r in cards]
    time_export = [{k:v for k,v in r.items() if k!="student_code"} |
                   {"student":pseudonym("student",r["student_code"])} for r in time_rows]
    summary = summary | {"course_overview":course_export,"card_review":card_export,"course_time_detail":time_export}
    workbook_tables = summary | {"acquisition_detail":initial_export,"daily_rounds":rounds_export,
                                 "delayed":delayed,"assessments":assessments,"practice":practice}
    workbook = io.BytesIO()
    with pd.ExcelWriter(workbook, engine="xlsxwriter", engine_kwargs={"options":{
            "strings_to_formulas":False,"strings_to_urls":False}}) as writer:
        for sheet, rows in workbook_tables.items():
            pd.DataFrame(rows).to_excel(writer, sheet_name=sheet, index=False)

    stream = io.BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        archive.writestr("research.xlsx",workbook.getvalue())
        for name, rows in (summary | {"acquisition_detail":initial_export,"daily_rounds":rounds_export}).items():
            archive.writestr(name+".csv", encode(rows, list(dict.fromkeys(key for row in rows for key in row))))
        shared = ("student", "course", "version")
        archive.writestr("delayed.csv", encode(delayed, (*shared, "word_id", "target_hit", "correct_server",
                    "answer_type", "is_makeup", "delay_days", *cost_fields, "schedule_protocol", "scheduled_delay_days", "actual_retention_days", "lesson_practice_days", "intervening_other_course_retrievals", "post_review_retrievals", "same_day_exposure_uncertain", "initial_event", "prior_practice_events", "last_lesson_practice_events", "interim_events", "timing_uncertain_events")))
        archive.writestr("assessments.csv", encode(assessments, (*shared, "status", "delay_days", "schedule_protocol", "missed_regular_window")))
        archive.writestr("practice.csv", encode(practice, (*shared, "word_id", "event", "day", "correct_server",
                    "target_hit", "word_attempt", "session", "submission", "stage", "action", "question_type", "meaning_language", "face", "selected_word_id", "sequence", "first_attempt", "card_elapsed_ms", "selection_latency_ms", "elapsed_match_ms", "elapsed_cloze_round_ms", "elapsed_session_ms")))
        archive.writestr("欄位說明.txt", "student、event、session、submission 為此份 ZIP 專用的代碼。\n"
            "practice.day 從學生在本次查詢最早練習日算起。delay_days 從進課週週五（新版）或舊版課程結束日算起。actual_retention_days 以該學生該課該詞最後有確認的填空提取日計算；同日事件時間不確定另標。\n"
            "target_hit 為原目標詞判定，correct_server 為後端語境正確性。缺考僅見於 assessments。\n"
            "card_review：翻面方向與語音播放請求；observed_dwell_ms 是字卡停留經過時間，非持續專注時間。未記錄的舊版時間留空。\n"
            "audio_match、meaning_match、context_cloze 分開；字卡不算作主動提取。\n"
            "spacing_retention：描述不同提取次數、練習日數、近期明確首答連續正確日數、實際間隔與延宕結果；缺漏另列。\n"
            "course_time_detail/time_retention：每學生每課一次；取有詞事件的各工作階段最大 elapsed_session_ms 後加總，第四週設計僅進課及複習週、排除測驗日。非單詞作答時間或專注時間，可能低估；有缺漏的工作階段另外標示。\n"
            "初期與再次接觸以事件代碼連回 practice。刪除實際答案及絕對時間以降低間接辨識風險。")
    return stream.getvalue()


def schedule(store):
    if st.checkbox("先導研究：第四週全班延宕測驗", value=False):
        today = datetime.now(ZoneInfo("Asia/Taipei")).date()
        start_default = today - timedelta(days=today.weekday()+21)
        with st.form("week4_schedule"):
            start = st.date_input("原課進課週週一", start_default)
            test = st.date_input("教師指定第四週測驗日期", today)
            students = st.text_area("學生代碼（每行一位；可一次安排全班）")
            course = st.text_input("原課課程 ID")
            version = st.text_input("全課延宕版本（如 v1-w4）")
            if st.form_submit_button("安排第四週延宕測驗"):
                packet = delayed_packet(students.split(), course, version, start, test)
                store.delayed(packet)
                st.success(f"已安排 {len(packet['students'])} 位學生；首次正式提交後鎖定。")
        st.caption("只開放指定日；尚未交卷且原定日未過時可在第四週內改期。缺考由舊有補測功能安排。")
        return
    with st.form("delayed_schedule"):
        operation = st.selectbox("安排方式", ("assign", "makeup"), format_func=lambda value: {"assign": "首次安排", "makeup": "允許補測"}[value])
        student = st.text_input("安排學生代碼")
        course = st.text_input("安排課程 ID")
        version = st.text_input("指定教材版本")
        end = st.date_input("課程正式結束日")
        makeup = st.date_input("補測日期")
        if st.form_submit_button("儲存延宕測驗安排"):
            if not student or not course or (operation == "assign" and not version):
                st.error("請填入必要代碼與版本")
            else:
                packet = {"operation": operation, "student": student.strip(), "course": course.strip()}
                packet.update({"version": version.strip(), "end_date": end.isoformat()} if operation == "assign"
                              else {"makeup_date": makeup.isoformat()})
                store.delayed(packet)
                st.success("延宕測驗安排已確認")


def render(store, settings):
    st.header("學習歷程與分析")
    allowed = settings.get("dashboard_admin_subjects", [])
    ref = re.fullmatch(r"https://([a-z0-9-]+)\.supabase\.co/?", settings.get("project_url", ""))
    if isinstance(allowed, (list, tuple)) and store.identity[1] in allowed and ref:
        st.link_button("Supabase 資料庫管理", f"https://supabase.com/dashboard/project/{ref[1]}")
    with st.expander("安排正式測驗或補測"):
        schedule(store)
    page = st.radio("研究頁面", PAGES, horizontal=True)
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    with st.form("research_scope"):
        start = st.date_input("起始臺灣日期", today - timedelta(days=30))
        end = st.date_input("結束臺灣日期", today)
        course = st.text_input("課程 ID")
        student = st.text_input("學生代碼")
        word = st.text_input("生詞或生詞 ID")
        category = st.selectbox("詞類", ("", "textbook", "topic", "supplement", "unknown"))
        if st.form_submit_button("查詢研究紀錄"):
            if not 0 <= (end-start).days <= 365:
                st.error("日常紀錄查詢範圍最多相差 365 天")
            else:
                st.session_state["teacher_research_scope"] = {"from":start.isoformat(), "to":end.isoformat(),
                    "course":course.strip(), "student":student.strip(), "word":word.strip(), "category":category}
    query = st.session_state.get("teacher_research_scope")
    if not query:
        return
    data = build_study(store,query)
    if data.get("overflow"):
        st.warning("資料不足：單一學生或查詢總量超過上限。請縮小範圍。")
        return
    st.caption("日期篩選適用於日常明細與開始的課程。新舊延宕設計分列；先導研究建議選擇新課程 ID 篩選。延宕依學生與課程篩選，並以授權範圍完整歷程追查初期表現。")
    links, tables = data["links"],data["tables"]
    if page == PAGES[0]:
        st.subheader("學生 × 課次")
        st.dataframe(data["course"])
        st.subheader("首次提取與未達標")
        st.dataframe(tables["acquisition"])
        st.dataframe(tables["target_curve"])
        st.caption("命中曲線保留有觀測但未命中的個案。無作答及無法確認次序的個案另列。")
        st.subheader("每日首次全對輪次")
        st.dataframe(data["rounds"])
        st.subheader("延宕出席與試卷狀態")
        st.dataframe(data["tests"])
    elif page == PAGES[1]:
        st.subheader("逐詞字卡複習（翻面、播放請求、停留時間）")
        st.dataframe(data["cards"])
        st.subheader("逐事件日常作答")
        st.dataframe(data["events"])
        st.subheader("各版本答案鍵")
        st.dataframe(data["words"])
        st.subheader("正式延宕作答與再次接觸")
        st.dataframe(links)
    elif page == PAGES[2]:
        st.dataframe(tables["category_practice"])
        st.subheader("詞性 × 題型")
        st.dataframe(tables["pos_practice"])
        st.subheader("目標詞保留率與可接受答案正確率")
        st.caption("首次正式提交的題數為分母，期限內與補測分開。已交卷的空白題計入分母。缺考排除。")
        if links:
            st.dataframe(tables["category_delayed"])
            st.dataframe(tables["pos_delayed"])
        else:
            st.info("延宕保留率：資料不足")
    elif page == PAGES[3]:
        st.dataframe(retrieval_stats(data["events"]))
        st.subheader("初期表現、提取成本與延宕結果")
        st.dataframe(data["initial"])
        if links:
            st.dataframe(links)
            st.caption("相關係數依期限內／補測分列，只用完整配對題。少於三題或無變異時留空；同一學生與生詞可重複，僅作探索。")
            st.dataframe(tables["associations"])
            st.subheader("不同練習次數與間隔的延宕保留")
            st.caption("分組比較，並非因果估計。0＝沒有觀測到提取，不代表從未練習。近期連續首答以有判分填空的日期計算，無明確首答不視為正確。")
            st.dataframe(tables["spacing_retention"])
            st.subheader("累計練習經過時間與延宕保留")
            st.caption("每學生每課只計一次：依有詞事件所記工作階段最大經過時間合計（分鐘）；先導研究限進課與複習週、排除測驗日。非專注時間或逐詞耗時，可能低估；有缺漏者分列。平均保留率以學生×課次為單位。")
            st.dataframe(tables["time_retention"])
            with st.expander("學生 × 課次：時間與延宕明細"):
                st.dataframe(data["time_rows"])
        else:
            st.info("延宕關聯：資料不足")
        st.caption("空白指標表示資料不足。混合來源的同日作答及缺漏序號會影響可辨識的初期指標。")
    else:
        st.caption("研究 ZIP 移除原始學生代碼、正式作答文字與絕對時間。課程、生詞和間隔仍應按研究資料管理。")
        references = {event_id for row in links for event_id in row["interim_practice_event_ids"]}
        references.update(event_id for row in links for event_id in row["boundary_time_uncertain_event_ids"])
        references.update(event_id for row in links for event_id in row.get("prior_practice_event_ids",[]))
        references.update(event_id for row in links for event_id in row.get("last_lesson_practice_event_ids",[]))
        references.update(row["initial_event"] for row in links if row.get("initial_event"))
        references.update(row["first_correct_event"] for row in links if row.get("first_correct_event"))
        export_ids = references | {row["event_id"] for row in data["events"]}
        export_events = list(({row["event_id"]:row for row in data["history"] if row["event_id"] in export_ids} | {row["event_id"]:row for row in data["events"]}).values())
        st.download_button("下載去識別化研究 ZIP", export_zip(links, export_events, data["tests"],tables,data["initial"],data["rounds"],data["course"],data["cards"],data["time_rows"]),
                           "vocab-research.zip", "application/zip")
