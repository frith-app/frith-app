import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import hermetic  # noqa: F401
import server
from shiel.chat import profiles, store, vault


class Obsidian(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = store.Store(self.root / "data", vault_root=self.root / "Shiel Vaults")
        self.addCleanup(self.store.db.close)

    def test_shared_server_can_provision_each_account_and_uses_only_granted_existing_paths(self):
        granted = self.root / "Granted"
        granted.mkdir()
        outside = self.root / "Outside"
        outside.mkdir()
        request = SimpleNamespace(headers={"Host": "host.example"}, _json=lambda status, data: (status, data))
        with patch.object(server, "STORE", self.store), patch.object(server, "AUTH_MODE", "builtin"), \
                patch.dict(server.CFG, {"obsidian_vault_paths": {"alice": str(granted)}}):
            request._json_body = lambda _: {"mode": "existing", "path": str(outside)}
            self.assertEqual(server.Handler._vault(request, "bob", update=True)[0], 403)
            status, data = server.Handler._vault(request, "alice", update=True)
            self.assertEqual(status, 200)
            self.assertEqual(data["connection"]["path"], str(granted))
            self.assertFalse((outside / "Shiel").exists())
            request._json_body = lambda _: {"mode": "managed"}
            status, data = server.Handler._vault(request, "bob", update=True)
            self.assertEqual(status, 200)
            self.assertTrue(Path(data["connection"]["path"]).is_relative_to(self.root / "Shiel Vaults"))

    def test_private_vault_is_idempotent_and_imports_legacy_memory_ids(self):
        old = self.store.add_memory("alice", "normal", "Likes oolong")
        a = self.store.connect_vault("alice", mode="managed", folders=[])
        b = self.store.connect_vault("bob", mode="managed", folders=[])
        self.assertEqual(self.store.connect_vault("alice", mode="managed", folders=[]).root, a.root)
        self.assertNotEqual(a.root, b.root)
        self.assertTrue((a.root / ".obsidian").is_dir())
        if os.name != "nt":
            self.assertEqual(a.root.stat().st_mode & 0o077, 0)
        self.assertEqual(self.store.list_memories("bob", "normal"), [])
        self.assertEqual(self.store.list_memories("alice", "work"), [])
        note = a.root / "Shiel" / "Profiles" / "normal" / "Memories" / f"m{old['id']}.md"
        self.assertIn("Likes oolong", note.read_text())
        note.write_text("Prefers hojicha", encoding="utf-8")
        self.assertEqual(self.store.get_memory("alice", "normal", old["id"])["text"], "Prefers hojicha")
        self.assertTrue(self.store.delete_memory("alice", "normal", old["id"]))
        self.assertFalse(note.exists())
        self.assertEqual(self.store.list_memories("alice", "normal"), [])
        self.assertIsNone(self.store.db.execute("SELECT id FROM memories WHERE id=?", (old["id"],)).fetchone())

    def test_existing_vault_limits_search_and_read_and_preserves_source_files(self):
        root = self.root / "My Vault"
        for dir in ("Work", "Private", ".obsidian"):
            (root / dir).mkdir(parents=True)
            (root / dir / "Page.md").write_text(f"Eclipse reference in {dir}", encoding="utf-8")
        linked = self.store.connect_vault("alice", mode="existing", path=str(root), folders=["Work"],
                                          instructions="Work/Page.md")
        self.assertEqual(linked.instructions(), "Eclipse reference in Work")
        self.assertEqual([m["path"] for m in linked.search("normal", "eclipse")["notes"]], ["Work/Page.md"])
        for ref in ("Private/Page.md", "../My Vault/Work/Page.md", ".obsidian/Page.md", "/etc/passwd"):
            with self.subTest(ref=ref), self.assertRaises(vault.VaultError):
                linked.read_note("normal", ref, 0)
        with self.assertRaises(vault.VaultError):
            self.store.connect_vault("bob", mode="existing", path=str(root / "Work"), folders=["."])

        tool = lambda allow: vault.run_tool(linked, "normal", "save_vault_note",
                                          {"title": "Page", "text": "Eclipse design"}, lambda info: allow)
        self.assertFalse(tool("deny")[1]["ok"])
        self.assertEqual(list(root.rglob("page-*.md")), [])
        text, step = tool("once")
        path = json.loads(text)["saved"]
        self.assertTrue(step["ok"])
        self.assertTrue(path.startswith("Shiel/Profiles/normal/Knowledge/"))
        self.assertTrue(linked.read_note("normal", path, 0)["text"].endswith("# Page\n\nEclipse design\n"))
        with self.assertRaises(vault.VaultError):
            linked.read_note("work", path, 0)
        self.assertEqual((root / "Work" / "Page.md").read_text(), "Eclipse reference in Work")

    def test_notes_and_memories_are_connected_for_the_graph(self):
        v = self.store.connect_vault("alice", mode="managed", folders=[])
        v.save_memory("normal", {"id": 1, "created": 1.0, "text": "Loves lighthouse photography across Atlantic coastlines"})
        first = v.save_note("normal", "Lighthouse trip", "Planning Atlantic lighthouse photography coastline visits")
        second = v.save_note("normal", "Lighthouse gear", "Tripod and lighthouse photography gear for Atlantic coastline trips")
        text = v.read_note("normal", second, 0)["text"]
        self.assertIn("title: \"Lighthouse gear\"", text)
        self.assertIn(f"[[{first[:-3]}|Lighthouse trip]]", text)
        self.assertIn("[[Shiel/Profiles/normal/Memories/m1|m1]]", text)
        index = v.read_note("normal", "Shiel/Profiles/normal/Knowledge/index.md", 0)["text"]
        self.assertIn(f"[[{second[:-3]}|Lighthouse gear]]", index)
        v.save_memory("normal", {"id": 2, "created": 2.0, "text": "Wants lighthouse photography coastline trips this Atlantic summer"})
        self.assertIn("Related: [[", (v.root / "Shiel/Profiles/normal/Memories/m2.md").read_text())
        self.assertEqual([m["text"] for m in v.memories("normal")][1], "Wants lighthouse photography coastline trips this Atlantic summer")
        v.append_note("normal", first, "More Atlantic notes")
        body = v.read_note("normal", first, 0)["text"]
        self.assertIn("\n\nMore Atlantic notes\n", body)
        with self.assertRaises(vault.VaultError):
            v.append_note("normal", "Shiel/Profiles/normal/Memories/m1.md", "nope")
        with self.assertRaises(vault.VaultError):
            v.append_note("work", first, "nope")

    def test_links_cannot_be_used_for_reading_or_writing_outside_the_vault(self):
        v = self.store.connect_vault("alice", mode="managed", folders=[])
        (self.root / "Other.md").write_text("Private lighthouse", encoding="utf-8")
        try:
            (v.root / "Another.md").symlink_to(self.root / "Other.md")
            (v.root / "Shiel" / "Profiles" / "normal").symlink_to(self.root, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("Symbolic links are unavailable")
        with self.assertRaises(vault.VaultError):
            v.read_note("normal", "Another.md", 0)
        with self.assertRaises(vault.VaultError):
            v.save_note("normal", "New note", "Do not save outside")
        self.assertEqual(v.search("work", "lighthouse")["notes"], [])

    def test_approved_memory_reaches_the_next_prompt_without_a_stored_copy(self):
        v = self.store.connect_vault("alice", mode="managed", folders=[])
        prof = {"id": "normal", "memory": True}
        _, step = profiles.run_tool(self.store, "alice", "normal", "remember", {"text": "Prefers ginger"}, review=True)
        self.assertEqual(self.store.list_memories("alice", "normal"), [])
        proposal, memory = self.store.approve_proposal("alice", step["proposal"]["id"])
        self.assertEqual(proposal["status"], "approved")
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM memories").fetchone()[0], 0)
        doc = {"ctx": {"profile": "normal", "memory": "old snapshot", "skills": ""}}
        with patch.object(server, "STORE", self.store):
            self.assertIn("Prefers ginger", server.chat_context("alice", doc, prof)["memory"])
            file = v.root / "Shiel" / "Profiles" / "normal" / "Memories" / f"m{memory['id']}.md"
            file.write_text("Prefers lemon", encoding="utf-8")
            self.assertIn("Prefers lemon", server.chat_context("alice", doc, prof)["memory"])
            self.assertNotIn("memory", doc["ctx"])
            v.root.rename(v.root.with_name("unavailable"))
            self.assertTrue(server.chat_context("alice", doc, prof)["vault_unavailable"])
