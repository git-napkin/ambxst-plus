"""Map screenshot-preview pixels onto compositor logical coordinates."""

from __future__ import annotations

import math


def _axis_scale(meta, axis):
    explicit = meta.get("scale_" + axis)
    if explicit is not None:
        scale = float(explicit)
    else:
        payload_dimension = meta.get("width" if axis == "x" else "height")
        coordinate_dimension = meta.get("coordinate_width" if axis == "x" else "coordinate_height")
        shared = meta.get("scale")
        if payload_dimension is not None and coordinate_dimension is not None:
            payload_dimension = float(payload_dimension)
            coordinate_dimension = float(coordinate_dimension)
            if payload_dimension <= 0 or coordinate_dimension <= 0:
                raise ValueError("screenshot dimensions must be positive")
            scale = payload_dimension / coordinate_dimension
        else:
            scale = float(shared or 1)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("screenshot scale must be finite and positive")
    return scale


def preview_to_logical(x, y, meta):
    """Convert a click in the image the model saw into compositor logical pixels.

    ``meta`` comes from a silent grim capture:
    - ``scale``: payload_width / coordinate_width (downscale factor)
    - ``origin_x`` / ``origin_y``: monitor logical origin
    - ``monitor_scale``: that output's scale (not max-across-monitors)
    - ``crop_x`` / ``crop_y``: physical crop origin inside the monitor PNG
    """
    meta = meta or {}
    scale_x = _axis_scale(meta, "x")
    scale_y = _axis_scale(meta, "y")
    monitor_value = meta.get("monitor_scale")
    monitor_scale = 1.0 if monitor_value is None else float(monitor_value)
    if not math.isfinite(monitor_scale) or monitor_scale <= 0:
        raise ValueError("monitor scale must be finite and positive")
    origin_x = float(meta.get("origin_x") or 0)
    origin_y = float(meta.get("origin_y") or 0)
    crop_x = float(meta.get("crop_x") or 0)
    crop_y = float(meta.get("crop_y") or 0)
    cap_x = (float(x) / scale_x) + crop_x
    cap_y = (float(y) / scale_y) + crop_y
    logical_x = origin_x + cap_x / monitor_scale
    logical_y = origin_y + cap_y / monitor_scale
    return int(round(logical_x)), int(round(logical_y))


def relative_preview_to_logical(x, y, meta):
    """``relative: true`` coords are from the cropped window origin in preview space."""
    return preview_to_logical(x, y, meta)


def clamp_note(requested, emitted):
    if requested == emitted:
        return ""
    return "Requested coordinate %s was clamped to %s" % (requested, emitted)
