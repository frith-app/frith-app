# dmgbuild settings for the Shiel Desktop installer window. Run by
# desktop/scripts/build-macos.sh:
#   dmgbuild -s dmgbuild-settings.py -D conf=<tauri.conf.json> -D app=<Shiel.app> \
#     -D icon=<icon.icns> "<volume>" <out.dmg>
# Window size and icon positions come from src-tauri/tauri.conf.json
# (bundle.macOS.dmg) so the artwork, Tauri's config and this file agree.
import json
import os

# dmgbuild execs this file without __file__, so the config path is passed in.
_conf_path = os.path.abspath(defines.get("conf", "src-tauri/tauri.conf.json"))  # noqa: F821
with open(_conf_path, encoding="utf-8") as _f:
    _conf = json.load(_f)
try:
    _dmg = _conf["bundle"]["macOS"]["dmg"]
    _w = int(_dmg["windowSize"]["width"])
    _h = int(_dmg["windowSize"]["height"])
    _app_pos = (int(_dmg["appPosition"]["x"]), int(_dmg["appPosition"]["y"]))
    _apps_pos = (int(_dmg["applicationFolderPosition"]["x"]),
                 int(_dmg["applicationFolderPosition"]["y"]))
    _background = os.path.normpath(os.path.join(
        os.path.dirname(_conf_path), _dmg["background"]))
except (KeyError, TypeError, ValueError) as _e:
    raise SystemExit(f"{_conf_path}: bundle.macOS.dmg is missing or incomplete: {_e!r}")

_app = defines.get("app")  # noqa: F821  (`defines` is injected by dmgbuild)
if not _app:
    raise SystemExit("dmgbuild-settings.py needs -D app=<path to Shiel.app>")
_icon = defines.get("icon")  # noqa: F821
_app_name = os.path.basename(_app.rstrip("/"))

format = "UDZO"
files = [_app]
symlinks = {"Applications": "/Applications"}
if _icon:
    icon = _icon
background = defines.get("background", _background)  # noqa: F821

window_rect = ((200, 120), (_w, _h))
default_view = "icon-view"
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
sidebar_width = 0
arrange_by = None
icon_size = 128
text_size = 13
label_pos = "bottom"
show_icon_preview = False
icon_locations = {_app_name: _app_pos, "Applications": _apps_pos}
