import csv
import io
import unittest
from zipfile import ZipFile

from core import validate_and_build
from research_metrics import card_stats, category_stats
from research_ui import export_zip

class FourStageRecords(unittest.TestCase):
    def test_vi_required_other_languages_optional_and_old_protocol_unchanged(self):
        row={"word":"甲","pinyin":"jiǎ","meanings":{"vi":"một"},"sentence":"這是＿＿的例子。"}
        meta={"id":"IT_1","version":"v1","title":"test","practiceStages":"four_stage_v1"}
        lesson={"冊":"一","課":"一"}
        errors,public,private=validate_and_build("test",lesson,[row],meta)
        self.assertEqual(errors,[])
        self.assertEqual(public["availableLanguages"],["vi"])
        self.assertEqual(public["practiceStages"],private["practiceStages"])
        self.assertTrue(validate_and_build("test",lesson,[row|{"meanings":{"en":"a"}}],meta)[0])
        self.assertTrue(validate_and_build("test",lesson,[row|{"pinyin":""}],meta)[0])
        self.assertEqual(validate_and_build("test",lesson,[row|{"meanings":{"en":"a"}}],{k:v for k,v in meta.items() if k!="practiceStages"})[0],[])

    def test_exports_separate_four_stages_and_pseudonymize(self):
        base={"student_code":"SENSITIVE_SYNTHETIC_STUDENT","course_id":"IT_1","course_version":"v1",
              "session_id":"SENSITIVE_SYNTHETIC_SESSION","word_id":"W1","practice_date":"2026-12-20",
              "correct_server":None,"mode":"practice","stage":"card","category":"textbook"}
        items=[{"action":"card_flip","face":"back"},{"action":"card_flip","face":"front"},
               {"action":"card_audio"},{"action":"card_next","card_elapsed_ms":"1200"},
               {"action":"answer","stage":"audio","question_type":"audio_match","correct_server":False},
               {"action":"answer","stage":"audio","question_type":"audio_match","correct_server":True},
               {"action":"answer","stage":"match","question_type":"meaning_match","correct_server":True},
               {"action":"answer","stage":"cloze","question_type":"context_cloze","correct_server":True}]
        events=[base|e|{"event_id":f"EVENT_{i}"} for i,e in enumerate(items)]
        stat=card_stats(events)[0]
        self.assertEqual((stat["flips"],stat["to_back"],stat["to_front"],stat["audio_requests"],stat["observed_dwell_ms"]),(2,1,1,1,1200))
        self.assertEqual({r["題型"]:r["錯誤率"] for r in category_stats(events)},{"聽音配對":.5,"詞義配對":0,"句子填空":0})
        with ZipFile(io.BytesIO(export_zip([],events,[],cards=[stat]))) as z:
            rows=list(csv.DictReader(io.StringIO(z.read("practice.csv").decode("utf-8-sig"))))
            cards=list(csv.DictReader(io.StringIO(z.read("card_review.csv").decode("utf-8-sig"))))
            self.assertEqual(len(rows),8)
            self.assertEqual(rows[0]["student"],cards[0]["student"])
            self.assertEqual(rows[0]["session"],cards[0]["session"])
            self.assertNotIn("SENSITIVE_SYNTHETIC",z.read("practice.csv").decode())
            self.assertNotIn("SENSITIVE_SYNTHETIC",z.read("card_review.csv").decode())
            self.assertEqual(rows[4]["question_type"],"audio_match")

if __name__=="__main__": unittest.main()
