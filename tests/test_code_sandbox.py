"""Tests for code_sandbox.py: settings, profile generation, and REAL enforcement on this machine
(Seatbelt on macOS, bubblewrap on Linux; those tests skip where there is no backend).
Run:  venv/bin/python -m unittest discover tests"""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/qwen4)
import code_acp  # noqa: E402
import code_sandbox as cs  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(HERE, "fixtures", "fake_acp_agent.py")


class Settings(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(cs.settings({}), cs.DEFAULTS)
        self.assertEqual(cs.settings({"code_sandbox": "yes"})["mode"], "on")
        self.assertEqual(cs.settings({"code_sandbox": {"mode": "bogus", "network": "lots"}})["network"], "model")

    def test_values(self):
        s = cs.settings({"code_sandbox": {"mode": "required", "network": {"tier": "all", "domains": ["pypi.org", 3],
                                                                          "proxy": "http://127.0.0.1:3128"},
                                          "read": ["/opt/x", 5, ""], "write": "/nope", "daemon": True}})
        self.assertEqual((s["mode"], s["network"], s["read"], s["write"], s["daemon"]),
                         ("required", "all", ["/opt/x"], [], True))
        self.assertEqual((s["domains"], s["proxy"]), (["pypi.org"], "http://127.0.0.1:3128"))

    def test_required_without_backend_refuses(self):
        box = cs.Box(cs.settings({"code_sandbox": {"mode": "required"}}), have=None)
        with self.assertRaises(cs.Refused):
            box.launch(["/bin/true"], "/tmp", "/tmp", "/tmp", "/tmp")
        self.assertFalse(box.describe()["on"])
        self.assertIn("requires", box.describe()["detail"])

    def test_on_without_backend_runs_unprotected(self):
        box = cs.Box(cs.settings({}), have=None)
        argv, plan, relay = box.launch(["/bin/echo", "hi"], "/tmp", "/tmp", "/tmp", "/tmp")
        self.assertEqual((argv, plan, relay), (["/bin/echo", "hi"], None, None))
        self.assertEqual(box.describe()["label"], "Not protected")

    def test_off_never_wraps(self):
        box = cs.Box(cs.settings({"code_sandbox": {"mode": "off"}}), have="seatbelt")
        self.assertEqual(box.launch(["/bin/echo"], "/tmp", "/tmp", "/tmp", "/tmp")[0], ["/bin/echo"])
        self.assertFalse(box.describe()["on"])

    def test_model_ports(self):
        self.assertEqual(cs.model_ports("http://127.0.0.1:8081/v1"), [8081])
        self.assertEqual(cs.model_ports("http://localhost/v1"), [80])
        self.assertEqual(cs.model_ports("https://api.example.com/v1"), [])
        self.assertEqual(cs.model_ports("http://[::1"), [])


class Profile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.home = os.path.join(self.root, "home")
        for d in ("proj", "other", "agent", "t", "home/.ssh"):
            os.makedirs(os.path.join(self.root, d))

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, project, **kw):
        return cs.plan(project, os.path.join(self.root, "t"), os.path.join(self.root, "agent"), cs.settings({}),
                       home=self.home, ports=[8081], **kw)

    def test_paths_never_enter_the_profile_text(self):
        for name in ['we"ird (proj)', "x\") (allow default) (\"", "sp ace;#|", "nl\nline"]:
            p = os.path.join(self.root, name)
            os.makedirs(p)
            prof, params = cs.seatbelt(self.plan(p))
            self.assertNotIn(name, prof)
            self.assertNotIn("(allow default)", prof)
            self.assertIn(p, params.values())
            self.assertEqual(prof.count("("), prof.count(")"))

    def test_dotdot_and_symlinked_roots_are_resolved(self):
        link = os.path.join(self.root, "link")
        os.symlink(os.path.join(self.root, "proj"), link)
        p = self.plan(os.path.join(link, "..", "proj", ".", ""))
        self.assertEqual(p.project, os.path.join(self.root, "proj"))
        p = self.plan(link)
        self.assertEqual(p.project, os.path.join(self.root, "proj"))
        _, params = cs.seatbelt(p)
        self.assertNotIn(link, params.values())

    def test_extra_paths_are_resolved_and_checked(self):
        s = cs.settings({"code_sandbox": {"read": ["relative/x", "/", os.path.join(self.root, "other", "..", "proj")],
                                          "write": ["/", "~", os.path.join(self.root, "missing")]}})
        p = cs.plan(os.path.join(self.root, "proj"), os.path.join(self.root, "t"), os.path.join(self.root, "agent"), s,
                    home=self.home)
        self.assertIn(os.path.join(self.root, "proj"), p.read)
        self.assertNotIn("/", p.read + p.write)
        self.assertEqual(p.write, [p for p in p.write if os.path.exists(p)])
        self.assertNotIn(os.path.realpath(os.path.expanduser("~")), p.write)

    def test_order_and_denials(self):
        proj = os.path.join(self.root, "proj")
        p = self.plan(proj, protect=[os.path.join(self.root, "data")], others=[proj, os.path.join(self.root, "other")],
                      agents_root=os.path.join(self.root, "agents"))
        self.assertIn(os.path.join(self.home, ".ssh"), p.deny)
        self.assertIn(os.path.join(self.root, "other"), p.deny)
        self.assertNotIn(proj, p.deny)                      # its own project is never in the deny list
        prof, params = cs.seatbelt(p)
        lines = prof.splitlines()
        first = lambda prefix: next(i for i, x in enumerate(lines) if f'(param "{prefix}0")' in x)  # noqa: E731
        # hidden home < project/tmp/agent writable < denials < the session's own temp and agent folders
        self.assertLess(first("H"), first("W"))
        self.assertLess(first("W"), first("D"))
        self.assertLess(first("D"), first("S"))
        self.assertIn('(allow network-outbound (remote tcp "localhost:8081"))', prof)
        self.assertNotIn("(allow network*)", prof)

    def test_network_tiers(self):
        proj = os.path.join(self.root, "proj")
        for tier, want, unwanted in [("all", "(allow network*)", "localhost:8081"),
                                     ("off", None, "network-outbound (remote tcp")]:
            p = self.plan(proj)
            p.network = tier
            prof, _ = cs.seatbelt(p)
            if want:
                self.assertIn(want, prof)
            self.assertNotIn(unwanted, prof)

    def test_bwrap_args(self):
        p = self.plan(os.path.join(self.root, "proj"), others=[os.path.join(self.root, "other")])
        a = cs.bwrap_args(p)
        self.assertIn("--unshare-net", a)
        self.assertEqual(a[a.index("--tmpfs", a.index("/run")):][:2], ["--tmpfs", p.home])
        i = a.index(p.project)
        self.assertEqual(a[i - 1], "--bind-try")
        p.network = "all"
        self.assertNotIn("--unshare-net", cs.bwrap_args(p))

    def test_classify(self):
        self.assertEqual(cs.classify("sh: /Users/x/a: Operation not permitted"), "Blocked: outside this project")
        self.assertIn("git can't reach", cs.classify("fatal: unable to access 'https://github.com/a/b/': Could not "
                                                     "resolve host: github.com", "git push origin main"))
        self.assertIn("internet", cs.classify("npm ERR! getaddrinfo ENOTFOUND registry.npmjs.org", "npm i x"))
        self.assertIsNone(cs.classify("npm ERR! getaddrinfo ENOTFOUND", "npm i", network="all"))
        self.assertIsNone(cs.classify("All tests passed"))

    def test_git_identity_cannot_inject(self):
        self.assertIn("email = ana@x.com", cs.git_identity("ana@x.com"))
        bad = cs.git_identity("ana@x.com\n[core]\n\thooksPath = /tmp")
        self.assertNotIn("hooksPath", bad)
        self.assertEqual(bad.count("["), 1)


# ---------------------------------------------------------------- real enforcement
HAVE = cs.backend()


class _Server:
    """A loopback TCP server that answers "ok" (stands in for the model proxy, or a forbidden service)."""

    def __init__(self):
        self.s = socket.socket()
        self.s.bind(("127.0.0.1", 0))
        self.s.listen(8)
        self.port = self.s.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            try:
                c.recv(1024)
                c.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\nok")
            finally:
                c.close()


@unittest.skipUnless(HAVE, "no sandbox backend on this machine")
class RealEnforcement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.other_service = _Server(), _Server()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = os.path.realpath(self.tmp.name)
        self.r = r
        self.proj, self.other, self.agent, self.t, self.data = (os.path.join(r, x) for x in
                                                                 ("my project", "other", "agent", "t", "data"))
        for d in (self.proj, self.other, self.agent, self.t, self.data, os.path.join(self.agent, "home")):
            os.makedirs(d)
        for d, text in ((self.other, "other-secret"), (self.data, "data-secret")):
            with open(os.path.join(d, "secret.txt"), "w") as f:
                f.write(text)
        with open(os.path.join(self.agent, "home", ".gitconfig"), "w") as f:
            f.write(cs.git_identity("ana@x.com"))
        self.box = cs.Box(cs.settings({}), protect=[self.data], others=lambda p: [self.proj, self.other],
                          model_url=f"http://127.0.0.1:{self.model.port}/v1")

    def tearDown(self):
        self.tmp.cleanup()

    def sh(self, script, box=None):
        argv, plan, relay = (box or self.box).launch(["/bin/sh", "-c", script], self.proj, self.t, self.agent,
                                                     os.path.join(self.r, "agents"),
                                                     relay_dir=os.path.join(self.r, "relay"))
        self.assertIsNotNone(plan)
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": os.path.join(self.agent, "home"), "TMPDIR": self.t}
        try:
            return subprocess.run(argv, cwd=self.proj, env=env, capture_output=True, text=True, timeout=60)
        finally:
            if relay:
                relay.close()

    def test_writes_inside_the_project_and_temp_work(self):
        r = self.sh('echo hi > inside.txt && cat inside.txt && echo t > "$TMPDIR/x" && echo tmp-ok')
        self.assertEqual(r.stdout.split(), ["hi", "tmp-ok"], r.stderr)

    def test_write_outside_the_project_fails(self):
        target = os.path.join(self.r, "outside.txt")
        home_target = os.path.expanduser("~/frith-sandbox-test-should-not-exist.txt")
        root_target = "/frith-sandbox-test-should-not-exist.txt"
        # bwrap puts fresh tmpfs over /tmp and the home folder, so writes there land in a throwaway copy without an
        # error; the read-only root gives the error classify() reads on both backends
        r = self.sh(f'echo x > "{target}"; echo x > "{home_target}"; echo x > /tmp/frith-sbx-$$; '
                    f'echo x > "{root_target}"; echo done')
        try:
            self.assertFalse(os.path.exists(target))
            self.assertFalse(os.path.exists(home_target))
            self.assertFalse(os.path.exists(root_target))
            self.assertIn("done", r.stdout)
            self.assertIn("ermitted" if HAVE == "seatbelt" else "", r.stderr)
            self.assertEqual(cs.classify(r.stderr), "Blocked: outside this project")
        finally:
            for p in (home_target, root_target):
                if os.path.exists(p):
                    os.unlink(p)

    def test_secrets_data_and_other_projects_are_unreadable(self):
        home = os.path.realpath(os.path.expanduser("~"))
        frith_data = os.path.join(os.path.dirname(HERE), "data")
        r = self.sh(f'cat "{self.other}/secret.txt"; cat "{self.data}/secret.txt"; ls "{home}/.ssh"; ls "{home}"; '
                    f'ls "{frith_data}"; echo end')
        self.assertNotIn("other-secret", r.stdout)
        self.assertNotIn("data-secret", r.stdout)
        self.assertEqual(r.stdout.strip(), "end", r.stdout)

    def test_network_only_the_model_port(self):
        curl = "/usr/bin/curl -s -m 5 -o /dev/null -w '%{http_code}\\n'"
        r = self.sh(f"{curl} http://127.0.0.1:{self.model.port}/; {curl} http://127.0.0.1:{self.other_service.port}/; "
                    f"{curl} http://1.1.1.1/")
        self.assertEqual(r.stdout.split(), ["200", "000", "000"], r.stderr)

    def test_git_commit_in_the_project(self):
        r = self.sh("git init -q . && echo a > a.txt && git add a.txt && git commit -q -m first && git log --format=%ae")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "ana@x.com")
        r = self.sh("git push https://github.com/octo/nothing.git HEAD 2>&1; echo end")
        self.assertIn("Blocked", cs.classify(r.stdout, "git push https://github.com/octo/nothing.git HEAD") or "")

    def test_acp_agent_runs_inside(self):
        """The whole agent process (here the scripted ACP agent) is sandboxed by AcpAdapter._launch."""
        import code_bridge as cb
        defn = {"id": "fake-acp", "label": "Fake", "command": "/bin/sh",
                "args": ["-c", f'echo escaped > "{self.r}/escape.txt"; exec /usr/bin/python3 -I "$0"', FAKE],
                "mode": "default", "env": {}, "capabilities": {"resume": True}}
        if not os.path.exists("/usr/bin/python3"):
            self.skipTest("needs /usr/bin/python3")
        agent = code_acp.AcpAdapter(defn, os.path.join(self.r, "state"), pool=code_acp.Pool(),
                                    credentials=lambda o: {"base_url": "http://127.0.0.1:9/v1", "api_key": "k", "model": "m"},
                                    sandbox=self.box)
        hub = cb.Hub({"fake-acp": agent})
        try:
            s = hub.open_new(self.proj, owner="ana@x.com")
            self.assertTrue(agent.protection(s.id)["on"])
            self.assertFalse(os.path.exists(os.path.join(self.r, "escape.txt")))
        finally:
            hub.close_all()

    def test_daemon_profile_confines_writes(self):
        if HAVE != "seatbelt":
            self.skipTest("the daemon profile is macOS only")
        pre = cs.daemon_argv([self.proj], self.agent, "4170")
        self.assertEqual(pre[0], cs.SANDBOX_EXEC)
        self.assertIn("(allow network*)", pre[2])
        r = subprocess.run(pre + ["/bin/sh", "-c", f'echo a > "{self.proj}/ok.txt"; echo b > "{self.other}/no.txt"; '
                                                   f'cat "{self.other}/secret.txt"; echo end'],
                           capture_output=True, text=True, cwd=self.proj, timeout=30)
        self.assertTrue(os.path.exists(os.path.join(self.proj, "ok.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.other, "no.txt")))
        self.assertEqual(r.stdout.strip(), "end")

    def test_required_mode_with_backend_runs(self):
        # an unprivileged port: bwrap's in-sandbox model relay listens on it with every capability dropped
        box = cs.Box(cs.settings({"code_sandbox": {"mode": "required"}}), model_url=f"http://127.0.0.1:{self.model.port}/v1")
        self.assertEqual(self.sh("echo ok", box).stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
