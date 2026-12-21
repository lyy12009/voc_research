import io, unittest
from zipfile import ZipFile
from spacing_metrics import cross_day_first, spacing_bands, course_time_retention, time_bands
from research_ui import export_zip
from local_teacher import recommendation
from test_delayed import event

class SpacingTests(unittest.TestCase):
    def test_review_advice_coverage_and_class_denominator(self):
        row={"paired_n":18,"paired_correct":17,"cloze_n":18,"cloze_correct":17}
        self.assertEqual(recommendation(row,18)[1],"週一")
        self.assertEqual(recommendation(row|{"cloze_correct":12,"paired_n":0},18)[1],"週四或週五")
        self.assertEqual(recommendation(row|{"paired_n":17,"paired_correct":16},18)[1],"週二或週三")
        self.assertEqual(recommendation(row|{"cloze_n":3,"cloze_correct":3,"paired_n":3,"paired_correct":3},18)[0],"資料不足，先保留")
        self.assertEqual(recommendation(row|{"paired_n":2,"paired_correct":2},18)[0],"資料不足，先保留")

    def test_streak_and_gap_not_same_day_retries(self):
        a=event("a","2026-11-01",1,True,True)|{"first_attempt":"true"}
        b=event("b","2026-11-03",1,False,False)|{"first_attempt":"true"}
        retry=event("r","2026-11-03",2,True,True)|{"first_attempt":"false"}
        c=event("c","2026-11-06",1,True,True)|{"first_attempt":"true"}
        self.assertEqual(cross_day_first([retry,c,b,a]),{"prior_explicit_first_days":3,"prior_latest_first_streak":1,"prior_latest_gap_days":3})
        self.assertIsNone(cross_day_first([a,c|{"first_attempt":None}])["prior_latest_first_streak"])
        self.assertIsNone(cross_day_first([a,c,c|{"event_id":"duplicate"}])["prior_latest_first_streak"])
        self.assertEqual(cross_day_first([a,c])["prior_latest_first_streak"],2)

    def test_time_once_per_student_course_with_missing_and_pilot_window(self):
        tests=[{"student_code":"PRIVATE_STUDENT","course_id":"C","end_date":"2026-11-06",
            "regular_test_date":"2026-11-23","test_date":"2026-11-23"}]
        base={"student_code":"PRIVATE_STUDENT","course_id":"C","course_version":"v1","word_id":"W1",
              "is_makeup":False,"schedule_protocol":"week4","target_hit":True,"correct_server":True,
              "prior_retrievals":2,"prior_latest_first_streak":2}
        rows=[base,base|{"word_id":"W2","target_hit":False}]
        a=event("a","2026-11-03",1,True,True)|{"elapsed_session_ms":"600000"}
        b=a|{"event_id":"b","word_id":"W2","elapsed_session_ms":"900000"}
        c=event("c","2026-11-10",1,True,True)|{"elapsed_session_ms":"1200000"}
        out=event("out","2026-11-20",1,True,True)|{"elapsed_session_ms":"99900000"}
        testday=event("test","2026-11-23",1,True,True)|{"elapsed_session_ms":"99900000"}
        data=course_time_retention(rows,tests,[a,b,c,out,testday])
        self.assertEqual(len(data),1);self.assertEqual(data[0]["observed_elapsed_minutes"],35)
        self.assertEqual(data[0]["observed_sessions"],2);self.assertEqual(data[0]["target_retention"],.5)
        self.assertEqual(time_bands(data)[0]["minutes_band"],"20–<40")
        self.assertEqual(time_bands(data)[0]["mean_student_course_target_retention"],.5)
        missing=course_time_retention(rows,tests,[a,c|{"elapsed_session_ms":None}])
        self.assertFalse(missing[0]["all_observed_sessions_timed"])
        self.assertEqual(time_bands(missing)[0]["minutes_band"],"資料不足／部分缺漏")
        compare=[r for r in spacing_bands(rows) if r["measure"]=="prior_retrievals"]
        self.assertEqual(compare[0]["target_retention"],.5)
        with ZipFile(io.BytesIO(export_zip([],[],[],tables={"spacing_retention":compare,"time_retention":time_bands(data)},time_rows=data))) as z:
            self.assertIn("course_time_detail.csv",z.namelist())
            for name in ("course_time_detail.csv","spacing_retention.csv","time_retention.csv"):
                self.assertNotIn(b"PRIVATE_STUDENT",z.read(name))
                self.assertTrue(z.read(name))
