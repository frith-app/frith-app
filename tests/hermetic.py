"""Imported by every test module before any app module: config and secrets go to a scratch folder.

The app reads ~/.config/frith (webui.json, api-key, api-keys.json, imagegen.json, ...) at import time and writes
some of it later (account API keys, VAPID keys). Tests must never see or change that: a test that saw the real
webui.json could issue or revoke a real account's key. This points FRITH_CONFIG_DIR and every per-file override at
an empty scratch folder with a dummy llama-server key, so the tests run the same on this Mac and on a bare CI runner.
"""
import atexit
import os
import shutil
import sys
import tempfile

if "hostos" in sys.modules:   # too late: an app module already took its paths from the real config dir
    raise RuntimeError("import hermetic before any app module (hostos was imported first)")

DIR = tempfile.mkdtemp(prefix="frith-tests-")
atexit.register(shutil.rmtree, DIR, True)
CONFIG_DIR = os.path.join(DIR, "config")
os.makedirs(CONFIG_DIR, mode=0o700)
os.environ.update({
    "FRITH_CONFIG_DIR": CONFIG_DIR,
    "FRITH_WEBUI_CONFIG": os.path.join(CONFIG_DIR, "webui.json"),
    "FRITH_API_KEYS": os.path.join(CONFIG_DIR, "api-keys.json"),
    "FRITH_API_PROXY_CONFIG": os.path.join(CONFIG_DIR, "api-proxy.json"),
    "FRITH_TELEMETRY_DB": os.path.join(DIR, "telemetry.db"),
})
for k in [k for k in os.environ if k.startswith("QWEN4_")] + ["FRITH_GITHUB_TOKEN"]:
    os.environ.pop(k, None)   # names from before the rename, and a real token
with open(os.path.join(CONFIG_DIR, "api-key"), "w") as f:
    f.write("sk-test-not-a-real-key\n")
# No test may reach a real model server (on a dev machine llama-server listens on the default 8080):
# port 9 (discard) refuses at once. Tests that need a model start their own fake and set "upstream".
with open(os.path.join(CONFIG_DIR, "webui.json"), "w") as f:
    f.write('{"upstream": "http://127.0.0.1:9"}\n')
