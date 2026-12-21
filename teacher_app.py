"""Authenticated Streamlit teacher workspace."""
import hashlib
import json
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from pathlib import Path

import streamlit as st
from streamlit.components.v1 import html

import github_publish
from cloud_teacher import KEY, PublicationConflict, TeacherStore, enrollment_subject, new_draft, principal, read_import, validated_publication
from core import TEXT_PARTS, accepted_answers, sentence_candidates, validate_and_build
from preview import preview_html
from research_metrics import CATEGORIES
from research_ui import render as research_workspace
from local_teacher import LocalTeacherStore, SESSION_KEY, login as local_login, logout as local_logout, practice_records
from weekly_plan import pending_rows, DAYS, SLOTS, build_scheduled, schedule_summary, slot_date, week4_range
from vocab_catalog import CATALOG_KEY, build_rows, catalog_words, missing_fields, parse_words

ROOT = Path(__file__).resolve().parent
ASSETS = {ROOT / path: path for path in github_publish.ASSETS}


def controls():
    st.title("VocabResearch 教師端")
    try:
        settings = st.secrets["teacher"]
    except (FileNotFoundError, KeyError):
        st.info("教師端尚未設定")
        st.stop()

    if not st.user.is_logged_in:
        token = st.session_state.get(SESSION_KEY)
        if token:
            try:
                store = LocalTeacherStore(settings, token)
            except (PermissionError, RuntimeError) as error:
                st.session_state.pop(SESSION_KEY, None)
                for key in list(st.session_state):
                    if key.startswith("teacher_"):
                        del st.session_state[key]
                st.warning("教師帳號登入已失效，請重新登入。")
            else:
                identity = ("local", store.profile["username"])
                if st.session_state.get("teacher_identity") != identity:
                    for key in list(st.session_state):
                        if key.startswith("teacher_"):
                            del st.session_state[key]
                    st.session_state["teacher_identity"] = identity
                st.sidebar.caption(f"出題教師：{store.profile['username']}")
                if st.sidebar.button("教師帳號登出"):
                    local_logout(store)
                return settings, store, True
        local_login(settings)
        st.button("教師登入", on_click=lambda: st.login(), help="原有 Google 教師／管理者登入")
        st.stop()
    old_token = st.session_state.pop(SESSION_KEY, None)
    if old_token:
        try:
            LocalTeacherStore(settings, old_token).call("logout")
        except (PermissionError, RuntimeError):
            pass
    st.sidebar.button("教師登出", on_click=st.logout)
    try:
        identity = principal(st.user, settings.get("issuer"))
        enrollment = enrollment_subject(st.user, identity, settings)
        if enrollment:
            st.info("正在核對測試教師身分。教師權限尚未開通。")
            st.code(enrollment)
            st.stop()
        store = TeacherStore(settings.get("dsn", ""), identity, settings.get("project_url", ""), settings.get("ssl_root_cert_pem"))
        question_only = (identity[0] == "https://accounts.google.com" and st.user.get("email_verified") is True
                         and isinstance(st.user.get("email"), str)
                         and store.enroll_question_teacher(st.user.get("email")))
        store.call("authorize")
    except (PermissionError, RuntimeError) as error:
        st.error(str(error))
        st.stop()

    if st.session_state.get("teacher_identity") != identity:
        for key in list(st.session_state):
            if key.startswith("teacher_"):
                del st.session_state[key]
        st.session_state["teacher_identity"] = identity
    return settings, store, question_only


def read_document(store, kind, name):
    return store.call("read", {"kind": kind, "name": name})


def save_document(store, kind, name, document, expected):
    if not KEY.fullmatch(name):
        raise ValueError("名稱限英數、句點、底線或連字號，最多 90 字元")
    return store.call("save", {"kind": kind, "name": name, "document": document, "expected": expected})


def imports(store):
    st.caption("只需在初次建置或教材更新時匯入；日常出題直接選冊課與生詞。")
    with st.form("teacher_import"):
        kind = st.selectbox("匯入類型", ["book", "draft"], format_func=lambda x: "私人教材庫 ZIP／原教材 JSON" if x == "book" else "既有草稿 JSON")
        name = st.text_input("私人檔案名稱", value="DANGDAI_57_catalog")
        file = st.file_uploader("選擇教材庫或草稿", type=["zip","json"])
        confirmed = st.checkbox("我已確認檔案可儲存於本環境")
        if st.form_submit_button("匯入私人檔案"):
            if not file or not confirmed:
                st.warning("請選擇檔案並確認存放環境")
            else:
                doc = read_import(file.getvalue(), kind)
                revision = save_document(store, kind, name, doc, 0)
                st.success(f"已匯入修訂 {revision}")


def test_draft(name):
    return name.upper().startswith("IT_") or name.lower().startswith("oidc-qa-")


def draft_labels(store, include_tests=False):
    records = store.drafts()
    labels = {"": "選擇已儲存課程"}
    for record in records:
        name = record["name"]
        if test_draft(name) and not include_tests:
            continue
        title = str(record.get("title") or "").strip()
        caption = " ".join(str(record.get(k) or "").strip() for k in ("book", "lesson")).strip()
        date_label = record.get("saved_date") or "日期未記錄"
        display = "｜".join(x for x in (caption, title, str(date_label)) if x) or name
        labels[name] = ("【測試】" if test_draft(name) else "") + display + "（" + name + "）"
    return labels


def word_checklist(label, options, key, default=True):
    st.markdown(f"**{label}**")
    if not options:
        st.caption("目前沒有可選生詞。")
        return []
    keys = {word: f"{key}_{hashlib.sha256(word.encode()).hexdigest()[:12]}" for word in options}
    def set_all(value):
        for widget_key in keys.values():
            st.session_state[widget_key] = value
    a, b = st.columns(2)
    a.button("全選", key=key+"_all", on_click=set_all, args=(True,))
    b.button("取消全選", key=key+"_none", on_click=set_all, args=(False,))
    cols = st.columns(4)
    chosen = []
    for i, word in enumerate(options):
        if cols[i % 4].checkbox(word, value=default, key=keys[word]):
            chosen.append(word)
    st.caption(f"已選 {len(chosen)}／{len(options)} 詞")
    return chosen


def draft_picker(store):
    book_context = None
    with st.expander("開啟已儲存的課程草稿", expanded=True):
        include_tests = st.checkbox("顯示開發測試草稿", value=False)
        labels = draft_labels(store, include_tests)
        title = st.selectbox("開啟已儲存的課程草稿", list(labels), format_func=labels.get)
        if st.button("開啟草稿", disabled=not title):
            record = read_document(store, "draft", title)
            doc = record["document"]
            if "lesson" not in doc:
                parts = str(doc.get("lesson_key", "")).split("｜", 1)
                if len(parts) != 2:
                    raise ValueError("無法辨識舊版草稿的冊課")
                doc = {**doc, "lesson": dict(zip(("冊", "課"), parts))}
            st.session_state["teacher_editor"] = (title, record["revision"], doc)
            st.session_state["teacher_editor_epoch"] = st.session_state.get("teacher_editor_epoch", 0) + 1
    books = store.call("list", {"kind": "book"})
    if books:
        book = st.selectbox("教材", books)
        record = read_document(store, "book", book)
        lessons = record["document"]
        book_context = (book, lessons)
        volumes = list(dict.fromkeys(str(lesson["冊"]) for lesson in lessons))
        left, right = st.columns(2)
        volume = left.selectbox("冊次", volumes)
        available = [lesson for lesson in lessons if str(lesson["冊"]) == volume]
        index = right.selectbox("課次", list(range(len(available))), format_func=lambda i: str(available[i]["課"]))
        lesson = available[index]
        parts = st.multiselect("課文節次", TEXT_PARTS, default=list(TEXT_PARTS))
        options = catalog_words(lesson, parts)
        chooser_key = hashlib.sha256(json.dumps([book,volume,index,parts],ensure_ascii=False).encode()).hexdigest()[:12]
        chosen = word_checklist("選擇本課生詞", options, f"teacher_vocab_selection_{chooser_key}")
        extra = st.text_area("補充生詞（每行一詞，也可用逗號分隔）",
                             key=f"teacher_vocab_supplement_{chooser_key}")
        st.caption("自動填入拼音、越南語優先的詞義及可擷取的填空句；缺漏由教師補充。")
        if st.button("產生練習題", disabled=not chosen and not parse_words(extra)):
            doc = new_draft(lesson, parts)
            doc["rows"] = build_rows(lesson, parts, chosen, parse_words(extra), lessons)
            doc["catalog_origin"] = {"book":book, "冊":lesson["冊"],"課":lesson["課"],"parts":parts}
            if CATALOG_KEY in lesson:
                course = lesson.get("course_id") or f"B{volumes.index(volume)+1:02d}_L{index+1:02d}"
                doc["meta"].update({"id":"PILOT_"+course,"title":f"{volume} {lesson['課']}", "weekly_plan":True})
                doc["draft_label"] = "PILOT_"+course
            st.session_state["teacher_editor"] = ("", 0, doc)
            st.session_state["teacher_editor_epoch"] = st.session_state.get("teacher_editor_epoch", 0) + 1
    else:
        st.info("尚無私人教材庫。請至「教材庫維護」一次匯入教材庫 ZIP，之後即可下拉選課。")
    with st.expander("進階：建立非課本自編教材"):
        st.caption("只用於不依教材庫從零製作自編詞彙；一般課程不需使用。")
        if st.button("建立空白草稿"):
            st.session_state["teacher_editor"] = ("", 0, new_draft({"冊": "", "課": ""}, []))
            st.session_state["teacher_editor_epoch"] = st.session_state.get("teacher_editor_epoch", 0) + 1
    return book_context


def publish(store, settings, public, private):
    if public.get("practiceStages") == "four_stage_v1" and not store.four_stage_ready():
        raise ValueError("四階段資料庫尚未完成升級，暫停發布以保護研究紀錄。")
    branch, config = validated_publication(settings)
    token = settings.get("github_token")
    if not token:
        raise ValueError("尚未設定測試發布憑證")
    digest = hashlib.sha256(github_publish.encode_json(public)).hexdigest()
    packet = {"document": private, "manifest": {"sha256": digest, "branch": branch, "backend": config["projectUrl"]}}
    try:
        store.call("course", packet)
    except PublicationConflict:
        if any(word.get("part_of_speech") for word in private["words"]):
            raise
        # The bridge verifies the immutable manifest and every legacy private field.
        legacy = private | {"words": [{key: value for key, value in word.items() if key != "category"}
                                      for word in private["words"]]}
        store.call("course", packet | {"document": legacy})
    st.info("Supabase 私人答案鍵已確認。若 GitHub 階段失敗，請用相同版本及內容重試。")
    path, _ = github_publish.publish(token, public, ASSETS, config, branch)
    st.success(f"已發布至測試分支的 {path}")


def editor(store, settings):
    book_context = draft_picker(store)
    entry = st.session_state.get("teacher_editor")
    if entry is None:
        return
    previous_name, revision, document = entry
    epoch = st.session_state["teacher_editor_epoch"]

    def input_text(label, value, suffix, multiline=False):
        widget = st.text_area if multiline else st.text_input
        return widget(label, value=str(value or ""), key=f"teacher_{epoch}_{suffix}")

    name = input_text("草稿名稱", document.get("draft_label") or previous_name, "name")
    lesson = {field: input_text(field, document["lesson"].get(field), field) for field in ("冊", "課")}
    meta = {**document["meta"]}
    if meta.get("practiceStages") != "four_stage_v1":
        if st.checkbox("升級為四階段練習（新版本使用）", value=False, key=f"teacher_{epoch}_four_stage"):
            meta["practiceStages"] = "four_stage_v1"
    if meta.get("practiceStages") == "four_stage_v1":
        st.caption("四階段：翻面字卡 → 語音與漢字配對 → 母語詞義配對 → 情境填空。越南語必填，其他語言選填。")
    labels = {"id": "課程 ID", "version": "教材版本", "title": "課程名稱"}
    for field, label in labels.items():
        meta[field] = input_text(label, meta.get(field), field)
    scheduled = st.checkbox("先導研究：跨週累進練習與第四週延宕", value=bool(meta.get("weekly_plan")),
                            key=f"teacher_{epoch}_weekly")
    meta["weekly_plan"] = scheduled
    if scheduled:
        today = datetime.now(ZoneInfo("Asia/Taipei")).date()
        initial = date.fromisoformat(meta["week_start"]) if meta.get("week_start") else today - timedelta(days=today.weekday())
        start = st.date_input("本課進課週週一", value=initial, key=f"teacher_{epoch}_week_start")
        meta["week_start"] = start.isoformat()
        st.caption("按實際授課日納入詞彙；不做平均分配。教完主要生詞後可以連續數日維持相同詞組，再隨堂補充。")
        options = list(range(len(document["rows"])))
        # Bulk controls run as callbacks before per-word widgets are created on the next rerun.
        chosen = st.multiselect("批次選擇本次已教生詞", options,
            format_func=lambda i: f"{i+1}｜{document['rows'][i].get('word', '') or '未命名補充詞'}",
            key=f"teacher_{epoch}_bulk_words")
        taught_day = st.selectbox("這批生詞實際授課日", range(5), format_func=lambda i: DAYS[i],
            key=f"teacher_{epoch}_bulk_intro_day")
        def assign_intro():
            for i in chosen:
                st.session_state[f"teacher_{epoch}_{i}_intro"] = taught_day
        st.button("批次指定授課日", on_click=assign_intro, disabled=not chosen,
            key=f"teacher_{epoch}_bulk_assign_intro")
        with st.expander("批次調整第二週複習保留日"):
            st.caption("依班級生詞學習歷程選詞；全部已教詞在第二週週一出現，之後由教師逐日刪減。這只調整尚未發布的複習版本，不刪除生詞或既有作答資料。")
            review_words = st.multiselect("批次選擇要調整複習的生詞", options,
                format_func=lambda i: f"{i+1}｜{document['rows'][i].get('word', '') or '未命名補充詞'}",
                key=f"teacher_{epoch}_bulk_review_words")
            review_day = st.selectbox("這批生詞第二週保留至", range(5), format_func=lambda i: DAYS[i],
                key=f"teacher_{epoch}_bulk_review_day")
            def assign_review():
                for i in review_words:
                    st.session_state[f"teacher_{epoch}_{i}_review"] = review_day
            st.button("批次指定複習保留日", on_click=assign_review, disabled=not review_words,
                key=f"teacher_{epoch}_bulk_assign_review")
    rows = []
    for index, original in enumerate(document["rows"]):
        with st.expander(f"生詞 {index + 1} {original.get('word', '')}"):
            row = dict(original)
            row["included"] = st.checkbox("納入練習", value=bool(row.get("included", True)), key=f"teacher_{epoch}_{index}_included")
            for field, label in {"word": "生詞", "pinyin": "拼音", "sentence": "填空句"}.items():
                row[field] = input_text(label, row.get(field), f"{index}_{field}")
            source = row.get("meanings")
            source = source if isinstance(source, dict) else {}
            row["meanings"] = {language: input_text(label, source.get(language), f"{index}_{language}")
                               for language, label in (("vi", "越南語"), ("en", "英語"), ("id", "印尼語"))}
            categories = list(CATEGORIES)[:-1]
            stored_category = row.get("category") or "unknown"
            if stored_category not in categories:
                categories.append(stored_category)
            row["category"] = st.selectbox("生詞類別", categories, index=categories.index(stored_category),
                                          format_func=lambda value: CATEGORIES.get(value, value),
                                          key=f"teacher_{epoch}_{index}_category")

            row["part_of_speech"] = st.text_input("詞性（教師確認，選填）", value=str(row.get("part_of_speech") or ""),
                                                 max_chars=40, key=f"teacher_{epoch}_{index}_pos")
            row["accepted"] = input_text("其他可接受答案（選填，每行一個）",
                                         "\n".join(accepted_answers(row.get("accepted"))), f"{index}_accepted", True)
            if scheduled:
                a, b = st.columns(2)
                with a:
                    choices = [None, *range(5)]
                    row["intro_day"] = st.selectbox("實際授課日", choices, index=choices.index(row.get("intro_day")),
                        format_func=lambda x: "尚未教／未指定" if x is None else DAYS[x],
                        key=f"teacher_{epoch}_{index}_intro")
                with b:
                    row["review_until"] = st.selectbox("第二週保留至", range(5), index=int(row.get("review_until", 0)),
                        format_func=lambda x: DAYS[x], key=f"teacher_{epoch}_{index}_review")
            rows.append(row)
    updated = {**document, "lesson": lesson, "rows": rows, "meta": meta, "draft_label":name}
    origin = document.get("catalog_origin") or {}
    source_lesson = {}
    source_lessons = []
    if origin.get("book"):
        if book_context and book_context[0] == origin["book"]:
            source_lessons = book_context[1]
        else:
            source_lessons = read_document(store,"book",origin["book"])["document"]
        source_lesson = next((l for l in source_lessons if l["冊"]==origin.get("冊") and l["課"]==origin.get("課")),{})
    existing_words = {row.get("word") for row in rows}
    remaining = [word for word in catalog_words(source_lesson) if word not in existing_words]
    with st.expander("追加已教教材詞／補充詞"):
        additional = word_checklist("追加本課未選教材生詞", remaining, f"teacher_{epoch}_additional", default=False)
        new_supplements = st.text_area("追加補充生詞（每行一詞）", key=f"teacher_{epoch}_extra")
        if st.button("自動產生追加詞題目", disabled=not additional and not parse_words(new_supplements)):
            added = build_rows(source_lesson, TEXT_PARTS, additional, parse_words(new_supplements), source_lessons)
            new_rows = [r for r in added if r["word"] not in existing_words]
            if not new_rows:
                st.warning("這些詞已在草稿內，未重複新增。")
            else:
                updated["rows"].extend(new_rows)
                st.session_state["teacher_editor"] = (previous_name, revision, updated)
                st.session_state["teacher_editor_epoch"] = epoch + 1
                st.rerun()
        if st.button("新增空白補充生詞"):
            updated["rows"].append({"category": "supplement"})
            st.session_state["teacher_editor"] = (previous_name, revision, updated)
            st.session_state["teacher_editor_epoch"] = epoch + 1
            st.rerun()
    selected = [r for r in rows if r.get("included",True)]
    need_review = [(r,missing_fields(r, vietnamese_only=meta.get("practiceStages") == "four_stage_v1")) for r in selected]
    if selected:
        st.subheader("自動產生的練習題")
        st.dataframe([{"生詞":r["word"],"拼音":r.get("pinyin",""),"英語":r["meanings"].get("en",""),
                       "越南語":r["meanings"].get("vi",""),"印尼語":r["meanings"].get("id",""),
                       "填空句":r.get("sentence",""),"待補欄位":"、".join(missing) or "無",
                       "來源":r.get("catalog_source","教師編輯")} for r,missing in need_review],
                      hide_index=True,height=min(340, max(130, 38*len(selected)+38)))
        missing_count=sum(bool(missing) for _,missing in need_review)
        if missing_count:
            st.warning(f"有 {missing_count} 個生詞尚有缺漏欄位，請展開該詞補充或校對。")
        st.caption("字卡、語音配對及詞義配對由生詞生成；填空句取自本課。越南語優先，其他語言選填；拼音及詞義請核對。")
    if st.button("儲存私人草稿"):
        saved = save_document(store, "draft", name, updated, revision if name == previous_name else 0)
        st.session_state["teacher_editor"] = (name, saved, updated)
        st.success(f"已儲存修訂 {saved}")
    if scheduled:
        if start.weekday() != 0:
            st.warning("請選擇實際進課週的週一")
            return
        st.dataframe(schedule_summary(rows, start), hide_index=True)
        pending = pending_rows(rows)
        if pending:
            st.info(f"尚有 {len(pending)} 個納入詞未指定實際授課日；先不列入每日練習。週五及後續測驗發布前請確認，未教到的詞可取消納入。")
        previous_labels = {k:v for k,v in draft_labels(store).items() if k != name}
        previous = st.selectbox("上一課草稿（選填，檢視本週新舊詞總量）", list(previous_labels), format_func=previous_labels.get,
                                key=f"teacher_{epoch}_previous")
        if previous:
            prev = read_document(store, "draft", previous)["document"]
            prev_start = prev.get("meta", {}).get("week_start")
            if not prev.get("meta", {}).get("weekly_plan") or prev_start != (start-timedelta(days=7)).isoformat():
                st.warning("所選草稿不是緊鄰本週的上一課排程。")
            else:
                new_counts = schedule_summary(rows, start)[:5]
                old_counts = schedule_summary(prev["rows"], prev_start)[5:]
                st.dataframe([{"日期": n["日期"], "本課累積生詞":n["生詞數"], "上課複習":o["生詞數"],
                                "合計":n["生詞數"]+o["生詞數"]} for n,o in zip(new_counts,old_counts)],hide_index=True)
        first, last = week4_range(start)
        st.caption(f"第四週延宕：{first} 至 {last}，教師另外指定其中一天。")
        slot = st.selectbox("本次發布版本", SLOTS, format_func=lambda i: "第四週全課延宕版本" if i == "delayed" else
                            f"{slot_date(start, i)}｜{'進課' if i < 5 else '複習'}")
        st.caption("每次發布一個日期的版本；每天僅能發布一個正式研究版本；請於發布前確認詞組。延宕版本不開放日常練習。")
        if st.checkbox("預覽學生練習"):
            preview_issues, preview, _ = build_scheduled(lesson, rows, meta, start, slot, preview=True)
            if not preview:
                for issue in preview_issues:
                    st.warning(issue)
            if preview:
                html(preview_html(preview, ROOT / "student"), height=560, scrolling=True)
        if st.button("登錄並發布所選研究版本"):
            problems, public, private = build_scheduled(lesson, rows, meta, start, slot)
            if problems:
                for problem in problems:
                    st.error(problem)
            else:
                publish(store, settings, public, private)
        return
    if st.checkbox("預覽學生練習"):
        _, preview, _ = validate_and_build(lesson["冊"], lesson, rows, meta, preview=True)
        html(preview_html(preview, ROOT / "student"), height=560, scrolling=True)
    if st.button("登錄並發布合成測試教材"):
        problems, public, private = validate_and_build(lesson["冊"], lesson, rows, meta)
        if problems:
            for problem in problems:
                st.error(problem)
        else:
            publish(store, settings, public, private)


def management(store, settings):
    with st.form("teacher_student", clear_on_submit=True):
        code = st.text_input("新學生代碼")
        pin = st.text_input("學生 PIN", type="password")
        if st.form_submit_button("建立測試學生"):
            store.call("student", {"code": code, "pin": pin})
            st.success("已確認學生帳號")
    if st.checkbox("查閱已登錄版本及練習紀錄"):
        versions = store.call("versions")
        st.dataframe(versions)
        sessions = store.call("practice")
        st.dataframe(sessions)
        selected = st.selectbox("作答明細", [""] + [session["session_id"] for session in sessions])
        if selected:
            st.dataframe(store.call("answers", {"name": selected}))
        if versions:
            index = st.selectbox("顯示管理版本", list(range(len(versions))),
                                 format_func=lambda i: f"{versions[i]['id']} / {versions[i]['version']}")
            visible = st.checkbox("在測試教材清單顯示", value=True)
            if st.button("更新測試版本顯示狀態"):
                branch, _ = validated_publication(settings)
                version = versions[index]
                file = version["id"] + "__" + version["version"] + ".json"
                store.call("can_manage_version", {"name": version["id"], "version": version["version"], "branch": branch})
                github_publish.set_visibility(settings.get("github_token"), file, visible, branch)
                store.call("visibility", {"name": version["id"], "version": version["version"], "branch": branch, "visible": visible})
                st.success("已確認測試版本顯示狀態")


settings, store, question_only = controls()
pages = {"建立練習題": editor}
if isinstance(store, LocalTeacherStore):
    pages["學生練習紀錄"] = practice_records
else:
    if not question_only:
        pages.update({"學生與研究紀錄": management, "研究資料與分析": research_workspace})
    pages["教材庫維護"] = imports
for tab, operation in zip(st.tabs(list(pages)), pages.values()):
    with tab:
        try:
            if operation is imports:
                operation(store)
            else:
                operation(store, settings)
        except (ValueError, RuntimeError, PermissionError) as error:
            st.error(str(error))
