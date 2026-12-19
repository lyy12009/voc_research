import unittest

from student_roster import parse_school_ids


class InitialRosterTests(unittest.TestCase):
    def test_roster_preserves_leading_zeros_and_derives_initial_pins(self):
        rows = parse_school_ids(" 測試班 ", "00123456\n00123457，00123458")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], {"class_name": "測試班", "student_code": "00123456", "password": "00123456"})
        self.assertEqual([r["student_code"] for r in rows], [r["password"] for r in rows])

    def test_rejects_missing_class_short_id_duplicates_and_blank_roster(self):
        for group, codes in (("", "00123456"), ("班", "1234567"),
                             ("班", "00123456\n00123456"), ("班", "")):
            with self.subTest(group=group, codes=codes), self.assertRaises(ValueError):
                parse_school_ids(group, codes)


if __name__ == "__main__":
    unittest.main()
