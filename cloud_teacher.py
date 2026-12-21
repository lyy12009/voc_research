"""Server-side teacher identity, repository and publication boundary."""
import json
import io
import zipfile
import re
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory

from core import TEXT_PARTS, unique_words

KEY = re.compile(r"[A-Za-z0-9_.-]{1,90}")
SAFE_BRANCH = re.compile(r"codex/vocab-cloud-test-[a-z0-9-]+")


def principal(claims, expected_issuer):
    issuer = claims.get("iss")
    subject = claims.get("sub")
    if expected_issuer and issuer == expected_issuer and isinstance(subject, str) and 0 < len(subject) <= 255:
        return issuer, subject
    raise PermissionError("登入身分不符合教師端設定")


def enrollment_subject(claims, identity, settings):
    """Display enrollment information only to the verified isolated test account."""
    email = settings.get("enrollment_email")
    if (settings.get("project_url") == "https://pcqzkpuxolmfvcfvwxyg.supabase.co"
            and identity[0] == "https://accounts.google.com" and isinstance(email, str) and email
            and claims.get("email_verified") is True and claims.get("email") == email
            and not settings.get("dsn")):
        return identity[1]
    return None


def verify_pooler(settings, project_url):
    match = re.fullmatch(r"https://([a-z0-9-]+)\.supabase\.co/?", project_url)
    if (not match or settings.get("sslmode") != "verify-full"
            or not re.fullmatch(r"[a-z0-9.-]+\.pooler\.supabase\.com", settings.get("host", ""))
            or settings.get("hostaddr")
            or settings.get("port", "5432") != "5432"
            or settings.get("user") != f"vocab_teacher_web.{match[1]}"
            or settings.get("dbname") != "postgres"):
        raise ValueError("Restricted TLS session pooler required")


class PublicationConflict(RuntimeError):
    """An immutable course version already contains different data."""


class TeacherStore:
    def __init__(self, dsn, identity, project_url, ssl_root_cert_pem=None):
        self.dsn = dsn
        self.identity = identity
        self.project_url = project_url
        self.ssl_root_cert_pem = ssl_root_cert_pem

    def enroll_question_teacher(self, verified_email):
        return self._query("select vocab_teacher.enroll_question_teacher(%s, %s, %s)", (), verified_email, text_payload=True)

    def accounts(self, operation, payload=None):
        return self._query("select vocab_teacher.manage_accounts(%s, %s, %s, %s)", (operation,), payload)

    def local_admin(self, operation, payload=None):
        return self._query("select vocab_teacher.local_teacher_admin(%s, %s, %s, %s)", (operation,), payload)

    def call(self, action, payload=None):
        return self._query("select vocab_teacher.request(%s, %s, %s, %s)", (action,), payload)

    def drafts(self):
        return self._query("select vocab_teacher.draft_catalog(%s, %s, %s)", (), {})

    def four_stage_ready(self):
        return self._query("select vocab_teacher.four_stage_ready(%s, %s, %s)", (), {})

    def research(self, filters):
        return self._query("select vocab_teacher.research(%s, %s, %s)", (), filters)

    def study_metadata(self, filters):
        return self._query("select vocab_teacher.study_metadata(%s, %s, %s)", (), filters)

    def delayed(self, payload):
        return self._query("select vocab_teacher.delayed(%s, %s, %s)", (), payload)

    def _query(self, statement, arguments, payload, *, text_payload=False):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        from psycopg.types.json import Jsonb

        try:
            settings = conninfo_to_dict(self.dsn)
            verify_pooler(settings, self.project_url)
            with ExitStack() as stack:
                options = {"connect_timeout": 5}
                if self.ssl_root_cert_pem:
                    if not isinstance(self.ssl_root_cert_pem, str) or not self.ssl_root_cert_pem.lstrip().startswith("-----BEGIN CERTIFICATE-----"):
                        raise ValueError("Invalid CA")
                    directory = stack.enter_context(TemporaryDirectory(prefix="vocab-ca-"))
                    certificate = Path(directory) / "supabase-ca.pem"
                    certificate.write_text(self.ssl_root_cert_pem, encoding="ascii")
                    options["sslrootcert"] = str(certificate)
                connection = stack.enter_context(closing(psycopg.connect(self.dsn, **options)))
                with connection.transaction():
                    return connection.execute(
                        statement, (*self.identity, *arguments, payload if text_payload else Jsonb(payload or {})),
                    ).fetchone()[0]
        except psycopg.Error as error:
            messages = {
                "teacher_denied": "此帳號沒有教師權限",
                "teacher_account_exists": "有教師帳號已存在，整批未建立，既有帳號不變",
                "invalid_teacher_account": "教師帳號格式或數量不符（8–32 字元、小寫英數及底線或連字號）",
                "invalid_teacher_class": "請選擇管理者所屬的有效班級",
                "invalid_teacher_date": "請選擇最多31天的日期範圍",
                "student_already_exists": "有學號已存在，整批未匯入，既有密碼保持不變",
                "invalid_student_file": "學生欄位格式或筆數不符",
                "invalid_invite": "請輸入有效 Google 電子郵件",
                "revision_conflict": "已有較新的修訂，請重新載入後再編輯",
                "resource_conflict": "代碼或版本已存在，原有資料保留",
                "invalid_delayed_date": "日期不符研究排程，或補測日期無效",
                "invalid_delayed_version": "請先發布該課的全課第四週延宕版本，並核對進課週",
                "delayed_assignment_conflict": "已有不同、已施測或已過期的安排；原始紀錄保留",
                "publication_conflict": "此版本已綁定不同內容，請使用新的版本號",
            }
            reason = error.diag.message_primary
            if reason == "teacher_denied":
                raise PermissionError(messages[reason]) from None
            if reason == "publication_conflict":
                raise PublicationConflict(messages[reason]) from None
            raise RuntimeError(messages.get(reason, "Supabase 操作未確認，請核對設定並重試")) from None
        except ValueError:
            raise RuntimeError("請使用相同專案、受限帳號及憑證驗證的 Supabase Session Pooler") from None


def read_import(raw, kind):
    if len(raw) > 2_000_000:
        raise ValueError("匯入檔案上限為 2 MB")
    if raw.startswith(b"PK"):
        if kind != "book":
            raise ValueError("教材庫 ZIP 僅能用於原教材匯入")
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                inf = archive.infolist()
                if len(inf) != 1 or inf[0].filename != "teacher_book.json" or inf[0].file_size > 2_000_000:
                    raise ValueError("教材庫 ZIP 只允許 teacher_book.json，解壓上限為 2 MB")
                raw = archive.read(inf[0])
        except (zipfile.BadZipFile, RuntimeError, OSError):
            raise ValueError("教材庫 ZIP 無法讀取") from None
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, ValueError):
        raise ValueError("請使用 UTF-8 JSON") from None
    if kind == "book":
        if not isinstance(doc, list) or not doc or any(
            not isinstance(lesson, dict) or "冊" not in lesson or "課" not in lesson
            or any(not isinstance(lesson.get(part, ""), str)
                   or not isinstance(lesson.get(part + "生詞", []), list) for part in TEXT_PARTS)
            for lesson in doc
        ):
            raise ValueError("教材須包含冊、課及課文格式")
    elif not isinstance(doc, dict) or not isinstance(doc.get("meta"), dict) or not isinstance(doc.get("rows"), list) or any(
        not isinstance(row, dict) for row in doc["rows"]
    ):
        raise ValueError("草稿須包含 meta 與 rows")
    return doc


def new_draft(lesson, parts):
    return {"lesson": {"冊": lesson["冊"], "課": lesson["課"]}, "rows": unique_words(lesson, parts),
            "meta": {"id": "", "version": "v1", "title": "", "practiceStages": "four_stage_v1"}}


def validated_publication(settings):
    branch = settings.get("test_branch", "")
    url = settings.get("project_url", "").rstrip("/")
    key = settings.get("publishable_key", "")
    if not SAFE_BRANCH.fullmatch(branch):
        raise ValueError("目前只允許發布到專用測試分支")
    if not re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co", url) or not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key):
        raise ValueError("請設定測試 Supabase URL 與 publishable key")
    return branch, {"projectUrl": url, "publishableKey": key}
