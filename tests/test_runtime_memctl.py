"""Tests for shiel.runtime.memctl: MemorySnapshot, can_fit, reclaim, and CUDA checkpoint."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401

from shiel.runtime import memctl  # noqa: E402

GIB = 1024 ** 3


class SnapshotTests(unittest.TestCase):
    def test_macos_unified_snapshot_and_pressure(self):
        mem_ok = lambda: {  # noqa: E731
            "total": 64 * GIB,
            "used": 24 * GIB,
            "cached": 16 * GIB,
            "wired": 12 * GIB,
            "compressed": 1 * GIB,
            "swap_total": 8 * GIB,
            "swap_used": 0.5 * GIB,
        }
        gpus = lambda: [{"name": "Apple M3 Max", "mem_used": 10 * GIB}]  # noqa: E731
        snap = memctl.snapshot(
            mem_fn=mem_ok,
            gpu_fn=gpus,
            platform_override="mac",
            sysctl_fn=lambda _k: "49152",  # 48 GiB
        )
        self.assertEqual(snap.platform, "mac")
        self.assertTrue(snap.unified)
        self.assertEqual(snap.metal_budget_gb, 48.0)
        self.assertEqual(snap.pressure, "ok")

        # Fallback when iogpu.wired_limit_mb is 0 -> 0.72 * total_ram_gb
        snap_fb = memctl.snapshot(
            mem_fn=mem_ok,
            gpu_fn=gpus,
            platform_override="mac",
            sysctl_fn=lambda _k: "0",
        )
        self.assertAlmostEqual(snap_fb.metal_budget_gb, round(0.72 * 64.0, 3), places=2)

        # Tight when wired > 0.72 * metal_budget_gb (e.g. 36 > 0.72 * 48 = 34.56)
        mem_tight = lambda: {  # noqa: E731
            "total": 64 * GIB, "used": 40 * GIB, "cached": 10 * GIB,
            "wired": 36 * GIB, "compressed": 2 * GIB, "swap_total": 8 * GIB, "swap_used": 2 * GIB,
        }
        self.assertEqual(
            memctl.snapshot(mem_fn=mem_tight, gpu_fn=gpus, platform_override="mac", sysctl_fn=lambda _: "49152").pressure,
            "tight",
        )

        # Critical when wired > 0.85 * metal_budget_gb (42 > 40.8)
        mem_crit = lambda: {  # noqa: E731
            "total": 64 * GIB, "used": 50 * GIB, "cached": 4 * GIB,
            "wired": 42 * GIB, "compressed": 4 * GIB, "swap_total": 8 * GIB, "swap_used": 4 * GIB,
        }
        self.assertEqual(
            memctl.snapshot(mem_fn=mem_crit, gpu_fn=gpus, platform_override="mac", sysctl_fn=lambda _: "49152").pressure,
            "critical",
        )
        self.assertIsInstance(snap.to_dict(), dict)

    def test_mac_metal_budget_prefers_device_working_set(self):
        ws = 55662788608  # recommendedMaxWorkingSetSize of a 64 GB M1 Max
        # Unset wired limit: the device's working set wins over the 72% guess.
        self.assertAlmostEqual(
            memctl._mac_metal_budget_gb(64.0, sysctl_fn=lambda _k: "0", metal_fn=lambda: ws), 51.84, places=2)
        # An explicit iogpu.wired_limit_mb still wins.
        self.assertEqual(
            memctl._mac_metal_budget_gb(64.0, sysctl_fn=lambda _k: "49152", metal_fn=lambda: ws), 48.0)
        # Unreadable or implausible readings fall back to 72% of RAM.
        for bad in (lambda: 0, lambda: 200 * GIB, lambda: (_ for _ in ()).throw(OSError())):
            self.assertAlmostEqual(
                memctl._mac_metal_budget_gb(64.0, sysctl_fn=lambda _k: "0", metal_fn=bad), 46.08, places=2)

    def test_linux_discrete_snapshot_and_zram(self):
        mem_fn = lambda: {  # noqa: E731
            "total": 64 * GIB, "used": 20 * GIB, "cached": 12 * GIB,
            "swap_total": 16 * GIB, "swap_used": 1 * GIB,
        }
        gpu_fn = lambda: [{"name": "RTX 4090", "mem_total": 24 * GIB, "mem_used": 2 * GIB}]  # noqa: E731
        snap = memctl.snapshot(
            mem_fn=mem_fn,
            gpu_fn=gpu_fn,
            platform_override="linux",
            zram_fn=lambda: 8.0,
        )
        self.assertEqual(snap.platform, "linux")
        self.assertFalse(snap.unified)
        self.assertEqual(snap.vram_total_gb, 24.0)
        self.assertEqual(snap.vram_free_gb, 22.0)
        self.assertEqual(snap.zram_gb, 8.0)
        self.assertEqual(snap.pressure, "ok")

        gpu_crit = lambda: [{"name": "RTX 4090", "mem_total": 24 * GIB, "mem_used": 23.5 * GIB}]  # noqa: E731
        self.assertEqual(
            memctl.snapshot(mem_fn=mem_fn, gpu_fn=gpu_crit, platform_override="linux", zram_fn=lambda: 0.0).pressure,
            "critical",
        )

    def test_windows_excludes_wddm_shared_vram(self):
        mem_fn = lambda: {  # noqa: E731
            "total": 64 * GIB, "used": 16 * GIB, "avail": 48 * GIB, "cached": 0,
            "swap_total": 8 * GIB, "swap_used": 0,
        }
        gpu_fn = lambda: [  # noqa: E731
            {"name": "RTX 4070", "mem_total": 12 * GIB, "mem_used": 2 * GIB},
            {"name": "WDDM Shared", "mem_total": 32 * GIB, "mem_used": 0, "shared": True},
            {"name": "Microsoft Basic Display", "mem_total": 1 * GIB, "mem_used": 0},
        ]
        snap = memctl.snapshot(mem_fn=mem_fn, gpu_fn=gpu_fn, platform_override="windows")
        self.assertEqual(snap.platform, "windows")
        self.assertFalse(snap.unified)
        self.assertEqual(snap.vram_total_gb, 12.0)
        self.assertEqual(snap.vram_free_gb, 10.0)


class CanFitAndLoadModeTests(unittest.TestCase):
    def test_can_fit_unified_mac(self):
        snap = memctl.MemorySnapshot(
            platform="mac",
            unified=True,
            total_ram_gb=64.0,
            used_ram_gb=24.0,
            avail_ram_gb=40.0,
            cached_gb=10.0,
            wired_gb=12.0,
            metal_budget_gb=48.0,  # 0.85 * 48 - 12 = 28.8 GB metal headroom
        )
        ok, _ = memctl.can_fit(24.0, snap=snap)
        self.assertTrue(ok)
        ok_extra, reason = memctl.can_fit(24.0, snap=snap, extra_used_vram_gb=6.0)
        self.assertFalse(ok_extra)
        self.assertIn("Metal", reason)

    def test_can_fit_metal_fraction(self):
        snap = memctl.MemorySnapshot(
            platform="mac", unified=True, total_ram_gb=64.0, used_ram_gb=10.0, avail_ram_gb=50.0,
            cached_gb=4.0, swap_total_gb=0.0, swap_used_gb=0.0, wired_gb=4.7, compressed_gb=0.0,
            vram_total_gb=51.84, vram_used_gb=0.0, vram_free_gb=47.0, metal_budget_gb=51.84,
            zram_gb=0.0, pressure="ok")
        self.assertFalse(memctl.can_fit(40.0, snap=snap)[0])            # 0.85 * 51.84 - 4.7 = 39.4
        self.assertTrue(memctl.can_fit(40.0, snap=snap, metal_fraction=0.92)[0])  # 43.0
        self.assertFalse(memctl.can_fit(47.0, snap=snap, metal_fraction=5)[0])    # clamped: 0.98 * 51.84 - 4.7 = 46.1

    def test_can_fit_committed_models_are_a_floor_not_an_addition(self):
        def mac(wired):
            return memctl.MemorySnapshot(platform="mac", unified=True, total_ram_gb=64.0, avail_ram_gb=40.0,
                                         cached_gb=20.0, wired_gb=wired, metal_budget_gb=48.0)  # 40.8 GB cap

        # Measured already (wired) or not (an idle model can be unwired): counted once either way.
        self.assertTrue(memctl.can_fit(8.0, snap=mac(32.0), committed_vram_gb=30.0)[0])
        self.assertTrue(memctl.can_fit(8.0, snap=mac(4.0), committed_vram_gb=30.0)[0])
        self.assertFalse(memctl.can_fit(12.0, snap=mac(4.0), committed_vram_gb=30.0)[0])

        card = memctl.MemorySnapshot(platform="linux", unified=False, total_ram_gb=64.0, avail_ram_gb=48.0,
                                     vram_total_gb=24.0, vram_used_gb=12.5, vram_free_gb=11.5)
        self.assertTrue(memctl.can_fit(8.0, snap=card, committed_vram_gb=12.0)[0])
        self.assertFalse(memctl.can_fit(8.0, snap=card, committed_vram_gb=18.0)[0])  # more than the card holds

    def test_can_fit_discrete_windows_strict_dedicated_vram(self):
        snap = memctl.MemorySnapshot(
            platform="windows",
            unified=False,
            total_ram_gb=64.0,
            avail_ram_gb=48.0,
            vram_total_gb=12.0,
            vram_used_gb=2.0,
            vram_free_gb=10.0,
        )
        ok, _ = memctl.can_fit(9.0, 20.0, snap=snap)
        self.assertTrue(ok)
        no, reason = memctl.can_fit(11.0, 0.0, snap=snap)
        self.assertFalse(no)
        self.assertIn("WDDM", reason)

    def test_validate_load_mode(self):
        mode, warn = memctl.validate_load_mode("mlock", switchable=True)
        self.assertEqual(mode, "mmap")
        self.assertIsNotNone(warn)

        mode2, warn2 = memctl.validate_load_mode("mmap+mlock", switchable=True)
        self.assertEqual(mode2, "mmap")
        self.assertIsNotNone(warn2)

        mode3, warn3 = memctl.validate_load_mode("mlock", switchable=False)
        self.assertEqual(mode3, "mlock")
        self.assertIsNone(warn3)

        snap_ok = memctl.MemorySnapshot(platform="linux", unified=False, avail_ram_gb=32.0, pressure="ok")
        mode4, warn4 = memctl.validate_load_mode("dio", switchable=True, snap=snap_ok)
        self.assertEqual(mode4, "dio")
        self.assertIsNotNone(warn4)


class SwapAndCheckpointPrimitivesTests(unittest.TestCase):
    def test_detect_zram(self):
        with tempfile.TemporaryDirectory() as tmp:
            swaps = os.path.join(tmp, "swaps")
            with open(swaps, "w", encoding="utf-8") as f:
                f.write(
                    "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
                    "/dev/nvme0n1p2                          partition\t8388604\t\t0\t\t-2\n"
                    "/dev/zram0                              partition\t4194304\t\t1024\t\t100\n"
                    "/dev/zram1                              partition\t4194304\t\t0\t\t100\n"
                )
            self.assertEqual(memctl.detect_zram(swaps), 8.0)
            self.assertEqual(memctl.detect_zram(os.path.join(tmp, "missing")), 0.0)

    def test_cgroup_path_and_reclaim(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc_root = os.path.join(tmp, "proc")
            cg_root = os.path.join(tmp, "cgroup")
            pid_dir = os.path.join(proc_root, "1234")
            unit_dir = os.path.join(cg_root, "user.slice", "shiel.scope")
            os.makedirs(pid_dir)
            os.makedirs(unit_dir)

            with open(os.path.join(pid_dir, "cgroup"), "w", encoding="utf-8") as f:
                f.write("0::/user.slice/shiel.scope\n")
            with open(os.path.join(unit_dir, "memory.current"), "w", encoding="utf-8") as f:
                f.write(str(4 * GIB))
            reclaim_file = os.path.join(unit_dir, "memory.reclaim")
            with open(reclaim_file, "w", encoding="utf-8") as f:
                f.write("0")

            found = memctl.cgroup_path_for_pid(1234, proc_root=proc_root, cgroup_root=cg_root)
            self.assertEqual(found, unit_dir)

            res = memctl.cgroup_reclaim(1234, 512 * 1024 * 1024, proc_root=proc_root, cgroup_root=cg_root)
            self.assertTrue(res.ok)
            self.assertTrue(res.supported)
            with open(reclaim_file, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), str(512 * 1024 * 1024))

    def test_parse_anonymous_vmas_skips_gguf_and_file_mappings(self):
        maps = "\n".join([
            # Small anonymous region (< 4 MiB) -> skip
            "00400000-00410000 rw-p 00000000 00:00 0",
            # Large anonymous rw-p -> KEEP (16 MiB)
            "7f0000000000-7f0001000000 rw-p 00000000 00:00 0",
            # File-backed GGUF weights (even if rw-p / r--p) -> MUST SKIP
            "7f0010000000-7f0410000000 r--p 00000000 fd:01 12345 /home/user/models/Qwen4-35B.gguf",
            "7f0410000000-7f0510000000 rw-p 00000000 00:00 0 /home/user/models/Qwen4-35B.gguf",
            "7f0510000000-7f0610000000 rw-p 00000000 00:00 0 /models/adapter.safetensors",
            # Shared rw-s -> skip
            "7f0610000000-7f0710000000 rw-s 00000000 00:00 0",
            # Stack -> skip
            "7fff00000000-7fff01000000 rw-p 00000000 00:00 0 [stack]",
            # Named anon region (32 MiB) -> KEEP
            "7f0800000000-7f0802000000 rw-p 00000000 00:00 0 [anon:llama_kv]",
        ])
        vmas = memctl.parse_anonymous_vmas(maps, min_bytes=4 * 1024 * 1024)
        self.assertEqual(
            vmas,
            [
                (0x7F0000000000, 16 * 1024 * 1024),
                (0x7F0800000000, 32 * 1024 * 1024),
            ],
        )

    def test_cuda_checkpoint_availability_and_suspend_resume(self):
        self.assertTrue(
            memctl.cuda_checkpoint_available(
                which_fn=lambda n: "/usr/bin/cuda-checkpoint" if n == "cuda-checkpoint" else None,
                nvidia_smi_fn=lambda: "570.86.16\n",
            )
        )
        self.assertFalse(
            memctl.cuda_checkpoint_available(
                which_fn=lambda n: "/usr/bin/cuda-checkpoint",
                nvidia_smi_fn=lambda: "550.54.14\n",
            )
        )
        self.assertFalse(
            memctl.cuda_checkpoint_available(
                which_fn=lambda _n: None,
                nvidia_smi_fn=lambda: "570.86.16\n",
            )
        )

        calls = []

        def fake_run(cmd):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        s_res = memctl.cuda_checkpoint_suspend(4321, run_fn=fake_run)
        self.assertTrue(s_res.ok)
        self.assertEqual(
            calls,
            [
                ["cuda-checkpoint", "--action", "lock", "--pid", "4321"],
                ["cuda-checkpoint", "--action", "checkpoint", "--pid", "4321"],
            ],
        )

        calls.clear()
        r_res = memctl.cuda_checkpoint_resume(4321, run_fn=fake_run)
        self.assertTrue(r_res.ok)
        self.assertEqual(
            calls,
            [
                ["cuda-checkpoint", "--action", "restore", "--pid", "4321"],
                ["cuda-checkpoint", "--action", "unlock", "--pid", "4321"],
            ],
        )

        def missing_run(cmd):
            raise FileNotFoundError(cmd[0])

        miss = memctl.cuda_checkpoint_suspend(4321, run_fn=missing_run)
        self.assertFalse(miss.ok)
        self.assertFalse(miss.supported)

    def test_advise_pageout_and_prepare_sleep_reclaim_never_raise(self):
        res = memctl.prepare_sleep_reclaim(os.getpid())
        self.assertIsInstance(res, memctl.ActionResult)
        self.assertIsInstance(res.to_dict(), dict)


if __name__ == "__main__":
    unittest.main()
