import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"phase0"))
from managed import DurationMetadata, submit_if_enabled

class ManagedTests(unittest.TestCase):
    def test_duration_must_be_verified_and_within_limit(self):
        for value, expected in [("PT1M2S",2),("PT2H",120),("PT2H1S",0),("PT58S",0)]:
            p=DurationMetadata()
            p.feed(f'<meta itemprop="videoId" content="example"><meta itemprop="duration" content="{value}">')
            self.assertEqual(p.minutes("example"),expected)
            self.assertEqual(p.minutes("other"),0)

    @patch.dict(os.environ, {"VIZARD_API_KEY":"fixture","VIZARD_DAILY_MINUTES":"10"})
    @patch("managed.create_project")
    @patch("managed.read_document")
    def test_no_paid_request_without_opt_in_or_second_reservation(self, read, create):
        read.return_value='<meta itemprop="videoId" content="example"><meta itemprop="duration" content="PT2M">'
        db=Mock()
        job={"id":"job","video_id":"example","lease":"lease"}
        submit_if_enabled(db,job)
        read.assert_not_called()
        job["allow_vizard"]=True
        db.request.side_effect=[True,None,False]
        create.return_value={"code":2000,"projectId":123}
        submit_if_enabled(db,job)
        submit_if_enabled(db,job)
        create.assert_called_once()
        self.assertEqual(db.request.call_args_list[1].args[2],{"project_id":"123"})
