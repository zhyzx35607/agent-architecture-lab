"""Deterministic sample and boundary checks for maintained offline prototypes."""

import unittest

from shared_sdk.openai_stdlib import estimate_tokens
from shared_sdk.trace import ARCHITECTURES


class OfflineSampleTests(unittest.TestCase):
    def test_eight_unique_architectures_are_registered(self):
        self.assertEqual(len(ARCHITECTURES), 8)
        self.assertEqual(len(set(ARCHITECTURES)), 8)

    def test_architecture_names_are_numbered(self):
        self.assertEqual([name[:2] for name in ARCHITECTURES], [f"{index:02}" for index in range(1, 9)])

    def test_estimator_ignores_whitespace(self):
        self.assertEqual(estimate_tokens("a b"), estimate_tokens("a\nb"))

    def test_ascii_estimator_counts_punctuation(self):
        self.assertGreater(estimate_tokens("hello!"), estimate_tokens("hello"))

    def test_chinese_text_has_offline_estimate(self):
        self.assertGreater(estimate_tokens("智能体"), 0)

    def test_longest_name_is_bounded(self):
        self.assertLess(max(map(len, ARCHITECTURES)), 32)


if __name__ == "__main__":
    unittest.main()
