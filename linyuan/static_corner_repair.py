"""Map rejected window text back to a completely locked source crop.

This only proposes an additional exclusion for one new render. It never drops
an OCR finding or approves media. Camera movement and interview cuts fail closed.
"""
import math


def source_exclusions(tracking, logos, width, height):
    framing = tracking.get('framing', {})
    frames = tracking.get('frames', 0)
    crop = tracking.get('first_crop')
    samples = framing.get('crop_samples') or []
    if (tracking.get('engine') != 'yunet_sface_per_frame_cpu'
            or tracking.get('passed') is not True or tracking.get('mode')
            or frames < 3 or tracking.get('decoded_frames') != frames
            or tracking.get('encoded_frames') != frames
            or framing.get('held_frames') != frames - 1
            or framing.get('pan_frames') != 0 or framing.get('cut_frames') != []
            or framing.get('geometry_reframes') != []
            or not crop or crop != tracking.get('last_crop') or not samples
            or any(s.get('crop') != crop for s in samples)):
        return []
    if len(crop) != 4 or min(width, height) <= 0:
        return []
    x, y, w, h = crop
    if not all(math.isfinite(v) for v in crop) or not (0 <= x < x+w <= width and 0 <= y < y+h <= height):
        return []
    result = []
    for box in logos:
        if len(box) != 4 or not all(math.isfinite(v) for v in box):
            return []
        a, b, c, d = box
        if not (0 <= a < c <= 1 and 0 <= b < d <= 1):
            return []
        # Two source pixels keep resampling from leaving a sliver of text.
        result.append((max(0, (x+a*w-2)/width), max(0, (y+b*h-2)/height),
                       min(1, (x+c*w+2)/width), min(1, (y+d*h+2)/height)))
    return result


def upper_band_edge(frame, *, light=False):
    """Locate a sharp full-width transition below a dark or explicitly requested light top strip."""
    import numpy as np
    h, w = frame.shape[:2]
    if h < 100 or w < 100:
        return None
    roi = frame[:int(.12 * h) + 3].astype('int16')
    jump = (np.max(abs(roi[2:] - roi[:-2]), axis=2) > 44).mean(axis=1)
    possible = np.where(jump > .90)[0]
    if not len(possible):
        return None
    y = int(possible[-1]) + 1
    if not .015 * h <= y <= .12 * h or y < 2:
        return None
    strip = roi[:y-1]
    mask = (strip.min(axis=2) > 180) if light else (strip.max(axis=2) < 70)
    if mask.mean() < .82:
        return None
    return y


def persistent_upper_band(edges, height):
    located = [y for y in edges if y is not None]
    if (len(edges) < 6 or len(located) * 6 < 5 * len(edges)
            or max(located) - min(located) > 2):
        return None
    return (0, 0, 1, (max(located) + 1) / height)


def light_strip_after_logo_failure(paths):
    # Only help reframe an already rejected window. A light wall alone is
    # never grounds to reject an otherwise good shot.
    import cv2
    edges = []
    shape = None
    for path in paths:
        frame = cv2.imread(str(path))
        if frame is None or (shape and frame.shape != shape):
            return None
        shape = frame.shape
        edges.append(upper_band_edge(frame, light=True))
    return persistent_upper_band(edges, shape[0]) if shape else None


def additional_exclusions(tracking, logos, previous, width, height):
    """Allow one extra static retry only for marks newly revealed by recropping."""
    if not previous or not logos:
        return []
    mapped = source_exclusions(tracking, logos, width, height)
    for a,b,c,d in mapped:
        if any(max(a,x) < min(c,u) and max(b,y) < min(d,v) for x,y,u,v in previous):
            return []
    return mapped
