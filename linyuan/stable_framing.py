"""Suppress detector jitter without inventing source camera movement."""
import math

VERSION = 2026101401


class StableFraming:
    """Lock shot scale, hold small motion, rate-limit only necessary pans.

    Camera cuts come from source pixels, never a fluctuating face box. Floating
    point pan positions avoid the old two-pixel rounding feedback loop.
    """
    def __init__(self, fps, output_size=(632, 470), *, keep_face=False):
        self.keep_face = keep_face
        self.fps = fps
        self.output_size = output_size
        self.previous_image = None
        self.box = None
        self.pending_cut = False
        self.cut_frames = []
        self.geometry_reframes = []
        self.pan_frames = 0
        self.held_frames = 0
        self.max_pan_output_px = 0.
        self.samples = []
        self.constraint_held_frames = 0

    def observe(self, frame, n):
        import cv2
        import numpy as np
        small = cv2.resize(frame, (64, 36)).astype(np.float32)
        if self.previous_image is not None:
            difference = np.abs(small - self.previous_image).mean(axis=2)
            # Broad image changes distinguish a cut from a mouth or head moving.
            cut = float(difference.mean()) > 24 and float((difference > 22).mean()) > .55
            if cut:
                self.pending_cut = True
                self.cut_frames.append(n)
        self.previous_image = small

    def update(self, proposed, face, width, height, n, exclusions=()):
        output_width, output_height = self.output_size
        reset = self.box is None or self.pending_cut
        if reset:
            self.box = tuple(map(float, proposed))
            self.pending_cut = False
        else:
            x, y, w, h = self.box
            fx, fy, fw, fh = map(float, face[:4])
            # The aesthetic pan zone can fight the mandatory face margins and
            # a measured source overlay, moving down then projecting back up
            # on every frame. In a constrained shot hold a genuinely safe
            # window; head motion is not a request to move the entire picture.
            if exclusions:
                from live_tracking import avoid_overlays
                pixel_box = tuple(round(v) for v in self.box)
                if avoid_overlays(pixel_box, face, width, height, exclusions) == pixel_box:
                    self.held_frames += 1
                    self.constraint_held_frames += 1
                    if n % max(1, round(self.fps)) == 0:
                        self.samples.append(dict(frame=n, crop=list(pixel_box), reset=False))
                    return pixel_box
            # Only follow a face approaching the reserved head/side margins.
            # Do not continuously chase its centre or change the zoom factor.
            dx = min(0., fx - (x + .12*w)) + max(0., fx+fw - (x + .88*w))
            dy = min(0., fy-.18*fh - (y + .04*h)) + max(0., fy+fh - (y + .91*h))
            limit = w * .12 / self.fps
            dx = max(-limit, min(limit, dx))
            dy = max(-limit, min(limit, dy))
            nx, ny = max(0., min(width-w, x+dx)), max(0., min(height-h, y+dy))
            movement = math.hypot((nx-x)*output_width/w, (ny-y)*output_height/h)
            self.max_pan_output_px = max(self.max_pan_output_px, movement)
            self.pan_frames += int(movement > .001)
            self.held_frames += int(movement <= .001)
            self.box = (nx, ny, w, h)
        # The final person check examines the rounded box, even when the
        # source has no logos. Project it back inside the same face margins.
        if exclusions or self.keep_face:
            from live_tracking import avoid_overlays
            self.box=avoid_overlays(self.box,face,width,height,exclusions)
            if self.keep_face:
                # Keep fractional pan state until rounding would actually
                # violate a margin. Validate the exact pixels to be encoded.
                pixels=tuple(round(v) for v in self.box)
                safe=avoid_overlays(pixels,face,width,height,exclusions)
                if safe!=pixels:self.box=safe
            # Include the actual constraint correction, not just the proposed
            # aesthetic pan, in the evidence seen by the quality gate.
            if not reset:
                self.max_pan_output_px = max(self.max_pan_output_px,
                    math.hypot((self.box[0]-x)*output_width/w, (self.box[1]-y)*output_height/h))
        box = tuple(round(v) for v in self.box)
        if reset or n % max(1, round(self.fps)) == 0:
            self.samples.append(dict(frame=n, crop=list(box), reset=reset))
        return box

    def proof(self):
        return dict(version=VERSION, policy='shot_scale_lock_deadzone_pan',
                    cut_frames=self.cut_frames, pan_frames=self.pan_frames,
                    geometry_reframes=self.geometry_reframes,
                    constraint_held_frames=self.constraint_held_frames,
                    held_frames=self.held_frames, max_pan_output_px=self.max_pan_output_px,
                    crop_samples=self.samples)
