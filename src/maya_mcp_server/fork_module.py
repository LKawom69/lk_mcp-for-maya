"""_mcp_fork - Maya-side helpers for the fork's render and FX tools.

Injected lazily (shared ensure_module_injected helper) on the first call of
a render_*/deadline_*/fx_* tool. Every function returns a JSON-safe dict;
failures are {"error": {"code", "message", "suggestion"?}} and never raise,
so the host can turn them into one clear tool error.

Iron rules shared with the rest of the package:
- prompt=False on every cmds.file call (a modal dialog hangs the channel)
- the live scene is left as it was found: temporary render settings are
  put back and the unsaved-changes flag is restored
- node and attribute names are checked before use; an attribute that a
  Redshift/MASH version does not have is reported as skipped, not guessed
"""

from __future__ import annotations

import glob
import math
import os
import re
from typing import Any

import maya.cmds as cmds


def _err(code: str, message: str, suggestion: str | None = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if suggestion:
        err["suggestion"] = suggestion
    return {"error": err}


def _load_plugin(name: str) -> bool:
    try:
        if not cmds.pluginInfo(name, query=True, loaded=True):
            cmds.loadPlugin(name, quiet=True)
        return bool(cmds.pluginInfo(name, query=True, loaded=True))
    except Exception:
        return False


def _has_attr(node: str, attr: str) -> bool:
    try:
        return bool(cmds.attributeQuery(attr, node=node, exists=True))
    except Exception:
        return False


def _set_plug(plug: str, value: Any) -> None:
    if isinstance(value, str):
        cmds.setAttr(plug, value, type="string")
    elif isinstance(value, (list, tuple)):
        cmds.setAttr(plug, *value)
    else:
        cmds.setAttr(plug, value)


def _get_plug(plug: str) -> Any:
    value = cmds.getAttr(plug)
    # compound attributes come back as [(x, y, z)]
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], tuple):
        return list(value[0])
    return value


def _camera_shape(name: str) -> str | None:
    if not cmds.objExists(name):
        return None
    if cmds.nodeType(name) == "camera":
        return name
    shapes = cmds.listRelatives(name, shapes=True, type="camera", fullPath=True) or []
    return shapes[0] if shapes else None


def _new_nodes(before: set[str], node_type: str) -> list[str]:
    return sorted(set(cmds.ls(type=node_type, long=True) or []) - before)


# ---------------------------------------------------------------------------
# Scene facts (render + Deadline)
# ---------------------------------------------------------------------------


def scene_render_info() -> dict[str, Any]:
    """Facts the host needs to start a local render or a Deadline job."""
    scene = cmds.file(query=True, sceneName=True) or ""
    renderable = [
        cam
        for cam in (cmds.ls(type="camera", long=True) or [])
        if cmds.getAttr(cam + ".renderable")
    ]
    workspace = cmds.workspace(query=True, rootDirectory=True) or ""
    images_rule = cmds.workspace(fileRuleEntry="images") or "images"
    images_dir = images_rule if os.path.isabs(images_rule) else os.path.join(workspace, images_rule)
    return {
        "scene_path": scene,
        "scene_modified": bool(cmds.file(query=True, modified=True)),
        "maya_version": cmds.about(version=True),
        "maya_location": os.environ.get("MAYA_LOCATION", ""),
        "deadline_path": os.environ.get("DEADLINE_PATH", ""),
        "renderer": cmds.getAttr("defaultRenderGlobals.currentRenderer"),
        "project": workspace.replace("\\", "/"),
        "images_dir": images_dir.replace("\\", "/"),
        "renderable_cameras": renderable,
        "start_frame": cmds.getAttr("defaultRenderGlobals.startFrame"),
        "end_frame": cmds.getAttr("defaultRenderGlobals.endFrame"),
        "by_frame": cmds.getAttr("defaultRenderGlobals.byFrameStep"),
        "animation": bool(cmds.getAttr("defaultRenderGlobals.animation")),
        "current_frame": cmds.currentTime(query=True),
        "width": cmds.getAttr("defaultResolution.width"),
        "height": cmds.getAttr("defaultResolution.height"),
    }


def save_scene() -> dict[str, Any]:
    """Save the open scene in place (Deadline needs the file on disk)."""
    scene = cmds.file(query=True, sceneName=True) or ""
    if not scene:
        return _err(
            "scene_unsaved",
            "the scene has never been saved, so there is no file to save to",
            "save it once in Maya under a project path the render workers can reach",
        )
    cmds.file(save=True, force=True, prompt=False)
    return {"saved": scene}


def render_snapshot(
    path: str,
    camera: str | None = None,
    width: int | None = None,
    height: int | None = None,
    start: float | None = None,
    end: float | None = None,
    step: float | None = None,
    image_prefix: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write a copy of the scene with preview render settings applied.

    The settings are applied to the live scene, exported with exportAll,
    and put back in a finally block; the unsaved-changes flag ends where it
    started. Render.exe then renders the copy in its own process, so the
    Maya window stays usable.
    """
    norm = os.path.abspath(os.path.expanduser(path)).replace("\\", "/")
    os.makedirs(os.path.dirname(norm), exist_ok=True)
    was_modified = bool(cmds.file(query=True, modified=True))
    restore: list[tuple[str, Any]] = []
    skipped: list[str] = []

    def apply(plug: str, value: Any) -> None:
        node, _, attr = plug.partition(".")
        if not cmds.objExists(node) or not _has_attr(node, attr.split("[")[0].split(".")[0]):
            skipped.append(plug)
            return
        restore.append((plug, _get_plug(plug)))
        _set_plug(plug, value)

    cam_shape = None
    if camera:
        cam_shape = _camera_shape(camera)
        if cam_shape is None:
            return _err("camera_not_found", f"no camera named {camera!r}")
    try:
        if cam_shape:
            for cam in cmds.ls(type="camera", long=True) or []:
                apply(cam + ".renderable", cam == cam_shape)
        if width:
            apply("defaultResolution.width", int(width))
        if height:
            apply("defaultResolution.height", int(height))
        if width and height:
            apply("defaultResolution.deviceAspectRatio", float(width) / float(height))
        if start is not None:
            apply("defaultRenderGlobals.startFrame", float(start))
            apply("defaultRenderGlobals.endFrame", float(start if end is None else end))
            apply(
                "defaultRenderGlobals.animation",
                (end is not None and float(end) != float(start)),
            )
        if step:
            apply("defaultRenderGlobals.byFrameStep", float(step))
        if image_prefix:
            apply("defaultRenderGlobals.imageFilePrefix", image_prefix)
        for plug, value in (overrides or {}).items():
            apply(plug, value)
        file_type = "mayaAscii" if norm.lower().endswith(".ma") else "mayaBinary"
        cmds.file(
            norm,
            exportAll=True,
            preserveReferences=True,
            type=file_type,
            force=True,
            prompt=False,
        )
    except Exception as exc:
        return _err("snapshot_failed", f"{type(exc).__name__}: {exc}")
    finally:
        for plug, value in reversed(restore):
            try:
                _set_plug(plug, value)
            except Exception:
                skipped.append(plug + " (restore failed)")
        if not was_modified:
            cmds.file(modified=False)
    return {
        "scene_copy": norm,
        "camera": cam_shape,
        "applied": [p for p, _ in restore],
        "skipped": skipped,
        "maya_location": os.environ.get("MAYA_LOCATION", ""),
        "renderer": cmds.getAttr("defaultRenderGlobals.currentRenderer"),
        "project": (cmds.workspace(query=True, rootDirectory=True) or "").replace("\\", "/"),
    }


# ---------------------------------------------------------------------------
# nParticles / nCache
# ---------------------------------------------------------------------------


def nparticle_emitter(
    name: str = "mcp_nParticle",
    emitter_type: str = "omni",
    rate: float = 100.0,
    position: list[float] | None = None,
    surface: str | None = None,
    speed: float = 1.0,
    nucleus: str | None = None,
) -> dict[str, Any]:
    """Create an emitter + nParticle pair on a nucleus solver.

    emitter_type: omni | directional | volume | surface (surface needs a mesh)
    """
    if emitter_type not in ("omni", "directional", "volume", "surface"):
        return _err("invalid_type", "emitter_type must be omni/directional/volume/surface")
    before_nucleus = set(cmds.ls(type="nucleus", long=True) or [])
    if emitter_type == "surface":
        if not surface or not cmds.objExists(surface):
            return _err("surface_not_found", f"surface emitter needs a mesh, got {surface!r}")
        emitter = cmds.emitter(
            surface, type="surface", rate=rate, speed=speed, name=name + "_emitter"
        )
        emitter_node = emitter[-1]
    else:
        p = list(position or [0.0, 0.0, 0.0]) + [0.0, 0.0, 0.0]
        pos = (float(p[0]), float(p[1]), float(p[2]))
        emitter = cmds.emitter(
            position=pos, type=emitter_type, rate=rate, speed=speed, name=name + "_emitter"
        )
        emitter_node = emitter[-1]
    created = cmds.nParticle(name=name)
    particle, shape = created[0], created[1]
    cmds.connectDynamic(particle, emitters=emitter_node)
    solver = cmds.listConnections(shape, type="nucleus") or []
    if nucleus and cmds.objExists(nucleus) and nucleus not in solver:
        import maya.mel as mel

        cmds.select(shape, replace=True)
        mel.eval(f'assignNSolver "{nucleus}"')  # type: ignore[no-untyped-call]
        solver = cmds.listConnections(shape, type="nucleus") or []
    if not solver:
        import maya.mel as mel

        cmds.select(shape, replace=True)
        mel.eval('assignNSolver ""')  # type: ignore[no-untyped-call]
        solver = cmds.listConnections(shape, type="nucleus") or []
    return {
        "particle": particle,
        "shape": shape,
        "emitter": emitter_node,
        "nucleus": solver[0] if solver else None,
        "new_nucleus": _new_nodes(before_nucleus, "nucleus"),
    }


def _ncache_targets(nodes: list[str]) -> list[str] | dict[str, Any]:
    targets: list[str] = []
    for node in nodes:
        if not cmds.objExists(node):
            return _err("node_not_found", f"{node!r} does not exist")
        shapes = (
            [node]
            if cmds.nodeType(node) in ("nParticle", "nCloth", "hairSystem")
            else (cmds.listRelatives(node, shapes=True, fullPath=True) or [])
        )
        shapes = [s for s in shapes if cmds.nodeType(s) in ("nParticle", "nCloth", "hairSystem")]
        if not shapes:
            return _err("not_cacheable", f"{node!r} has no nParticle/nCloth/hairSystem shape")
        targets.extend(shapes)
    return targets


def ncache_create(
    nodes: list[str],
    directory: str | None = None,
    start: float | None = None,
    end: float | None = None,
    one_file: bool = False,
    name: str = "",
    replace: bool = True,
    sample_rate: float = 1.0,
) -> dict[str, Any]:
    """Simulate and write an nCache (mcx) for nParticle/nCloth shapes.

    Runs the doCreateNclothCache v5 procedure, the same one the
    nCache > Create New Cache menu uses. Blocks Maya for the length of
    the simulation; the host gives this call a long timeout.
    """
    targets = _ncache_targets(nodes)
    if isinstance(targets, dict):
        return targets
    import maya.mel as mel

    if start is None:
        start = cmds.playbackOptions(query=True, minTime=True)
    if end is None:
        end = cmds.playbackOptions(query=True, maxTime=True)
    if directory:
        directory = os.path.abspath(os.path.expanduser(directory)).replace("\\", "/")
        os.makedirs(directory, exist_ok=True)
    before = set(cmds.ls(type="cacheFile", long=True) or [])
    selection = cmds.ls(selection=True, long=True) or []
    args = [
        "2",  # time range: start/end below
        str(start),
        str(end),
        "OneFile" if one_file else "OneFilePerFrame",
        "1",  # refresh during caching
        directory or "",
        "0",  # one cache per geometry: off
        name,
        "0",  # use name as prefix: off
        "replace" if replace else "add",
        "1",  # force save
        str(sample_rate),
        "1",  # sample multiplier
        "0",  # inherit modifications
        "1",  # store doubles as floats
        "mcx",
    ]
    try:
        cmds.select(targets, replace=True)
        mel.eval("doCreateNclothCache 5 { " + ", ".join(f'"{a}"' for a in args) + " }")  # type: ignore[no-untyped-call]
    except Exception as exc:
        return _err("ncache_failed", f"{type(exc).__name__}: {exc}")
    finally:
        if selection:
            cmds.select(selection, replace=True)
        else:
            cmds.select(clear=True)
    caches = _new_nodes(before, "cacheFile")
    files = []
    for cache in caches:
        path = cmds.getAttr(cache + ".cachePath") or ""
        base = cmds.getAttr(cache + ".cacheName") or ""
        files.extend(
            sorted(f.replace("\\", "/") for f in glob.glob(os.path.join(path, base + "*")))
        )
    return {
        "targets": targets,
        "cache_nodes": caches,
        "start": start,
        "end": end,
        "file_count": len(files),
        "files_sample": files[:5],
    }


def ncache_list() -> dict[str, Any]:
    out = []
    for cache in cmds.ls(type="cacheFile", long=True) or []:
        out.append(
            {
                "node": cache,
                "path": cmds.getAttr(cache + ".cachePath"),
                "name": cmds.getAttr(cache + ".cacheName"),
                "enabled": bool(cmds.getAttr(cache + ".enable")),
                "start": cmds.getAttr(cache + ".originalStart"),
                "end": cmds.getAttr(cache + ".originalEnd"),
            }
        )
    return {"caches": out}


def ncache_delete(nodes: list[str]) -> dict[str, Any]:
    """Detach nCaches from nParticle/nCloth shapes; files stay on disk."""
    targets = _ncache_targets(nodes)
    if isinstance(targets, dict):
        return targets
    import maya.mel as mel

    before = set(cmds.ls(type="cacheFile", long=True) or [])
    try:
        cmds.select(targets, replace=True)
        mel.eval('deleteCacheFile 2 { "keep", "" }')  # type: ignore[no-untyped-call]
    except Exception as exc:
        return _err("ncache_delete_failed", f"{type(exc).__name__}: {exc}")
    finally:
        cmds.select(clear=True)
    removed = sorted(before - set(cmds.ls(type="cacheFile", long=True) or []))
    return {"targets": targets, "removed_cache_nodes": removed, "files_kept": True}


# ---------------------------------------------------------------------------
# EmberGen / OpenVDB through Redshift volumes
# ---------------------------------------------------------------------------

_FRAME_RE = re.compile(r"^(?P<stem>.*?)(?P<sep>[._-]?)(?P<num>\d+)(?P<ext>\.vdb)$", re.IGNORECASE)

# RedshiftVolume shader grid-name attributes and the EmberGen grid each one
# prefers, in order. Names read from a live Redshift 3.5.14 RedshiftVolume
# (density_name drives scatter + absorption; emission_name the glow).
# Only attributes the installed Redshift has are set.
_CHANNEL_PREFS: dict[str, tuple[str, ...]] = {
    "density_name": ("density", "smoke", "soot"),
    "emission_name": ("flames", "flame", "fire", "temperature", "heat"),
}


def vdb_import(
    path: str,
    name: str = "emberGenVDB",
    sequence: bool = True,
    frame_offset: int = 0,
    create_shader: bool = True,
    velocity_grid: str | None = None,
    velocity_scale: float | None = None,
) -> dict[str, Any]:
    """Bring an OpenVDB file or sequence (e.g. EmberGen export) in as a
    RedshiftVolumeShape, optionally with a RedshiftVolume shader.

    sequence=True: one frame of a numbered sequence is enough; the shape is
    pointed at the frame-numbered file and driven by the scene frame.
    """
    if not _load_plugin("redshift4maya"):
        return _err("redshift_missing", "the redshift4maya plug-in cannot be loaded")
    norm = os.path.abspath(os.path.expanduser(path)).replace("\\", "/")
    if not os.path.isfile(norm):
        return _err("file_not_found", f"{norm} does not exist")
    match = _FRAME_RE.match(os.path.basename(norm))
    frames: list[int] = []
    use_seq = bool(sequence and match)
    if use_seq and match:
        stem, sep, num = match.group("stem"), match.group("sep"), match.group("num")
        pattern = os.path.join(os.path.dirname(norm), f"{stem}{sep}*.vdb")
        for f in glob.glob(pattern):
            m = _FRAME_RE.match(os.path.basename(f))
            if m and m.group("stem") == stem and len(m.group("num")) == len(num):
                frames.append(int(m.group("num")))
        frames.sort()
    shape = cmds.createNode("RedshiftVolumeShape", name=name + "Shape")
    parents = cmds.listRelatives(shape, parent=True) or []
    transform = parents[0] if parents else shape
    transform = str(cmds.rename(transform, name))  # type: ignore[func-returns-value]
    shape = (cmds.listRelatives(transform, shapes=True) or [shape])[0]
    cmds.setAttr(shape + ".fileName", norm, type="string")
    report: dict[str, Any] = {"transform": transform, "shape": shape, "file": norm}
    if use_seq and _has_attr(shape, "useFrameExtension"):
        cmds.setAttr(shape + ".useFrameExtension", True)
        if _has_attr(shape, "frameOffset"):
            cmds.setAttr(shape + ".frameOffset", int(frame_offset))
        if _has_attr(shape, "frameExtension"):
            # drive the frame from scene time like image sequences do
            try:
                cmds.expression(
                    string=f"{shape}.frameExtension = frame;",
                    object=shape,
                    name=name + "_frameExpr",
                )
            except Exception:
                pass
        report["frame_range"] = [frames[0], frames[-1]] if frames else None
        report["frame_count"] = len(frames)
    grids: list[str] = []
    if _has_attr(shape, "gridNames"):
        try:
            raw = cmds.getAttr(shape + ".gridNames") or []
            grids = list(raw) if isinstance(raw, (list, tuple)) else str(raw).split()
        except Exception:
            grids = []
    report["grids"] = grids
    lower = {g.lower(): g for g in grids}
    vel = velocity_grid or lower.get("velocity") or lower.get("vel") or lower.get("v")
    if vel:
        if _has_attr(shape, "velocityGridX"):
            # one vector grid fills all three slots
            for axis in "XYZ":
                cmds.setAttr(f"{shape}.velocityGrid{axis}", vel, type="string")
        report["velocity_grid"] = vel
    if velocity_scale is not None and _has_attr(shape, "velocityScale"):
        cmds.setAttr(shape + ".velocityScale", float(velocity_scale))
    if create_shader:
        shader = cmds.shadingNode("RedshiftVolume", asShader=True, name=name + "_volumeMat")
        sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=name + "_SG")
        out_plug = shader + ".outColor"
        if not _has_attr(shader, "outColor") and _has_attr(shader, "outVolume"):
            out_plug = shader + ".outVolume"
        target = sg + ".volumeShader"
        if not _has_attr(sg, "volumeShader"):
            target = sg + ".surfaceShader"
        cmds.connectAttr(out_plug, target, force=True)
        cmds.sets(transform, edit=True, forceElement=sg)
        set_channels: dict[str, str] = {}
        skipped: list[str] = []
        for attr, prefs in _CHANNEL_PREFS.items():
            if not _has_attr(shader, attr):
                skipped.append(attr)
                continue
            pick = next((lower[p] for p in prefs if p in lower), None)
            if pick:
                cmds.setAttr(f"{shader}.{attr}", pick, type="string")
                set_channels[attr] = pick
        report.update(
            {"shader": shader, "shading_group": sg, "channels": set_channels, "skipped": skipped}
        )
        if not grids:
            report["note"] = (
                "Redshift reported no grid names yet; open the volume in the Attribute "
                "Editor once or set the channels by name (EmberGen: density, temperature, "
                "flames, velocity)"
            )
    return report


# ---------------------------------------------------------------------------
# MASH
# ---------------------------------------------------------------------------

_MASH_NODES = {
    "random": "MASH_Random",
    "signal": "MASH_Signal",
    "offset": "MASH_Offset",
    "transform": "MASH_Transform",
    "color": "MASH_Color",
    "visibility": "MASH_Visibility",
    "time": "MASH_Time",
    "curve": "MASH_Curve",
    "placer": "MASH_Placer",
    "orient": "MASH_Orient",
    "falloff": "MASH_Falloff",
    "replicator": "MASH_Replicator",
    "id": "MASH_ID",
    "spring": "MASH_Spring",
    "dynamics": "MASH_Dynamics",
}

_DISTRIBUTE_TYPES = {
    "linear": 1,
    "radial": 2,
    "spherical": 3,
    "mesh": 4,
    "grid": 6,
    "initial_state": 7,
    "paint": 8,
    "volume": 9,
}


def mash_network(
    geometry: list[str],
    name: str = "MASH_net",
    geometry_type: str = "Instancer",
    count: int = 10,
    distribution: str | None = None,
    distribute_mesh: str | None = None,
    nodes: list[str] | None = None,
) -> dict[str, Any]:
    """Create a MASH network for the given source geometry.

    geometry_type: Instancer (fast, viewport + Redshift instancing) or
    Repro (real mesh output). nodes: extra node keys from _MASH_NODES
    (random, signal, offset, ...), added in order.
    """
    if not _load_plugin("MASH"):
        return _err("mash_missing", "the MASH plug-in cannot be loaded")
    missing = [g for g in geometry if not cmds.objExists(g)]
    if missing or not geometry:
        return _err("geometry_not_found", f"missing source geometry: {missing or geometry}")
    if geometry_type not in ("Instancer", "Repro"):
        return _err("invalid_geometry_type", "geometry_type must be Instancer or Repro")
    unknown = [n for n in (nodes or []) if n not in _MASH_NODES]
    if unknown:
        return _err(
            "unknown_mash_node", f"unknown node keys {unknown}", f"use {sorted(_MASH_NODES)}"
        )
    import MASH.api as mapi  # type: ignore[import-not-found]

    selection = cmds.ls(selection=True, long=True) or []
    try:
        cmds.select(geometry, replace=True)
        network = mapi.Network()
        network.createNetwork(name=name, geometry=geometry_type)
    finally:
        if selection:
            cmds.select(selection, replace=True)
        else:
            cmds.select(clear=True)
    distribute = network.distribute
    waiter = network.waiter
    applied: dict[str, Any] = {}
    if _has_attr(distribute, "pointCount"):
        cmds.setAttr(distribute + ".pointCount", int(count))
        applied["pointCount"] = int(count)
    if distribution:
        if distribution not in _DISTRIBUTE_TYPES:
            return _err("invalid_distribution", f"use one of {sorted(_DISTRIBUTE_TYPES)}")
        cmds.setAttr(distribute + ".arrangement", _DISTRIBUTE_TYPES[distribution])
        applied["arrangement"] = distribution
        if distribution == "grid" and _has_attr(distribute, "gridx"):
            # Grid ignores pointCount: lay `count` out as a flat square.
            side = max(1, int(math.ceil(math.sqrt(max(count, 1)))))
            cmds.setAttr(distribute + ".gridx", side)
            cmds.setAttr(distribute + ".gridy", 1)
            cmds.setAttr(distribute + ".gridz", side)
            applied["grid"] = [side, 1, side]
        if distribution == "mesh" and distribute_mesh:
            mesh_shapes = cmds.listRelatives(distribute_mesh, shapes=True, fullPath=True) or [
                distribute_mesh
            ]
            cmds.connectAttr(
                mesh_shapes[0] + ".worldMesh[0]", distribute + ".inputMesh", force=True
            )
            applied["inputMesh"] = mesh_shapes[0]
    added = []
    for key in nodes or []:
        node = network.addNode(_MASH_NODES[key])
        added.append(getattr(node, "name", str(node)))
    return {
        "network": name,
        "waiter": waiter,
        "distribute": distribute,
        "instancer": getattr(network, "instancer", None),
        "geometry_type": geometry_type,
        "added_nodes": added,
        "applied": applied,
    }


# ---------------------------------------------------------------------------
# Alembic import
# ---------------------------------------------------------------------------


def alembic_import(
    path: str,
    mode: str = "import",
    parent: str | None = None,
    connect: str | None = None,
    fit_time_range: bool = False,
    set_to_start_frame: bool = False,
    filter_objects: str | None = None,
    group: str | None = None,
) -> dict[str, Any]:
    """Import (or merge onto existing nodes with connect=) an Alembic file.

    mode: import (add to scene) | replace (replace the scene) - "open" is
    left out on purpose, it would drop the scene without asking.
    """
    if mode not in ("import", "replace"):
        return _err("invalid_mode", "mode must be import or replace")
    if not _load_plugin("AbcImport"):
        return _err("abc_missing", "the AbcImport plug-in cannot be loaded")
    norm = os.path.abspath(os.path.expanduser(path)).replace("\\", "/")
    if not os.path.isfile(norm):
        return _err("file_not_found", f"{norm} does not exist")
    if parent and not cmds.objExists(parent):
        return _err("parent_not_found", f"{parent!r} does not exist")
    before = set(cmds.ls(assemblies=True, long=True) or [])
    before_abc = set(cmds.ls(type="AlembicNode", long=True) or [])
    kwargs: dict[str, Any] = {"mode": mode}
    if parent:
        kwargs["reparent"] = parent
    if connect:
        kwargs["connect"] = connect
    if fit_time_range:
        kwargs["fitTimeRange"] = True
    if set_to_start_frame:
        kwargs["setToStartFrame"] = True
    if filter_objects:
        kwargs["filterObjects"] = filter_objects
    try:
        getattr(cmds, "AbcImport")(norm, **kwargs)
    except Exception as exc:
        return _err("abc_import_failed", f"{type(exc).__name__}: {exc}")
    new_roots = sorted(set(cmds.ls(assemblies=True, long=True) or []) - before)
    if group and new_roots:
        grp = cmds.group(new_roots, name=group)
        new_roots = [grp]
    abc_nodes = sorted(set(cmds.ls(type="AlembicNode", long=True) or []) - before_abc)
    info: dict[str, Any] = {"file": norm, "new_roots": new_roots, "alembic_nodes": abc_nodes}
    if abc_nodes:
        node = abc_nodes[0]
        try:
            info["start"] = round(float(cmds.getAttr(node + ".startFrame")), 3)
            info["end"] = round(float(cmds.getAttr(node + ".endFrame")), 3)
        except Exception:
            pass
    return info
