import unittest
from datetime import date, timedelta

from weekly_plan import build_scheduled, delayed_packet, pending_rows, schedule_summary, selected_rows, slot_date, week4_range
from delayed_metrics import delayed_links
from test_delayed import event


class WeeklyPlanTests(unittest.TestCase):
    start = date(2026,12,7)
    lesson = {"冊":1,"課":3}
    meta = {"id":"PILOT_L3","version":"v1","title":"第三課"}
    rows = [{"word":w, "meanings":{"en":f"meaning-{i}"},"sentence":f"＿＿！第{i}題",
             "intro_day":i,"review_until":4-i,"category":"textbook"}
            for i,w in enumerate("甲乙丙丁戊")]

    def test_increasing_decreasing_unequal_review_and_full_delayed(self):
        counts = [r["生詞數"] for r in schedule_summary(self.rows, self.start)]
        self.assertEqual(counts,[1,2,3,4,5,5,4,3,2,1])
        self.assertEqual([r["word"] for r in selected_rows(self.rows,9)],["甲"])
        self.assertEqual(week4_range(self.start),(date(2026,12,28),date(2027,1,1)))
        self.assertEqual(slot_date(self.start,5),date(2026,12,14))
        _, fri, private = build_scheduled(self.lesson,self.rows,self.meta,self.start,4)
        _, mon, _ = build_scheduled(self.lesson,self.rows,self.meta,self.start,5)
        _, delayed, key = build_scheduled(self.lesson,self.rows,self.meta,self.start,"delayed")
        self.assertEqual([w["id"] for w in fri["words"]],[w["id"] for w in mon["words"]])
        self.assertEqual([w["id"] for w in delayed["words"]],[w["id"] for w in fri["words"]])
        self.assertEqual(fri["id"],delayed["id"])
        self.assertEqual(private["practiceDate"],"2026-12-11")
        self.assertIsNone(key["practiceDate"])
        self.assertEqual(key["scheduleRole"],"delayed")
        self.assertEqual(key["version"],"v1-w4")
        self.assertNotIn("accepted",delayed["words"][0])

    def test_front_loaded_actual_teaching_and_late_supplements(self):
        rows = [row | {"intro_day":day} for row, day in zip(self.rows,[0,1,1,1,3])]
        rows[-1]["category"] = "supplement"
        summary = schedule_summary(rows,self.start)[:5]
        self.assertEqual([r["當日新增"] for r in summary],[1,3,0,1,0])
        self.assertEqual([r["生詞數"] for r in summary],[1,4,4,5,5])
        pending = rows + [{"word":"未教","included":True}]
        self.assertEqual(len(pending_rows(pending)),1)
        errors, tue, _ = build_scheduled(self.lesson,pending,self.meta,self.start,1)
        self.assertFalse(errors)
        self.assertEqual(len(tue["words"]),4)
        for slot in (4,5,"delayed"):
            errors, public, private = build_scheduled(self.lesson,pending,self.meta,self.start,slot)
            self.assertTrue(errors)
            self.assertIsNone(public)
            self.assertIsNone(private)
        pending[-1]["included"]=False
        errors, fri, _ = build_scheduled(self.lesson,pending,self.meta,self.start,4)
        self.assertFalse(errors)
        self.assertEqual(len(fri["words"]),5)

    def test_week4_flexible_date_and_no_implicit_week3(self):
        packet = delayed_packet(["S1","S2","S1"],"PILOT_L3","v1-w4",self.start,date(2026,12,31))
        self.assertEqual(packet["end_date"],"2026-12-11")
        self.assertEqual(packet["regular_test_date"],"2026-12-31")
        self.assertEqual(packet["students"],["S1","S2"])
        with self.assertRaises(ValueError):
            delayed_packet(["S1"],"C","v",self.start,date(2026,12,25))
        with self.assertRaises(ValueError):
            build_scheduled(self.lesson,self.rows,self.meta,self.start+timedelta(days=1),0)

    def test_actual_last_practice_separates_other_course_and_post_review(self):
        assessment = {"student_code":"PRIVATE_STUDENT","course_id":"C","course_version":"v1-w4",
                      "end_date":"2026-12-11","regular_test_date":"2026-12-31","test_date":"2026-12-31",
                      "submitted_at":"2026-12-31T14:00:00+08:00"}
        answer = assessment | {"word_id":"W1","target_hit":True,"correct_server":True,"is_makeup":False}
        records = [event("a","2026-12-07",1,False,False),event("b","2026-12-14",1,True,True),
                   event("c","2026-12-18",1,True,True),event("d","2026-12-22",1,True,True)|{"course_id":"OTHER"},
                   event("e","2026-12-31",1,True,True)|{"received_at":"2026-12-31T16:00:00+08:00"}]
        r = delayed_links([assessment],[answer],records)[0]
        self.assertEqual(r["actual_retention_days"],13)
        self.assertEqual(r["prior_retrievals"],3)
        self.assertEqual(r["intervening_other_course_retrievals"],1)
        self.assertTrue(r["same_day_exposure_uncertain"])
        self.assertEqual(r["post_review_retrievals"],0)
        self.assertEqual(r["last_lesson_practice_date"],"2026-12-18")


if __name__ == "__main__":
    unittest.main()
