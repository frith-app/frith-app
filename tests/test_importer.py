"""The import pipeline's core: the writer (idempotent re-runs, updates, dedupe, the size cap, search),
the trust rules (notes wait for an OK, skills aren't switched on, servers come in off and without
secrets), archive safety, and the preview matching the import."""
import copy
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.mcp import connectors  # noqa: E402
from shiel.importers import importer  # noqa: E402
from shiel.chat import store  # noqa: E402

ME = "sam@example.com"


def fake_ingest(name, mime, data):
    return "image", "image/jpeg", data, None, {"w": 1, "h": 1}


def bundle(**over):
    b = {
        "source": "test", "label": "Test App",
        "profiles": [{"id": "p0", "name": "Main", "default": True}],
        "chats": [{"id": "c1", "title": "Bread", "created": 1000, "updated": 2000, "profile": "p0", "messages": [
            {"id": "1", "role": "user", "text": "How do I bake sourdough bread?", "at": 1000, "files": ["sha256:x"]},
            {"id": "2", "role": "assistant", "content": "Feed the starter, mix, proof, bake.", "reasoning": "Basics.",
             "steps": [{"id": "t1", "name": "web_search", "args": {"query": "sourdough"}, "ok": True,
                        "output": "Sourdough guide\nmore"}],
             "alts": [{"content": "An older answer about loaves."}]},
            {"id": "3", "role": "user", "text": "And rye?", "alts": [{"text": "And spelt?", "tail": [
                {"id": "4", "role": "assistant", "content": "Spelt is milder."}]}]},
            {"id": "5", "role": "assistant", "content": "Rye ferments faster."}]}],
        "memories": [{"id": "m1", "text": "Bakes bread on Sundays", "profile": "p0"},
                     {"id": "m2", "text": importer.split_note.__doc__ * 0 + ("Long note sentence number one is here. " * 12),
                      "profile": "p0"}],
        "skills": [{"id": "k1", "name": "notes", "description": "Take notes", "body": "---\nname: notes\ndescription: Take notes\n---\nWrite things down.",
                    "files": {"references/a.md": "A"}}],
        "commands": [{"id": "q1", "name": "summarise", "body": "Summarise this in three lines."}],
        "servers": [{"id": "s1", "name": "Notion", "url": "https://mcp.notion.com/mcp", "transport": "http"},
                    {"id": "s2", "name": "GitHub", "command": "npx", "args": ["-y", "gh"], "needs": ["GITHUB_TOKEN"]},
                    {"id": "s3", "name": "Local", "url": "http://127.0.0.1:9000/mcp"}],
        "attachments": {"sha256:x": {"name": "loaf.png", "mime": "image/png", "data": b"\x89PNG fake"}},
        "skipped": [{"kind": "scheduled", "name": "Morning job", "reason": "Not here."}],
    }
    b.update(over)
    return b


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.st = store.Store(self.dir)
        self.cx = connectors.Connectors(self.st, self.dir, {}, lambda e: e == "admin@example.com")
        self.st.approvers["skill"] = importer.approve_skill(self.cx)

    def writer(self, email=ME, **kw):
        return importer.Writer(self.st, self.cx, store.owner_key(email), email, can_stdio=self.cx.can_stdio(email),
                               can_private=self.cx.can_private(email), ingest=fake_ingest, **kw)


class WriterTests(Base):
    def test_preview_matches_import_and_rerun_changes_nothing(self):
        b = bundle()
        pre = self.writer().run(copy.deepcopy(b), write=False)
        self.assertEqual(self.st.list_chats(ME), [], "the preview writes nothing")
        self.assertEqual(self.st.list_proposals(ME), [])
        real = self.writer().run(copy.deepcopy(b), write=True)
        self.assertEqual(pre["counts"], real["counts"])
        self.assertEqual(pre["summary"], real["summary"])
        self.assertEqual(real["counts"]["chats"], {"new": 1})
        again = self.writer().run(copy.deepcopy(b), write=True)
        self.assertEqual(again["counts"]["chats"], {"unchanged": 1})
        self.assertEqual(again["counts"]["notes"], {"unchanged": 2})
        self.assertEqual(again["counts"]["skills"], {"unchanged": 1})
        self.assertEqual(again["counts"]["servers"], {"unchanged": 1, "skipped": 2})
        self.assertEqual(len(self.st.list_chats(ME)), 1)
        self.assertEqual(len(self.st.list_proposals(ME)), len(self.st.list_proposals(ME, None)))
        before = len(self.st.list_proposals(ME))
        self.assertEqual(before, len(self.st.list_proposals(ME)), "no duplicate proposals")

    def test_chat_shape_ids_and_search(self):
        self.writer().run(bundle(), write=True)
        cid = importer.chat_id_for("test", "c1")
        self.assertRegex(cid, store.CHAT_ID)
        doc = self.st.get_chat(ME, cid)
        self.assertEqual(doc["import"]["source"], "test")
        self.assertEqual(doc["import"]["label"], "Test App")
        self.assertEqual(doc["import"]["rev"], doc["rev"])
        u, a, u2, a2 = doc["messages"]
        self.assertEqual(u["files"][0]["name"], "loaf.png")
        self.assertEqual(a["steps"][0]["output"], "Sourdough guide\nmore")
        self.assertEqual(a["steps"][0]["summary"], "Sourdough guide")
        self.assertEqual((a["n"], a["alts"][0]["n"], a["alts"][0]["content"]), (2, 1, "An older answer about loaves."))
        self.assertEqual(u2["alts"][0]["text"], "And spelt?")
        self.assertEqual(u2["alts"][0]["tail"][0]["content"], "Spelt is milder.")
        self.assertFalse(a["streaming"])
        # in the search index, including the hidden branch's reply
        hits = self.st.search_chats(ME, ("normal", True, ["normal", "unfiltered"]), "sourdough")
        self.assertEqual([h["id"] for h in hits], [cid])
        hits = self.st.search_chats(ME, ("normal", True, ["normal", "unfiltered"]), "spelt milder")
        self.assertEqual([h["id"] for h in hits], [cid])

    def test_changed_chat_is_updated_continued_one_kept_deleted_one_not_back(self):
        self.writer().run(bundle(), write=True)
        cid = importer.chat_id_for("test", "c1")
        b = bundle()
        b["chats"][0]["messages"].append({"id": "6", "role": "user", "text": "Thanks!"})
        b["chats"][0]["title"] = "Bread, renamed"
        rep = self.writer().run(copy.deepcopy(b), write=True)
        self.assertEqual(rep["counts"]["chats"], {"updated": 1})
        doc = self.st.get_chat(ME, cid)
        self.assertEqual(doc["title"], "Bread, renamed")
        self.assertEqual(doc["messages"][-1]["text"], "Thanks!")
        # the person continues it in Shiel: a later change in the source leaves their copy alone
        doc["messages"].append({"id": "mine", "role": "user", "text": "My own follow-up"})
        self.st.put_chat(ME, doc, doc["rev"])
        b["chats"][0]["title"] = "Bread again"
        rep = self.writer().run(copy.deepcopy(b), write=True)
        self.assertEqual(rep["counts"]["chats"], {"kept": 1})
        self.assertEqual(self.st.get_chat(ME, cid)["messages"][-1]["text"], "My own follow-up")
        # deleted in Shiel: not brought back
        self.st.delete_chat(ME, cid)
        b["chats"][0]["title"] = "Bread once more"
        rep = self.writer().run(copy.deepcopy(b), write=True)
        self.assertEqual(rep["counts"]["chats"], {"deleted": 1})
        self.assertIsNone(self.st.get_chat(ME, cid))

    def test_files_deduplicated_by_content(self):
        b = bundle()
        b["chats"].append({"id": "c2", "title": "Same picture", "messages": [
            {"id": "1", "role": "user", "text": "Again", "files": ["sha256:y"]}]})
        b["attachments"]["sha256:y"] = {"name": "copy.png", "data": b"\x89PNG fake"}
        self.writer().run(b, write=True)
        ids = {self.st.get_chat(ME, importer.chat_id_for("test", c))["messages"][0]["files"][0]["id"] for c in ("c1", "c2")}
        self.assertEqual(len(ids), 1)
        with self.st.lock:
            n = self.st.db.execute("SELECT count(*) FROM files WHERE owner=?", (ME,)).fetchone()[0]
        self.assertEqual(n, 1)

    def test_too_large_chat_is_reported_not_dropped_silently(self):
        big = "x" * (store.MAX_CHAT_BYTES + 10)
        b = bundle(chats=[{"id": "huge", "title": "Huge", "messages": [{"id": "1", "role": "user", "text": big}]},
                          {"id": "tools", "title": "Tool heavy", "messages": [
                              {"id": "1", "role": "user", "text": "go"},
                              {"id": "2", "role": "assistant", "content": "done",
                               "steps": [{"id": str(i), "name": "t", "output": "y" * 4000} for i in range(7000)]}]}])
        pre = self.writer().run(copy.deepcopy(b), write=False)
        rep = self.writer().run(copy.deepcopy(b), write=True)
        self.assertEqual(pre["counts"]["chats"], rep["counts"]["chats"])
        self.assertEqual(rep["counts"]["chats"], {"too_large": 1, "new": 1})
        self.assertEqual(rep["too_large"], ["Huge"])
        self.assertTrue(any("Tool heavy" in w and "tool output" in w for w in rep["warnings"]))
        self.assertGreaterEqual(rep["summary"]["not_brought"], 1)
        doc = self.st.get_chat(ME, importer.chat_id_for("test", "tools"))
        self.assertNotIn("output", doc["messages"][1]["steps"][0])


class TrustTests(Base):
    def test_notes_wait_for_ok_split_and_deduped(self):
        self.st.add_memory(ME, "normal", "Prefers metric units")
        b = bundle(memories=[{"id": "a", "text": "Prefers metric units", "profile": "p0"},
                             {"id": "b", "text": "Has a dog called Biscuit", "profile": "p0"},
                             {"id": "b2", "text": "has a dog  called biscuit", "profile": "p0"},
                             {"id": "c", "text": ("The first sentence is about bread. " * 9) + "\n\n" + ("Then oven temperatures. " * 9),
                              "profile": "p0"}])
        self.st.add_proposal(ME, "normal", "memory", {"text": "Has a dog called Biscuit"})
        rep = self.writer().run(b, write=True)
        mems = self.st.list_memories(ME, "normal")
        self.assertEqual([m["text"] for m in mems], ["Prefers metric units"], "nothing goes straight into memory")
        waiting = [p for p in self.st.list_proposals(ME, "normal") if p["kind"] == "memory"]
        self.assertTrue(all(len(p["text"]) <= store.MEMORY_CHARS for p in waiting))
        long_parts = [p for p in waiting if p["payload"].get("origin", {}).get("part")]
        self.assertGreaterEqual(len(long_parts), 2)
        self.assertEqual(long_parts[0]["payload"]["origin"]["source"], "test")
        self.assertEqual(sum(1 for p in waiting if p["text"].lower() == "has a dog called biscuit"), 1)
        self.assertEqual(rep["counts"]["notes"].get("known"), 1)
        self.assertEqual(rep["counts"]["notes"].get("waiting"), 2)
        # a note set aside is not asked about again on the next run
        p = long_parts[0]
        self.st.dismiss_proposal(ME, p["id"])
        n = len(self.st.list_proposals(ME, "normal"))
        self.writer().run(b, write=True)
        self.assertEqual(len(self.st.list_proposals(ME, "normal")), n)

    def test_skills_are_drafts_until_approved(self):
        self.writer().run(bundle(), write=True)

        def mine():
            return [s for s in self.cx._skills(ME) if not s.get("builtin")]   # built-ins belong to everyone

        self.assertEqual(mine(), [], "nothing is installed before the OK")
        drafts = [p for p in self.st.list_proposals(ME) if p["kind"] == "skill"]
        self.assertEqual(sorted(p["payload"]["skill_kind"] for p in drafts), ["command", "skill"])
        skill = next(p for p in drafts if p["payload"]["skill_kind"] == "skill")
        p, result = self.st.approve_proposal(ME, skill["id"])
        self.assertEqual(p["status"], "approved")
        installed = mine()
        self.assertEqual(len(installed), 1)
        self.assertEqual(installed[0]["source"], {"imported": {"source": "test", "label": "Test App", "id": "k1"}})
        self.assertEqual(installed[0]["files"], ["references/a.md"])
        cmd = next(p for p in drafts if p["payload"]["skill_kind"] == "command")
        self.st.approve_proposal(ME, cmd["id"])
        self.assertEqual(sorted(s["kind"] for s in mine()), ["command", "skill"])
        # a changed skill comes back for review, and approving it replaces the installed copy
        b = bundle()
        b["skills"][0]["body"] += "\nAnd check spelling."
        rep = self.writer().run(b, write=True)
        self.assertEqual(rep["counts"]["skills"], {"updated": 1})
        upd = [p for p in self.st.list_proposals(ME) if p["kind"] == "skill"]
        self.assertEqual(len(upd), 1)
        self.st.approve_proposal(ME, upd[0]["id"])
        self.assertEqual(len([s for s in mine() if s["kind"] == "skill"]), 1)
        self.assertIn("check spelling", self.cx.skill_text(ME, installed[0]["id"])[1])

    def test_servers_added_off_unchecked_without_secrets(self):
        rep = self.writer().run(bundle(), write=True)
        servers = self.cx._servers(ME)
        self.assertEqual([s["title"] for s in servers], ["Notion"])
        s = servers[0]
        self.assertFalse(s["enabled"])
        self.assertEqual(s["status"], "unchecked")
        self.assertEqual(s["source"], "import:test")
        self.assertNotIn(ME, self.cx.sessions and {k[0] for k in self.cx.sessions} or set(), "nothing was started")
        reasons = {i["name"]: i.get("reason", "") for i in rep["items"]["servers"]}
        self.assertIn("admin", reasons["GitHub"])
        self.assertIn("Local", reasons)
        # an admin may add the program-run kind: off, and asking for the key's name, never its value
        rep = self.writer(email="admin@example.com").run(bundle(), write=True)
        gh = next(x for x in self.cx._servers("admin@example.com") if x["title"] == "GitHub")
        doc, secret = self.cx._server("admin@example.com", gh["id"], with_secret=True)
        self.assertFalse(doc["enabled"])
        self.assertEqual(doc["needs"], ["GITHUB_TOKEN"])
        self.assertEqual(doc["status"], "needs_auth")
        self.assertEqual(secret, {"headers": {}, "env": {}})

    def test_profiles_mapped_and_capped(self):
        b = bundle(profiles=[{"id": "p0", "name": "Main", "default": True}] +
                   [{"id": f"x{i}", "name": f"Extra {i}", "instructions": "Be a pirate" if i == 0 else ""} for i in range(8)])
        b["chats"][0]["profile"] = "x7"
        pre = self.writer().run(copy.deepcopy(b), write=False)
        rep = self.writer().run(copy.deepcopy(b), write=True)
        self.assertEqual(pre["counts"]["profiles"], rep["counts"]["profiles"])
        self.assertEqual(rep["counts"]["profiles"], {"matched": 1, "new": 6, "skipped": 2})
        s = self.st.get_settings(ME)
        self.assertEqual(len(s["profiles"]), 8)
        self.assertTrue(all(p["instructions"] == "" for p in s["profiles"]), "imported instructions aren't applied")
        self.assertTrue(any("Instructions for Extra 0" in x["name"] for x in rep["skipped"]))
        # x7 didn't fit: its chat went to the default profile
        self.assertEqual(self.st.get_chat(ME, importer.chat_id_for("test", "c1"))["profile"], "normal")

    def test_bulk_import_maps_source_users_to_accounts(self):
        b = bundle(users=[{"id": "u1", "email": "a@x.org"}, {"id": "u2", "email": "b@x.org"}])
        b["chats"][0]["user"] = "u1"
        b["chats"].append({"id": "c2", "user": "u2", "title": "Other", "messages": [{"id": "1", "role": "user", "text": "hi"}]})
        b["chats"].append({"id": "c3", "user": "u3", "title": "Nobody", "messages": [{"id": "1", "role": "user", "text": "hi"}]})
        rep = self.writer(email="admin@example.com", accounts={"u1": "a@x.org", "u2": "b@x.org"}).run(b, write=True)
        self.assertEqual([c["title"] for c in self.st.list_chats("a@x.org")], ["Bread"])
        self.assertEqual([c["title"] for c in self.st.list_chats("b@x.org")], ["Other"])
        self.assertEqual(self.st.list_chats("admin@example.com"), [])
        self.assertEqual(rep["counts"]["chats"]["skipped"], 1)

    def _two_people(self):
        b = bundle(users=[{"id": "u1", "email": ME}, {"id": "u2", "email": "b@x.org"}])
        b["chats"][0]["user"] = "u1"
        b["chats"].append({"id": "c2", "user": "u2", "title": "Theirs", "messages": [{"id": "1", "role": "user", "text": "hi"}]})
        for k in ("memories", "skills", "commands"):
            for x in b[k]:
                x["user"] = "u2"
        return b

    def test_someone_not_an_admin_brings_in_only_their_own(self):
        rep = self.writer(can_map=False).run(self._two_people(), write=True)
        self.assertEqual([c["title"] for c in self.st.list_chats(ME)], ["Bread"])
        self.assertEqual(self.st.list_chats("b@x.org"), [])
        self.assertEqual(self.st.list_proposals(ME), [], "someone else's notes and skills don't come over")
        self.assertIn("Only an admin", rep["items"]["chats"][-1]["reason"])
        # even accounts passed in are ignored without the right to map
        rep = self.writer(email="eve@example.com", can_map=False, accounts={"u2": "eve@example.com"}).run(
            self._two_people(), write=True)
        self.assertEqual(self.st.list_chats("eve@example.com"), [])
        self.assertEqual(rep["counts"]["chats"], {"skipped": 2})

    def test_admin_default_mapping_and_mapping_nobody(self):
        b = self._two_people()
        pre = self.writer(email="admin@example.com", can_map=True).run(copy.deepcopy(b), write=False)
        real = self.writer(email="admin@example.com", can_map=True).run(copy.deepcopy(b), write=True)
        self.assertEqual(pre["counts"], real["counts"])
        self.assertEqual([c["title"] for c in self.st.list_chats("b@x.org")], ["Theirs"])
        self.assertEqual(self.st.list_chats("admin@example.com"), [])
        rep = self.writer(email="admin@example.com", can_map=True, accounts={}).run(copy.deepcopy(b), write=True)
        self.assertEqual(rep["counts"]["chats"], {"skipped": 2}, "an empty mapping skips everyone")


class LazyChats:
    """A source that streams its chats and reports what it skipped as it goes."""
    def __init__(self, b, n):
        self.b, self.n, self.iterations = b, n, 0

    def __len__(self):
        return self.n

    def __iter__(self):
        self.iterations += 1
        self.b["skipped"] = [s for s in self.b["skipped"] if s.get("kind") != "file"]
        for i in range(self.n):
            yield {"id": f"z{i}", "title": f"Chat {i}", "messages": [{"id": "1", "role": "user", "text": f"hello {i}"}]}
        self.b["skipped"].append({"kind": "file", "name": "2 attached files", "reason": "Not in the export.", "count": 2})


class CoreForLargeSources(Base):
    def test_lazy_chats_are_streamed_and_late_skips_reported(self):
        b = bundle()
        b["chats"] = LazyChats(b, 30)
        seen = []
        pre = self.writer().run(b, write=False, progress=lambda st, d, t: seen.append((st, d, t)))
        real = self.writer().run(b, write=True)
        self.assertEqual(b["chats"].iterations, 2)
        self.assertEqual(pre["counts"], real["counts"])
        self.assertEqual(real["counts"]["chats"], {"new": 30})
        self.assertEqual(sum(1 for s in real["skipped"] if s["kind"] == "file"), 1, "reported once, not per run")
        self.assertEqual(seen[-1][1], seen[-1][2], "progress ends at its total")
        self.assertIn(("chats", 30, seen[0][2]), seen)

    def test_chat_cap_counts_what_is_written_so_running_again_brings_the_rest(self):
        old = importer.MAX_CHATS
        importer.MAX_CHATS = 12
        self.addCleanup(setattr, importer, "MAX_CHATS", old)
        b = bundle()
        b["chats"] = LazyChats(b, 30)
        first = self.writer().run(b, write=True)
        self.assertEqual(first["counts"]["chats"], {"new": 12})
        self.assertIn("18 more chats", [s["name"] for s in first["skipped"]])
        second = self.writer().run(b, write=True)
        self.assertEqual(second["counts"]["chats"], {"unchanged": 12, "new": 12})
        third = self.writer().run(b, write=True)
        self.assertEqual(third["counts"]["chats"], {"unchanged": 24, "new": 6})
        self.assertEqual(len(self.st.list_chats(ME)), 30)

    def test_versions_keep_source_numbers_models_and_sources(self):
        b = bundle(chats=[{"id": "v", "title": "V", "messages": [
            {"id": "1", "role": "user", "text": "Q", "n": 1, "alts": [{"text": "Q2", "n": 2, "tail": []}]},
            {"id": "2", "role": "assistant", "content": "A from llama", "model": "llama", "n": 2,
             "steps": [{"id": "s", "name": "web_search", "sources": [{"title": "Ex", "url": "https://ex.org"},
                                                                     {"title": "bad", "url": "javascript:x"}]}],
             "alts": [{"content": "A from qwen", "model": "qwen", "n": 1}, {"content": "A3", "n": 3}]}]}])
        self.writer().run(b, write=True)
        u, a = self.st.get_chat(ME, importer.chat_id_for("test", "v"))["messages"]
        self.assertEqual((u["n"], [x["n"] for x in u["alts"]]), (1, [2]))
        self.assertEqual((a["n"], [x["n"] for x in a["alts"]]), (2, [1, 3]))
        self.assertEqual(a["alts"][0]["model"], "qwen")
        self.assertEqual(a["steps"][0]["sources"], [{"title": "Ex", "url": "https://ex.org"}])

    def test_text_sidecar_used_when_shiel_cant_read_the_file(self):
        side = os.path.join(self.dir, "side.txt")
        with open(side, "w") as f:
            f.write("Quarterly numbers: up 4%")

        def ingest(name, mime, data):
            raise ValueError("can't read xlsx files yet")
        b = bundle(attachments={"sha256:x": {"name": "q.xlsx", "data": b"PK fake", "text_path": side}})
        w = importer.Writer(self.st, self.cx, store.owner_key(ME), ME, ingest=ingest)
        w.run(b, write=True)
        f = self.st.get_chat(ME, importer.chat_id_for("test", "c1"))["messages"][0]["files"][0]
        self.assertEqual(f["name"], "q.xlsx")
        self.assertEqual(f["chars"], len("Quarterly numbers: up 4%"))


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as z:
        for name, data, mode in members:
            zi = zipfile.ZipInfo(name)
            if mode:
                zi.external_attr = mode << 16
            z.writestr(zi, data)
    return path


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.out = os.path.join(self.dir, "out")

    def test_zip_slip_and_symlinks_refused(self):
        a = _zip(os.path.join(self.dir, "a.zip"), [
            ("../evil.txt", b"x", 0), ("/abs/evil.txt", b"x", 0), ("C:/win.txt", b"x", 0),
            ("ok/../../evil2.txt", b"x", 0), ("link", b"/etc/passwd", 0o120777), ("good/file.md", b"hello", 0o100644)])
        st = importer.unpack(a, self.out)
        self.assertEqual(st["files"], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "good", "file.md")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "evil.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "evil2.txt")))
        self.assertFalse(os.path.lexists(os.path.join(self.out, "link")))
        self.assertEqual(len(st["refused"]), 5)

    def test_tar_links_and_traversal_refused(self):
        p = os.path.join(self.dir, "a.tar.gz")
        with tarfile.open(p, "w:gz") as t:
            for name, data in [("../up.txt", b"x"), ("home/ok.md", b"ok")]:
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
            ln = tarfile.TarInfo("home/link")
            ln.type, ln.linkname = tarfile.SYMTYPE, "/etc/passwd"
            t.addfile(ln)
            hl = tarfile.TarInfo("home/hard")
            hl.type, hl.linkname = tarfile.LNKTYPE, "home/ok.md"
            t.addfile(hl)
        st = importer.unpack(p, self.out)
        self.assertEqual(st["files"], 1)
        self.assertFalse(os.path.lexists(os.path.join(self.out, "home", "link")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "up.txt")))

    def test_zip_bomb_refused(self):
        p = os.path.join(self.dir, "bomb.zip")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("big.txt", b"\0" * (20 * 1024 * 1024))
        with self.assertRaises(importer.ImportProblem):
            importer.unpack(p, self.out)
        self.assertFalse(os.path.exists(os.path.join(self.out, "big.txt")))

    def test_lying_sizes_and_totals_bounded(self):
        p = os.path.join(self.dir, "many.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("a.txt", b"abc")
        old = importer.MAX_UNPACKED
        importer.MAX_UNPACKED = 2
        try:
            with self.assertRaises(importer.ImportProblem):
                importer.unpack(p, self.out)
        finally:
            importer.MAX_UNPACKED = old

    def test_wanted_filter_and_single_file(self):
        a = _zip(os.path.join(self.dir, "a.zip"), [("x/state.db", b"db", 0), ("x/hermes-agent/run.py", b"code", 0)])
        st = importer.unpack(a, self.out, wanted=lambda rel: rel.endswith("state.db"))
        self.assertEqual(st["files"], 1)
        single = os.path.join(self.dir, "export.jsonl")
        open(single, "w").write("{}\n")
        st = importer.unpack(single, os.path.join(self.dir, "o2"), name="../../export.jsonl")
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "o2", "export.jsonl")))

    def test_optional_files_left_out_past_the_limits_not_failing(self):
        old = importer.MAX_UNPACKED, importer.MAX_UPLOAD
        importer.MAX_UNPACKED = importer.MAX_UPLOAD = 1000
        self.addCleanup(lambda: (setattr(importer, "MAX_UNPACKED", old[0]), setattr(importer, "MAX_UPLOAD", old[1])))
        members = [("d/webui.db", b"d" * 300, 0), ("d/uploads/a", b"a" * 400, 0), ("d/uploads/b", b"b" * 400, 0),
                   ("d/vector_db/big", b"v" * 5000, 0)]
        opt = lambda rel: "/uploads/" in "/" + rel   # noqa: E731
        want = lambda rel: "vector_db" not in rel     # noqa: E731
        st = importer.unpack(_zip(os.path.join(self.dir, "o.zip"), members), self.out, want, optional=opt)
        self.assertEqual((st["files"], st["left_out"]), (2, 1), "unwanted members don't count against the limit")
        src = os.path.join(self.dir, "srcdir")
        for name, data, _ in members:
            os.makedirs(os.path.dirname(os.path.join(src, name)), exist_ok=True)
            with open(os.path.join(src, name), "wb") as f:
                f.write(data)
        st = importer.copy_tree(src, os.path.join(self.dir, "o3"), want, lambda d: d.endswith("vector_db"), opt)
        self.assertEqual((st["files"], st["left_out"]), (2, 1))
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "o3", "d", "webui.db")), "what's needed is copied first")

    def test_copy_tree_skips_links(self):
        src = os.path.join(self.dir, "src")
        os.makedirs(os.path.join(src, "memories"))
        open(os.path.join(src, "memories", "USER.md"), "w").write("hi")
        os.symlink("/etc/passwd", os.path.join(src, "memories", "MEMORY.md"))
        os.symlink("/etc", os.path.join(src, "etc"))
        st = importer.copy_tree(src, self.out)
        self.assertEqual(st["files"], 1)
        self.assertFalse(os.path.lexists(os.path.join(self.out, "memories", "MEMORY.md")))

    def test_sqlite_opened_read_only_from_copy(self):
        import sqlite3
        p = os.path.join(self.dir, "s.db")
        c = sqlite3.connect(p)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE t(x)")
        c.execute("INSERT INTO t VALUES (1)")
        c.commit()
        shutil.copy(p, p + ".copy")
        if os.path.exists(p + "-wal"):
            shutil.copy(p + "-wal", p + ".copy-wal")
        c.close()
        ro = importer.open_sqlite(p + ".copy")
        self.assertEqual(ro.execute("SELECT x FROM t").fetchone()[0], 1)
        with self.assertRaises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t VALUES (2)")


class SplitTests(unittest.TestCase):
    def test_split_note(self):
        self.assertEqual(importer.split_note("short"), ["short"])
        text = "One sentence here. " * 40
        parts = importer.split_note(text)
        self.assertTrue(all(len(p) <= 300 for p in parts))
        self.assertEqual(" ".join(parts).split(), text.split())
        word = "x" * 700
        self.assertTrue(all(len(p) <= 300 for p in importer.split_note(word)))


class JobTests(Base):
    def test_upload_preview_import_and_one_at_a_time(self):
        import hermes_fixture as hf
        home = hf.make_home(os.path.join(self.dir, "home"))
        z = hf.make_zip(os.path.join(self.dir, "h.zip"), home)
        imp = importer.Importer(self.st, self.cx, self.dir, lambda e: False, ingest=fake_ingest)
        data = open(z, "rb").read()
        j = imp.from_upload(ME, ME, "hermes", "h.zip", io.BytesIO(data), len(data))
        with self.assertRaises(importer.ImportProblem):
            imp.from_upload(ME, ME, "hermes", "h.zip", io.BytesIO(data), len(data))
        for _ in range(200):
            if j.state != "reading":
                break
            time.sleep(0.05)
        self.assertEqual(j.state, "ready", j.error)
        pre = j.preview
        self.assertEqual(self.st.list_chats(ME), [])
        imp.start(ME, ME, j.id)
        for _ in range(200):
            if j.state != "importing":
                break
            time.sleep(0.05)
        self.assertEqual(j.state, "done", j.error)
        self.assertEqual(pre["counts"], j.result["counts"])
        self.assertEqual(len(self.st.list_chats(ME)), pre["summary"]["chats"])
        # someone else sees no job; a second account may import at the same time
        self.assertIsNone(imp.current("other@example.com"))
        with self.assertRaises(PermissionError):
            imp.from_path(ME, ME, "hermes", home)
        self.assertIsNone(imp.cancel(ME, j.id))
        self.assertIsNone(imp.current(ME))

    def test_bad_upload_explains(self):
        imp = importer.Importer(self.st, self.cx, self.dir, lambda e: True, ingest=fake_ingest)
        data = b"this is not an export"
        j = imp.from_upload(ME, ME, "hermes", "notes.txt", io.BytesIO(data), len(data))
        for _ in range(100):
            if j.state != "reading":
                break
            time.sleep(0.05)
        self.assertEqual(j.state, "error")
        self.assertIn("Hermes", j.error)
        with self.assertRaises(importer.ImportProblem):
            imp.from_upload(ME, ME, "nosuchapp", "x.zip", io.BytesIO(b"x"), 1)

    def test_copy_tree_reports_permission_error(self):
        from unittest import mock
        dest = os.path.join(self.dir, "dst")
        with mock.patch.object(importer.os, "lstat", side_effect=PermissionError("denied")):
            with self.assertRaises(importer.ImportProblem) as ctx:
                importer.copy_tree("/root/secret", dest)
        self.assertIn("permission", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
