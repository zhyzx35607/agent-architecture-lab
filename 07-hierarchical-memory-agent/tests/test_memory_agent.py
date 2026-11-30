import math
import tempfile
import unittest
from pathlib import Path

from memory_agent import MemoryStore


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore(window=2, summary_limit=30, actions=("open", "inspect", "close"))
        self.alice = self.store.scope("alice")
        self.bob = self.store.scope("bob")

    def tearDown(self):
        self.store.close()

    def test_scope_handles_are_stable(self):
        self.assertIs(self.alice, self.store.scope("alice"))

    def test_scopes_are_isolated(self):
        self.alice.remember("private schedule", timestamp=1)
        self.assertEqual([], self.bob.recall("schedule", now=2))

    def test_working_window_slides(self):
        for index in range(4):
            self.alice.remember(f"note {index}", timestamp=index)
        summary, recent = self.alice.working()
        self.assertEqual(("note 2", "note 3"), recent)
        self.assertIn("note 0", summary)

    def test_working_summary_is_bounded(self):
        memory = self.store.scope("bounded")
        for index in range(20):
            memory.remember("word " * 20 + str(index), timestamp=index)
        self.assertLessEqual(len(memory.working()[0]), 30)

    def test_recall_ranks_match(self):
        self.alice.remember("apple pear", timestamp=3)
        self.alice.remember("apple", timestamp=3)
        self.assertEqual("apple", self.alice.recall("apple pear", now=4)[0].text)

    def test_recall_decays_over_time(self):
        self.alice.remember("project status", timestamp=1)
        fresh = self.alice.recall("project", now=1)[0].score
        aged = self.alice.recall("project", now=61)[0].score
        self.assertAlmostEqual(fresh / 2, aged)

    def test_future_episodes_hidden(self):
        self.alice.remember("future report", timestamp=9)
        self.assertEqual([], self.alice.recall("future", now=8))

    def test_recall_limit(self):
        for index in range(8):
            self.alice.remember("topic entry", timestamp=index)
        self.assertEqual(3, len(self.alice.recall("topic", now=9, limit=3)))

    def test_recall_orders_ties_newest_first(self):
        self.alice.remember("same word", timestamp=1)
        self.alice.remember("same word", timestamp=2)
        self.assertEqual(2, self.alice.recall("same", now=3)[0].timestamp)

    def test_unknown_scope_does_not_leak(self):
        self.alice.remember("one account", timestamp=1)
        self.bob.remember("another account", timestamp=1)
        self.assertEqual(["another account"], [item.text for item in self.bob.recall("account", now=2)])

    def test_fact_creation(self):
        fact = self.alice.set_fact("printer", "location", "north wing", effective=1, source="verified")
        self.assertEqual("north wing", fact.value)

    def test_fact_activation_time(self):
        self.alice.set_fact("desk", "owner", "Mira", effective=5, source="directory")
        self.assertNotIn("owner", self.alice.facts("desk", now=4))

    def test_fact_expiry(self):
        self.alice.set_fact("badge", "status", "active", effective=1, expires=3, source="admin")
        self.assertNotIn("status", self.alice.facts("badge", now=3))

    def test_fact_conflict_overwrites_effective_version(self):
        self.alice.set_fact("desk", "owner", "Mira", effective=1, source="old")
        self.alice.set_fact("desk", "owner", "Lee", effective=5, source="new")
        self.assertEqual("Mira", self.alice.facts("desk", now=4)["owner"].value)
        self.assertEqual("Lee", self.alice.facts("desk", now=5)["owner"].value)

    def test_fact_snapshots_read_only(self):
        with self.assertRaises(TypeError):
            self.alice.facts("desk", now=0)["name"] = None

    def test_expiry_precedes_activation_rejected(self):
        with self.assertRaises(ValueError):
            self.alice.set_fact("x", "y", "z", effective=3, expires=3, source="test")

    def test_skill_saved_after_verified_success(self):
        skill = self.alice.record_outcome("lookup", ["open", "inspect"], verified_success=True)
        self.assertEqual(1, skill.successes)

    def test_unverified_skill_not_saved(self):
        self.assertIsNone(self.alice.record_outcome("lookup", ["open"], verified_success=False))
        self.assertIsNone(self.alice.skill("lookup"))

    def test_skill_reuse_counts_success(self):
        for _ in range(2):
            self.alice.record_outcome("lookup", ["open"], verified_success=True)
        self.assertEqual(2, self.alice.skill("lookup").successes)

    def test_skill_tie_break_is_deterministic(self):
        self.alice.record_outcome("lookup", ["open"], verified_success=True)
        self.alice.record_outcome("lookup", ["inspect"], verified_success=True)
        self.assertEqual(("inspect",), self.alice.skill("lookup").actions)

    def test_unapproved_action_rejected(self):
        with self.assertRaises(ValueError):
            self.alice.record_outcome("lookup", ["exfiltrate"], verified_success=True)

    def test_input_bounds_text(self):
        with self.assertRaises(ValueError):
            self.alice.remember(" ", timestamp=0)
        with self.assertRaises(ValueError):
            self.alice.remember("a" * 4097, timestamp=0)

    def test_scope_name_is_validated(self):
        with self.assertRaises(ValueError):
            self.store.scope("../outside")

    def test_timestamp_rejects_nan(self):
        with self.assertRaises(ValueError):
            self.alice.remember("valid", timestamp=math.nan)

    def test_timestamp_rejects_infinity(self):
        with self.assertRaises(ValueError):
            self.alice.recall("valid", now=math.inf)

    def test_recall_rejects_bad_half_life(self):
        with self.assertRaises(ValueError):
            self.alice.recall("valid", now=0, half_life=0)

    def test_recall_rejects_bad_limit(self):
        with self.assertRaises(ValueError):
            self.alice.recall("valid", now=0, limit=101)

    def test_fact_subject_isolated(self):
        self.alice.set_fact("alpha", "key", "a", effective=0, source="test")
        self.alice.set_fact("beta", "key", "b", effective=0, source="test")
        self.assertEqual("a", self.alice.facts("alpha", now=1)["key"].value)

    def test_recall_empty_punctuation(self):
        self.alice.remember("something real", timestamp=0)
        self.assertEqual([], self.alice.recall("!!!", now=1))

    def test_scope_rejects_control_chars(self):
        with self.assertRaises(ValueError):
            self.store.scope("alice\nadmin")

    def test_skill_sequence_bounds(self):
        with self.assertRaises(ValueError):
            self.alice.record_outcome("task", [], verified_success=True)

    def test_source_required(self):
        with self.assertRaises(ValueError):
            self.alice.set_fact("x", "y", "z", effective=0, source="")

    def test_database_file_reopens(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite"
            with MemoryStore(path) as first:
                first.scope("team").remember("persisted memo", timestamp=1)
            with MemoryStore(path) as second:
                self.assertEqual("persisted memo", second.scope("team").recall("persisted", now=2)[0].text)


if __name__ == "__main__":
    unittest.main()
