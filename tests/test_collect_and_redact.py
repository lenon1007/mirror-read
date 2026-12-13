from __future__ import annotations

import unittest

from mirror_read.collect_sessions import (
    clean_and_deduplicate,
    merge_self_talk_messages,
    redact_sensitive,
)


class CollectAndRedactTest(unittest.TestCase):
    def test_redact_sensitive_strips_keys_passwords_and_phones(self) -> None:
        raw = "这是 key sk-proj-AbCdEf1234567890XYZ 密码: mySuperSecret123 手机 13812345678 ghp_1234567890abcdefABCDEF"
        cleaned = redact_sensitive(raw)
        self.assertNotIn("sk-proj-", cleaned)
        self.assertNotIn("mySuperSecret123", cleaned)
        self.assertNotIn("13812345678", cleaned)
        self.assertNotIn("ghp_123456", cleaned)
        self.assertIn("<API_KEY>", cleaned)
        self.assertIn("<REDACTED>", cleaned)
        self.assertIn("<PHONE>", cleaned)
        self.assertIn("<GITHUB_TOKEN>", cleaned)

    def test_clean_and_deduplicate_filters_trivial_and_cron_noise(self) -> None:
        raw = [
            {"host": "local", "source": "claude", "ts": "2026-12-10T10:00:00", "title": "p1", "text": "继续"},
            {"host": "local", "source": "openclaw", "ts": "2026-12-10T10:01:00", "title": "p2", "text": "Read HEARTBEAT.md now"},
            {"host": "local", "source": "claude", "ts": "2026-12-10T10:02:00", "title": "p3", "text": "<user_request>为什么高智商的人在投资里更容易替自己的执念找辩护词？</user_request>"},
            {"host": "peer", "source": "codex", "ts": "2026-12-10T10:05:00", "title": "p3", "text": "为什么高智商的人在投资里更容易替自己的执念找辩护词？"},
        ]
        res = clean_and_deduplicate(raw)
        self.assertEqual(len(res), 1)
        self.assertIn("为什么高智商的人", res[0]["text"])
        self.assertNotIn("<user_request>", res[0]["text"])

    def test_merge_self_talk_messages_merges_within_180s_and_drops_wire_blasts(self) -> None:
        msgs = [
            {"id": "1", "isSent": False, "createTime": 1700000000, "senderDisplayName": "朋友A", "content": "最近压力大不大？"},
            {"id": "2", "isSent": True, "createTime": 1700000030, "content": "有时候觉得把时间全填满反而看不清方向"},
            {"id": "3", "isSent": True, "createTime": 1700000090, "content": "周末出去骑车吹吹风，脑子一下就清醒了"},
            {"id": "4", "isSent": True, "createTime": 1700001000, "content": "09:30 【早报】市场有风险，投资需谨慎（财联社）"},
        ]
        blocks = merge_self_talk_messages(msgs, "老友群")
        self.assertEqual(len(blocks), 1)
        self.assertIn("周末出去骑车吹吹风", blocks[0]["text"])
        self.assertIn("回应 朋友A", blocks[0]["text"])


if __name__ == "__main__":
    unittest.main()
