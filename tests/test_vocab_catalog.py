import io
import json
import unittest
from zipfile import ZipFile

from cloud_teacher import read_import
from core import TEXT_PARTS
from prepare_private_book import make_book
from vocab_catalog import build_rows, missing_fields, parse_words

def record(word, en, vi='vi', id_='id'):
    return {'word':word, 'pinyin':'jiǎ', 'meanings':{'en':en,'vi':vi,'id':id_}}

class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.lesson={'冊':'一','課':'一','對話1生詞':['甲','乙'],
                     '對話1':'我看見甲。這是乙和丁。','teacher_vocabulary':[record('甲','first'), record('乙','second')]}
        self.next={'冊':'一','課':'二','對話1生詞':['甲','丁','丙'],
                   '對話1':'我看見丙。','teacher_vocabulary':[record('甲','other'),record('丁','fourth'),record('丙','third')]}
        self.third={'冊':'一','課':'三','teacher_vocabulary':[record('丙','other third')]}

    def test_selected_subset_and_supplements(self):
        rows=build_rows(self.lesson,TEXT_PARTS,['甲'],parse_words('丁,甲\n丙\n戊'),[self.lesson,self.next,self.third])
        self.assertEqual([r['word'] for r in rows],['甲','丁','丙','戊'])
        self.assertEqual(rows[0]['meanings']['en'],'first')
        self.assertEqual(rows[0]['sentence'],'我看見＿＿。')
        self.assertEqual(rows[1]['category'],'supplement')
        self.assertEqual(rows[1]['meanings']['en'],'fourth')
        self.assertEqual(rows[1]['sentence'],'這是乙和＿＿。')
        self.assertNotIn('en',rows[2]['meanings'])
        self.assertEqual(rows[2]['sentence'],'')  # do not borrow from future lesson
        self.assertIn('填空句',missing_fields(rows[3]))
        self.assertIn('英語',missing_fields(rows[3]))

    def test_pack_exact_course_match(self):
        book,matched,total=make_book([self.lesson,self.next],[
            {'course_id':'B01_L01','word':'甲','meaning_en':'first','candidate_blank':'我看見＿＿。'},
            {'course_id':'B01_L02','word':'甲','meaning_en':'other'},
        ])
        self.assertEqual((matched,total),(2,2))
        self.assertEqual(book[0]['teacher_vocabulary'][0]['meanings']['en'],'first')
        self.assertEqual(book[1]['teacher_vocabulary'][0]['meanings']['en'],'other')

    def test_private_zip_validation(self):
        def zipped(name,content):
            buf=io.BytesIO()
            with ZipFile(buf,'w') as z:
                z.writestr(name,content)
            return buf.getvalue()
        payload=json.dumps([self.lesson],ensure_ascii=False)
        self.assertEqual(read_import(zipped('teacher_book.json',payload),'book'),[self.lesson])
        with self.assertRaises(ValueError):read_import(zipped('../teacher_book.json',payload),'book')
        with self.assertRaises(ValueError):read_import(zipped('teacher_book.json',payload),'draft')
        with self.assertRaises(ValueError):read_import(b'PKbad','book')
