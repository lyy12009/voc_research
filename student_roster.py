"""Prepare a private initial roster without storing a separate password file."""
import re


def parse_school_ids(class_name, school_ids):
    group = class_name.strip()
    if not 1 <= len(group) <= 80:
        raise ValueError("請輸入有效的班級名稱")
    codes = [value for value in re.split(r"[\s,，;；、]+", school_ids.strip()) if value]
    if not 1 <= len(codes) <= 500:
        raise ValueError("每批須包含 1 至 500 位學生")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{8,32}", code) for code in codes):
        raise ValueError("使用學號作初始密碼時，學號須為 8 至 32 碼英數、底線或連字號")
    if len(set(codes)) != len(codes):
        raise ValueError("輸入的學號有重複，請先核對名單")
    return [{"class_name": group, "student_code": code, "password": code} for code in codes]
