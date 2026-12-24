"""Headless end-to-end test for the Lip Sync extension.

Install the extension into the ``user_default`` repository first, then run inside Blender:

    blender -b --factory-startup --online-mode --python-exit-code 1 \
        --python tests/test_lipsync.py -- path/to/speech.wav

Covers dependency loading, eSpeak phonemization, the Vosk model download worker and audio baking
for the Sprite Sheet, Shape Keys and Pose Assets animators. Exits with 1 if any check fails.
"""
import os
import platform
import sys
import time
import traceback

import addon_utils
import bpy
from bpy_extras import anim_utils

WAV = sys.argv[sys.argv.index("--") + 1]
MODULE = "bl_ext.user_default.iocgpoly_lip_sync"
LANG = "en-us"
results = []


def log(*args):
    print(*args, flush=True)


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    log(f"CHECK {'PASS' if cond else 'FAIL'}: {name} {detail}")


def make_active(obj):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def assigned_channelbag(anim_data):
    return anim_utils.action_get_channelbag_for_slot(anim_data.action, anim_data.action_slot)


def count_keys(channelbag, data_path=None):
    return sum(len(fc.keyframe_points) for fc in channelbag.fcurves if data_path in (None, fc.data_path))


log(f"Blender {bpy.app.version_string}, Python {platform.python_version()}, {platform.system()} {platform.machine()}")

addon_utils.enable(MODULE, default_set=True, handle_error=lambda e: traceback.print_exc())
check("addon enabled", MODULE in bpy.context.preferences.addons)

# espeak-ng copies its data path into a 160 byte buffer on macOS/Linux and exits the process when it
# gets truncated. Fall back to a relative path so the test also runs from deeply nested profiles.
espeak_data_path = os.environ.get("ESPEAK_DATA_PATH", "")
if platform.system() != "Windows" and len(espeak_data_path) >= 160:
    log(f"Note: ESPEAK_DATA_PATH is {len(espeak_data_path)} bytes, using a relative path instead")
    os.chdir(os.path.dirname(espeak_data_path))
    os.environ["ESPEAK_DATA_PATH"] = os.path.basename(espeak_data_path)

from bl_ext.user_default.iocgpoly_lip_sync.Core.Animator.LIPSYNC_SpriteSheetAnimator import (  # noqa: E402
    LIPSYNC_SpriteSheetAnimator,
)
from bl_ext.user_default.iocgpoly_lip_sync.Core.LIPSYNC2D_VoskHelper import LIPSYNC2D_VoskHelper  # noqa: E402

# Native wheels and eSpeak
try:
    import _cffi_backend
    import regex
    import rpds  # noqa: F401
    import vosk  # noqa: F401

    check("native wheels import", True, f"cffi={_cffi_backend.__version__} regex={regex.__version__}")
except Exception:
    traceback.print_exc()
    check("native wheels import", False)

from phonemizer.backend import EspeakBackend  # noqa: E402

phonemes = EspeakBackend(LANG).phonemize(["hello world"])
check("espeak phonemize", phonemes and phonemes[0].strip(), repr(phonemes))

# Language list and model download through the add-on's own worker process
prefs = bpy.context.preferences.addons[MODULE].preferences
langs = [item[0] for item in LIPSYNC2D_VoskHelper.get_available_langs_online()]
check("language list fetched", LANG in langs, f"{len(langs)} languages")
prefs.current_lang = LANG  # The update callback spawns the download worker
started = time.time()
while (
    LIPSYNC2D_VoskHelper.worker_proc is not None
    and LIPSYNC2D_VoskHelper.worker_proc.poll() is None
    and time.time() - started < 600
):
    time.sleep(1)
worker_rc = LIPSYNC2D_VoskHelper.worker_proc.returncode if LIPSYNC2D_VoskHelper.worker_proc else None
LIPSYNC2D_VoskHelper.check_worker_finished()
models = sorted(p.name for p in LIPSYNC2D_VoskHelper.get_extension_path("cache").iterdir())
check(
    "model downloaded by worker",
    worker_rc == 0 and any(LANG in m for m in models) and not prefs.is_downloading,
    f"rc={worker_rc} {models}",
)

# Dialogue in the Sequencer
scene = bpy.context.scene
scene.render.fps = 24
scene.frame_end = 130
scene.sequence_editor_create()
scene.sequence_editor.strips.new_sound("speech", WAV, 1, 1)

# Sprite Sheet
try:
    bpy.ops.mesh.primitive_plane_add()
    plane = bpy.context.active_object
    make_active(plane)
    r = bpy.ops.object.set_lipsync_custom_properties()
    check("spritesheet: add lip sync on selection", r == {"FINISHED"} and plane.lipsync2d_props.lip_sync_2d_initialized)
    r = bpy.ops.sound.cgp_analyze_audio()
    channelbag = assigned_channelbag(plane.animation_data)
    data_path = "lipsync2d_props.lip_sync_2d_sprite_sheet_index"
    n = count_keys(channelbag, data_path)
    check("spritesheet: bake audio inserts keyframes", r == {"FINISHED"} and n > 5, f"{n} keys")
    interpolations = {kp.interpolation for fc in channelbag.fcurves for kp in fc.keyframe_points}
    check("spritesheet: constant interpolation", interpolations == {"CONSTANT"}, str(interpolations))
    LIPSYNC_SpriteSheetAnimator().clear_previous_keyframes(plane)
    check("spritesheet: clear previous keyframes", count_keys(channelbag, data_path) == 0)
except Exception:
    traceback.print_exc()
    check("spritesheet: no exception", False)

# Shape Keys
try:
    bpy.ops.mesh.primitive_cube_add()
    head = bpy.context.active_object
    head.shape_key_add(name="Basis")
    for name in ("Closed", "Open", "Round", "Wide"):
        head.shape_key_add(name=name, from_mix=False)
    make_active(head)
    bpy.ops.object.set_lipsync_custom_properties()
    props = head.lipsync2d_props
    props.lip_sync_2d_lips_type = "SHAPEKEYS"
    shape_keys = {
        "PP": "Closed", "FF": "Closed", "TH": "Open", "DD": "Open", "kk": "Open", "CH": "Wide", "SS": "Wide",
        "nn": "Open", "RR": "Round", "aa": "Open", "E": "Wide", "ih": "Wide", "oh": "Round", "ou": "Round",
    }
    for viseme, shape_key in shape_keys.items():
        setattr(props, f"lip_sync_2d_viseme_shape_keys_{viseme}", shape_key)
    r = bpy.ops.sound.cgp_analyze_audio()
    channelbag = assigned_channelbag(head.data.shape_keys.animation_data)
    n = count_keys(channelbag)
    check(
        "shapekeys: bake audio inserts keyframes",
        r == {"FINISHED"} and n > 5,
        f"{n} keys on {sorted({fc.data_path for fc in channelbag.fcurves})}",
    )
except Exception:
    traceback.print_exc()
    check("shapekeys: no exception", False)

# Pose Assets
try:
    bpy.ops.object.armature_add()
    rig = bpy.context.active_object
    make_active(rig)
    bpy.ops.object.mode_set(mode="POSE")
    bone = rig.pose.bones[0]
    poses = {}
    pose_locations = {"Closed": (0, 0, 0), "Open": (0, 0, -0.3), "Round": (0, 0.2, -0.1), "Wide": (0.2, 0, -0.15)}
    for pose_name, location in pose_locations.items():
        if rig.animation_data:
            rig.animation_data.action = None
        bone.location = location
        bone.keyframe_insert("location", frame=1)
        action = rig.animation_data.action
        action.name = f"Mouth_{pose_name}"
        action.asset_mark()
        action.use_fake_user = True
        poses[pose_name] = action
    rig.animation_data.action = None
    bone.location = (0, 0, 0)
    bpy.ops.object.mode_set(mode="OBJECT")
    r = bpy.ops.object.set_lipsync_custom_properties()
    props = rig.lipsync2d_props
    check("poseassets: add lip sync on selection", r == {"FINISHED"} and props.lip_sync_2d_lips_type == "POSEASSETS")
    for viseme, pose_name in dict(shape_keys, sil="Closed").items():
        setattr(props, f"lip_sync_2d_viseme_pose_{viseme}", poses[pose_name])
    r = bpy.ops.sound.cgp_analyze_audio()
    channelbag = assigned_channelbag(rig.animation_data)
    n = count_keys(channelbag)
    z_values = sorted({
        round(kp.co.y, 2)
        for fc in channelbag.fcurves
        if fc.data_path.endswith("location") and fc.array_index == 2
        for kp in fc.keyframe_points
    })
    check(
        "poseassets: bake audio inserts keyframes from pose assets",
        r == {"FINISHED"} and n > 5 and -0.3 in z_values,
        f"{n} keys, z values {z_values}",
    )
    r = bpy.ops.object.remove_lip_sync_animations(animation_type="POSEASSETS")
    check("poseassets: remove animations", r == {"FINISHED"})
except Exception:
    traceback.print_exc()
    check("poseassets: no exception", False)

failed = [name for name, ok in results if not ok]
log(f"SUMMARY: {len(results) - len(failed)}/{len(results)} passed", "FAILED: " + ", ".join(failed) if failed else "")
sys.exit(1 if failed else 0)
