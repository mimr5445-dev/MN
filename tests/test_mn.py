import tempfile
import unittest
from pathlib import Path

from mn.store import initialize_store, new_id, utc_now


class MNStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        state = self.root / ".mn"
        state.mkdir()
        import json
        (state / "config.json").write_text(json.dumps({"project_name": "test", "settings": {"allow_global_knowledge_promotion": False}}), encoding="utf-8")
        self.store = initialize_store(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_schema_and_database_integrity(self):
        with self.store.connect() as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            self.assertEqual(result, "ok")
            self.assertIsNotNone(conn.execute("SELECT version FROM schema_info").fetchone())

    def test_task_claim_is_exclusive(self):
        now = utc_now()
        agent_a, agent_b, task = new_id("agt"), new_id("agt"), new_id("tsk")
        with self.store.transaction(immediate=True) as conn:
            for agent in (agent_a, agent_b):
                conn.execute("INSERT INTO agents(id,name,status,started_at,last_seen) VALUES(?,?, 'active',?,?)", (agent, agent, now, now))
            conn.execute("INSERT INTO tasks(id,title,status,created_at,updated_at) VALUES(?,?,'open',?,?)", (task, "exclusive task", now, now))
        with self.store.transaction(immediate=True) as conn:
            row = conn.execute("SELECT owner_agent FROM tasks WHERE id=?", (task,)).fetchone()
            self.assertIsNone(row[0])
            conn.execute("UPDATE tasks SET owner_agent=?,status='in_progress' WHERE id=?", (agent_a, task))
        with self.store.transaction(immediate=True) as conn:
            row = conn.execute("SELECT owner_agent FROM tasks WHERE id=?", (task,)).fetchone()
            self.assertEqual(row[0], agent_a)
            self.assertNotEqual(row[0], agent_b)

    def test_event_persistence(self):
        with self.store.transaction(immediate=True) as conn:
            self.store.record_event(conn, "test.event", "tester", {"ok": True})
        with self.store.connect() as conn:
            row = conn.execute("SELECT kind,actor,payload FROM events").fetchone()
            self.assertEqual(row[0], "test.event")
            self.assertEqual(row[1], "tester")
            self.assertIn('"ok": true', row[2])


if __name__ == "__main__":
    unittest.main()
