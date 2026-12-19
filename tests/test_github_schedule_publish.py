"""Publication boundary regression: legacy and scheduled public files only."""
import json
import unittest
from unittest.mock import patch

import github_publish as publisher
from core import validate_and_build
from weekly_plan import build_scheduled


class SchedulePublicationTests(unittest.TestCase):
    lesson = {"冊": "fixture", "課": "fixture"}
    rows = [{"word": "甲", "meanings": {"en": "alpha"},
             "sentence": "這是＿＿。", "accepted": "private-alias",
             "intro_day": 0, "review_until": 4}]
    meta = {"id": "IT_SCHEDULE", "version": "v1", "title": "Synthetic"}

    def scheduled(self, slot):
        errors, public, private = build_scheduled(self.lesson, self.rows, self.meta, "2026-12-14", slot)
        self.assertFalse(errors)
        self.assertEqual(private["words"][0]["accepted"], ["private-alias"])
        return public

    def test_legacy_intro_review_delayed_publish_without_private_answers(self):
        errors, legacy, _ = validate_and_build("fixture", self.lesson, self.rows, self.meta)
        self.assertFalse(errors)
        for public in (legacy, self.scheduled(0), self.scheduled(5), self.scheduled("delayed")):
            with self.subTest(version=public["version"]), \
                    patch.object(publisher, "publication_base", return_value="parent"), \
                    patch.object(publisher, "load_index", return_value={"files": []}), \
                    patch.object(publisher, "read_at", return_value=None), \
                    patch.object(publisher, "shared_changes", return_value={}), \
                    patch.object(publisher, "commit_changes") as commit:
                path, index = publisher.publish("fixture-token", public, {}, {})
                changes = commit.call_args.args[3]
                self.assertEqual(json.loads(changes[path]), public)
                self.assertNotIn(b"private-alias", changes[path])
                self.assertNotIn("accepted", json.loads(changes[path])["words"][0])
                self.assertIn(path.split("/")[-1], index["files"])

    def test_malformed_schedule_and_private_fields_rejected_before_network(self):
        public = self.scheduled(0)
        wrong = [public | {"practiceDate": "2026-12-21"},
                 public | {"studyWeekStart": "2026-12-15"},
                 public | {"scheduleRole": "delayed"},
                 public | {"practiceDate": None},
                 {k: v for k, v in public.items() if k != "scheduleRole"},
                 public | {"private": "answer-key"},
                 public | {"words": [public["words"][0] | {"accepted": ["secret"]}]}]
        with patch.object(publisher, "publication_base") as network:
            for packet in wrong:
                with self.subTest(packet=packet), self.assertRaises(ValueError):
                    publisher.publish("fixture-token", packet, {}, {})
            network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
