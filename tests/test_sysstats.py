"""Tests for sysstats.py (the admin System tab) and its /api/admin/system route.
Run:  venv/bin/python -m unittest discover tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.accounts import admin  # noqa: E402
from shiel.ops import sysstats  # noqa: E402

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     5757.
Pages active:                                1712272.
Pages wired down:                             1000.
Pages purgeable:                               100.
File-backed pages:                           2000.
Anonymous pages:                             3100.
Pages occupied by compressor:                 500.
"""

NETSTAT = """Name       Mtu   Network       Address            Ipkts Ierrs     Ibytes    Opkts Oerrs     Obytes  Coll
lo0        16384 <Link#1>                      13477732     0 40672194011 13477732     0 40672194011     0
lo0        16384 127           127.0.0.1       13477732     - 40672194011 13477732     - 40672194011     -
en0        1500  <Link#11>   aa:bb:cc:dd:ee:ff 1000     0     5000     900     0     7000     0
en0        1500  192.168.1     192.168.1.5     1000     -     5000     900     -     7000     -
utun3      1380  <Link#20>                       50     0      600      40     0      800     0
"""

IOREG_GPU = """+-o AGXAcceleratorG13X  <class AGXAcceleratorG13X, id 0x1000000d1>
    {
      "model" = "Apple M1 Max"
      "gpu-core-count" = 32
      "PerformanceStatistics" = {"In use system memory"=700432384,"Alloc system memory"=53329772544,"Device Utilization %"=42,"Renderer Utilization %"=40}
    }
"""


class Parsers(unittest.TestCase):
    def test_vm_stat_counts_like_activity_monitor(self):
        m = sysstats.parse_vm_stat(VM_STAT, 64 * 2**30)
        page = 16384
        self.assertEqual(m["used"], (3100 - 100 + 1000 + 500) * page)   # app + wired + compressed
        self.assertEqual(m["cached"], (2000 + 100) * page)
        self.assertEqual(m["total"], 64 * 2**30)

    def test_meminfo(self):
        m = sysstats.parse_meminfo("MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 400 kB\nCached: 200 kB\n"
                                   "Buffers: 10 kB\nSwapTotal: 50 kB\nSwapFree: 20 kB\n")
        self.assertEqual(m["total"], 1000 * 1024)
        self.assertEqual(m["used"], 600 * 1024)
        self.assertEqual(m["swap_used"], 30 * 1024)

    def test_netstat_link_rows_only(self):
        n = sysstats.parse_netstat(NETSTAT)
        self.assertEqual(n["en0"], (5000, 7000))
        self.assertEqual(n["utun3"], (600, 800))        # a row without an address still parses
        self.assertEqual(len(n), 3)
        self.assertTrue(sysstats.VIRTUAL_IF.match("utun3") and sysstats.VIRTUAL_IF.match("lo0"))
        self.assertFalse(sysstats.VIRTUAL_IF.match("en0") or sysstats.VIRTUAL_IF.match("eth0")
                         or sysstats.VIRTUAL_IF.match("wlp2s0"))

    def test_proc_net_dev(self):
        text = ("Inter-|   Receive |  Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes\n"
                "    lo: 100 1 0 0 0 0 0 0 100 1 0 0 0 0 0 0\n  eth0: 2000 5 0 0 0 0 0 0 3000 4 0 0 0 0 0 0\n")
        self.assertEqual(sysstats.parse_proc_net_dev(text), {"lo": (100, 100), "eth0": (2000, 3000)})

    def test_gpu_parsers(self):
        g = sysstats.parse_ioreg_gpu(IOREG_GPU)[0]
        self.assertEqual((g["name"], g["cores"], g["util"], g["mem_alloc"]), ("Apple M1 Max", 32, 42, 53329772544))
        n = sysstats.parse_nvidia("NVIDIA RTX 4090, 37, 1024, 24564\n")[0]
        self.assertEqual((n["util"], n["mem_used"], n["mem_total"]), (37, 2**30, 24564 * 2**20))
        self.assertEqual(sysstats.parse_nvidia("garbage\n"), [])

    def test_disk_io(self):
        text = '"Statistics" = {"Bytes (Read)"=100,"Bytes (Write)"=50}\n"Statistics" = {"Bytes (Read)"=1,"Bytes (Write)"=2}'
        self.assertEqual(sysstats.parse_ioreg_disk(text), (101, 52))
        ds = "   8       0 sda 10 0 4 0 20 0 8 0 0 0 0\n   8       1 sda1 10 0 4 0 20 0 8 0 0 0 0\n"
        self.assertEqual(sysstats.parse_diskstats(ds, lambda n: n == "sda"), (4 * 512, 8 * 512))

    def test_disks_mark_what_they_hold(self):
        ds = sysstats.disks({"data": os.path.dirname(os.path.abspath(__file__))})
        self.assertTrue(ds)
        self.assertTrue(any("data" in d["holds"] for d in ds))
        for d in ds:
            self.assertGreater(d["total"], 0)
            self.assertEqual(d["used"] + d["free"], d["total"])

    def test_linux_mounts_container_fallback_and_excludes(self):
        import io
        # Container /proc/mounts: only overlay + /boot + nfs -> falls back to ("/", "System")
        proc = "overlay / overlay rw 0 0\n/dev/sda1 /boot ext4 rw 0 0\nsrv:/share /mnt/nfs nfs4 rw 0 0\n"
        with mock.patch.object(sysstats.hostos, "IS_MAC", False), \
                mock.patch("builtins.open", return_value=io.StringIO(proc)):
            self.assertEqual(sysstats.mounts(), [("/", "System")])
        # Real Linux /proc/mounts: keeps / and /home, skips /boot and /snap/*
        proc2 = "/dev/nvme0n1p2 / ext4 rw 0 0\n/dev/nvme0n1p1 /boot ext4 rw 0 0\n/dev/nvme0n1p3 /home btrfs rw 0 0\n"
        with mock.patch.object(sysstats.hostos, "IS_MAC", False), \
                mock.patch("builtins.open", return_value=io.StringIO(proc2)):
            self.assertEqual(sysstats.mounts(), [("/", "System"), ("/home", "home")])

    def test_disks_dedupes_fsid_and_falls_back_to_parent_mount(self):
        fake_vfs = lambda fsid: mock.Mock(f_blocks=100, f_frsize=4096, f_bavail=40, f_fsid=fsid)
        with mock.patch.object(sysstats.hostos, "IS_MAC", False), \
                mock.patch.object(sysstats.hostos, "IS_LINUX", True), \
                mock.patch.object(sysstats, "mounts", return_value=[("/", "System"), ("/home", "home")]), \
                mock.patch.object(sysstats.os, "statvfs", side_effect=[fake_vfs(42), fake_vfs(42)]), \
                mock.patch.object(sysstats.os, "stat", side_effect=lambda p: mock.Mock(st_dev=999 if "data" in p else 1)):
            ds = sysstats.disks({"data": "/home/me/data"})
        self.assertEqual(len(ds), 1)
        self.assertIn("data", ds[0]["holds"])

    def test_drm_gpu_name(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "vendor"), "w") as f:
                f.write("0x1002\n")
            with open(os.path.join(d, "device"), "w") as f:
                f.write("0x7550\n")
            self.assertEqual(sysstats._drm_gpu_name(d), "AMD GPU (0x7550)")
            with open(os.path.join(d, "product_name"), "w") as f:
                f.write("AMD Radeon AI PRO R9700\n")
            self.assertEqual(sysstats._drm_gpu_name(d), "AMD Radeon AI PRO R9700")


class ProcessMemory(unittest.TestCase):
    APP = "/srv/shiel"

    def test_classify(self):
        c = lambda exe, args: sysstats.classify_process(exe, args, self.APP)  # noqa: E731
        self.assertEqual(c("/opt/llama/llama-server", "/opt/llama/llama-server -m m.gguf"), "llm")
        self.assertEqual(c("/usr/bin/ollama", "ollama serve"), "llm")
        self.assertEqual(c("/bin/draw-things-cli", "draw-things-cli generate"), "img")
        self.assertEqual(c("Python", "python main.py --listen 127.0.0.1 --port 8188"), "img")
        self.assertEqual(c("Python", "python /srv/shiel/mlx_engine.py"), "img")
        self.assertEqual(c("Python", "python -I /srv/shiel/server.py"), "svc")
        self.assertEqual(c("Python", "python -I /srv/shiel/api_proxy.py"), "svc")
        self.assertEqual(c("node", "node /x/.bin/qwen serve --port 4170"), "svc")
        self.assertEqual(c("cloudflared", "cloudflared tunnel --config c.yml run"), "svc")
        # not Shiel's: another tunnel, a shell that merely mentions the folder, a browser
        self.assertIsNone(c("cloudflared", "cloudflared access tcp --hostname nas"))
        self.assertIsNone(c("zsh", "zsh -c cd /srv/shiel; ls"))
        self.assertIsNone(c("Safari", "/Applications/Safari.app/Contents/MacOS/Safari"))

    def test_parse_and_group_with_inherited_kinds(self):
        rss = """  1     0   1000 /sbin/launchd
 10     1   2000 /usr/bin/python3
 11    10    500 /usr/local/bin/claude
 12    11    100 /bin/zsh
 20     1 4000000 /opt/llama/llama-server
 30     1   3000 /Applications/Safari.app/Contents/MacOS/Safari
"""
        args = """  1 /sbin/launchd
 10 /usr/bin/python3 -I /srv/shiel/server.py
 11 claude --print
 12 /bin/zsh -c ls
 20 /opt/llama/llama-server -m /m/a.gguf
 30 /Applications/Safari.app/Contents/MacOS/Safari
"""
        procs = sysstats.parse_ps(rss, args)
        self.assertEqual(procs[1], (10, 1, 2000 * 1024, "/usr/bin/python3", "/usr/bin/python3 -I /srv/shiel/server.py"))
        g = sysstats.group_processes(procs, self.APP)
        self.assertEqual(g["llm"], {"bytes": 4000000 * 1024, "count": 1})
        self.assertEqual(g["svc"], {"bytes": (2000 + 500 + 100) * 1024, "count": 3})  # a Code agent and its shell
        self.assertEqual(g["img"], {"bytes": 0, "count": 0})

    def test_no_ps_means_no_breakdown(self):
        with mock.patch.object(sysstats, "_run", lambda *a, **k: ""):
            self.assertIsNone(sysstats.process_memory())


class Sampler(unittest.TestCase):
    def fake(self, readings):
        """Patches the readers to step through `readings` (cpu, net, io) one sample at a time."""
        it = iter(readings)
        state = {}

        def step():
            state["r"] = next(it)
        return step, [
            mock.patch.object(sysstats, "cpu_ticks", lambda: state["r"][0]),
            mock.patch.object(sysstats, "net_counters", lambda: state["r"][1]),
            mock.patch.object(sysstats, "disk_io", lambda: state["r"][2]),
            mock.patch.object(sysstats, "memory", lambda: {"total": 100, "used": 40}),
            mock.patch.object(sysstats, "gpus", lambda: [{"name": "G", "util": 12}]),
            mock.patch.object(sysstats, "process_memory", lambda: {
                "llm": {"bytes": 30, "count": 1}, "img": {"bytes": 2, "count": 1}, "svc": {"bytes": 1, "count": 4}}),
        ]

    def test_rates_between_readings(self):
        clock = iter([100.0, 110.0, 120.0])
        m = sysstats.Monitor(clock=lambda: next(clock))
        step, patches = self.fake([
            ((0, 100), {"en0": (0, 0)}, (0, 0)),
            ((50, 200), {"en0": (1000, 500)}, (2000, 4000)),
            ((50, 300), {"en0": (500, 600)}, (2000, 4000)),   # a counter that went backwards reads as 0
        ])
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        step()
        first = m.sample()
        self.assertIsNone(first["cpu"])
        self.assertEqual(len(m.history), 0)                    # no rates from one reading
        step()
        cur = m.sample()
        self.assertEqual(cur["cpu"], 50.0)
        self.assertEqual((cur["rx"], cur["tx"]), (100.0, 50.0))
        self.assertEqual((cur["read"], cur["write"]), (200.0, 400.0))
        self.assertEqual(m.history[-1], (110.0, 50.0, 12, 40, 100.0, 50.0, 200.0, 400.0, 30, 2, 1))
        self.assertEqual(cur["memory"]["parts"]["llm"], {"bytes": 30, "count": 1})
        step()
        cur = m.sample()
        self.assertEqual((cur["cpu"], cur["rx"], cur["tx"]), (0.0, 0, 10.0))

    def test_history_is_trimmed_and_thinned(self):
        m = sysstats.Monitor(clock=lambda: 10_000.0)
        m._thread = object()        # no sampler thread in tests
        m._host, m._boot = {"name": "t"}, 0
        m.current = {"t": 10_000.0}
        for i in range(1000):
            m.history.append((10_000.0 - 999 + i, float(i), None, 1, 2, 3, 4, 5, 6, 7, 8))
        with mock.patch.object(sysstats, "disks", lambda paths: []):
            snap = m.snapshot(window=600, points=100)
        self.assertEqual(len(snap["history"]), 100)
        self.assertTrue(all(r[0] >= 10_000.0 - 600 for r in snap["history"]))
        self.assertIsNone(snap["history"][0][2])               # a measure never read stays None
        self.assertEqual(list(snap["fields"]), list(sysstats.FIELDS))


class Route(unittest.TestCase):
    def test_system_route_is_admin_only(self):
        class H:
            headers = {}

            def _json(self, status, body):
                self.out = (status, body)

            def _send(self, status, body, *a, **k):
                self.out = (status, body)
        mon = mock.Mock()
        mon.snapshot.return_value = {"ok": True}
        ctx = {"cfg": {"admins": ["boss@example.com"]}, "tele": mock.Mock(), "data_dir": "/tmp",
               "imagegen": mock.Mock(SHARED="/tmp/img")}
        with mock.patch.object(sysstats, "get", return_value=mon) as get:
            h = H()
            admin.handle(h, "GET", "/api/admin/system", {"window": ["900"]}, "someone@example.com", ctx)
            self.assertEqual(h.out[0], 404)
            h = H()
            admin.handle(h, "GET", "/api/admin/system", {"window": ["900"]}, "boss@example.com", ctx)
            self.assertEqual(h.out, (200, {"ok": True}))
            mon.snapshot.assert_called_with(900)
            self.assertEqual(get.call_args[0][0], {"data": "/tmp", "images": "/tmp/img"})
            admin.handle(H(), "GET", "/api/admin/system", {"window": ["nope"]}, "boss@example.com", ctx)
            mon.snapshot.assert_called_with(3600)


if __name__ == "__main__":
    unittest.main()
