"""Repair a small video region using its boundary and nearby frames."""
from collections import deque
from fractions import Fraction

import av
import cv2
import numpy as np


class VideoPipe:
    """Expose a subprocess pipe as a nonseekable input to PyAV on Windows."""
    def __init__(self, stream):
        self.read = stream.read


def region(rect, size):
    x, y, width, height = rect
    frame_width, frame_height = size
    if min(width, height) < 3 or not (
        0 <= x < x + width <= frame_width and
        0 <= y < y + height <= frame_height
    ):
        raise ValueError("Draw a tight box around the watermark inside the video.")
    if width > frame_width // 2 or height > frame_height // 2:
        raise ValueError("Select a smaller area so there is enough clean background to use.")
    margin = max(16, min(48, max(width, height) // 2))
    left, top = max(0, x - margin), max(0, y - margin)
    right = min(frame_width, x + width + margin)
    bottom = min(frame_height, y + height + margin)
    return left, top, right - left, bottom - top


class PatchRepair:
    def __init__(self, rect, area):
        x, y, width, height = rect
        ax, ay, aw, ah = area
        x, y = x - ax, y - ay
        self.grid_x, self.grid_y = np.meshgrid(
            np.arange(aw, dtype=np.float32), np.arange(ah, dtype=np.float32)
        )
        dx = np.maximum(np.maximum(x - self.grid_x, self.grid_x - (x + width - 1)), 0)
        dy = np.maximum(np.maximum(y - self.grid_y, self.grid_y - (y + height - 1)), 0)
        distance = np.hypot(dx, dy)
        self.hole = distance == 0
        feather = max(3, min(10, round(min(width, height) * 0.12)))
        weight = np.clip(1 - distance / feather, 0, 1)
        self.alpha = np.round(255 * weight * weight * (3 - 2 * weight)).astype(np.uint8)
        self.opaque = self.alpha > 0
        self.donor = (distance > 2).astype(np.float32)
        self.ring = (distance > feather) & (distance <= feather + 8)
        l, t = max(0, x - feather - 2), max(0, y - feather - 2)
        r, b = min(aw - 1, x + width + feather + 1), min(ah - 1, y + height + feather + 1)
        self.bounds = l, t, r, b
        self.touches_edge = x == 0 or y == 0 or x + width == aw or y + height == ah
        self.uv_x = np.linspace(0, 1, r - l + 1, dtype=np.float32)[None, :, None]
        self.uv_y = np.linspace(0, 1, b - t + 1, dtype=np.float32)[:, None, None]
        # Fit a broad light/color gradient only if clean pixels agree with it.
        self.samples = (distance > feather) & (distance <= feather + 5)
        self.samples[1::2] = False
        self.samples[:, 1::2] = False
        sx = self.grid_x / max(1, aw - 1) * 2 - 1
        sy = self.grid_y / max(1, ah - 1) * 2 - 1
        self.basis = np.stack((np.ones_like(sx), sx, sy, sx*sy, sx*sx, sy*sy), axis=-1)
        self.sample_basis = self.basis[self.samples]
        self.fit = (np.linalg.pinv(self.sample_basis)
                    if np.count_nonzero(self.samples) >= 48 else None)
        self.history = deque(maxlen=2)
        self.previous_result = None

    def smooth_fill(self, pixels):
        if self.fit is None or self.touches_edge:
            return None
        samples = pixels[self.samples]
        coefficients = self.fit @ samples
        errors = np.abs(self.sample_basis @ coefficients - samples)
        if np.percentile(errors, 90) > 3.5 or np.max(errors) > 14:
            return None
        return np.rint(np.clip(self.basis @ coefficients, 0, 255)).astype(np.uint8)

    def spatial_fill(self, rgb):
        if self.touches_edge:
            return cv2.inpaint(rgb, self.hole.astype(np.uint8), 5, cv2.INPAINT_NS)
        l, t, r, b = self.bounds
        clean = cv2.GaussianBlur(rgb.astype(np.float32), (5, 5), 0)
        pixels = clean[t:b+1, l:r+1]
        # Smooth the four sample lines so one bright speck cannot light up the patch.
        top = cv2.blur(pixels[:1], (5, 1))
        bottom = cv2.blur(pixels[-1:], (5, 1))
        left = cv2.blur(pixels[:, :1], (1, 5))
        right = cv2.blur(pixels[:, -1:], (1, 5))
        x, y = self.uv_x, self.uv_y
        vertical = (1-y)*top + y*bottom
        horizontal = (1-x)*left + x*right
        corner = (1-y)*((1-x)*top[:, :1] + x*top[:, -1:]) + y*((1-x)*bottom[:, :1] + x*bottom[:, -1:])
        filled = rgb.copy()
        filled[t:b+1, l:r+1] = np.rint(np.clip(vertical + horizontal - corner, 0, 255)).astype(np.uint8)
        return filled

    def apply(self, rgb):
        spatial = self.spatial_fill(rgb)
        smooth = self.smooth_fill(rgb)
        if smooth is not None:
            spatial = cv2.addWeighted(spatial, 0.75, smooth, 0.25, 0)
        track = rgb.copy()
        track[self.hole] = spatial[self.hole]
        gray = np.ascontiguousarray(track[:, :, 0])
        result = spatial.astype(np.float32)
        if self.ring.any() and self.history:
            self.add_motion_details(result, rgb, gray)
            previous, _ = self.history[-1]
            delta = rgb[self.ring].astype(np.float32) - previous[self.ring].astype(np.float32)
            shift = np.median(delta, axis=0)
            variation = np.percentile(np.abs(delta - shift), 90)
            if self.previous_result is not None and variation < 3 and np.max(np.abs(shift)) < 20:
                # Keep gradual illumination changes while damping small repair-only fluctuations.
                previous_adjusted = self.previous_result + shift
                weight = 0.5 * (1 - variation / 3)
                result[self.opaque] = (1 - weight) * result[self.opaque] + weight * previous_adjusted[self.opaque]
        self.previous_result = result.copy()
        self.history.append((rgb, gray))
        colors = np.clip(result + 0.5, 0, 255).astype(np.uint8)
        colors[~self.opaque] = 0
        return np.dstack((colors, self.alpha))

    def add_motion_details(self, result, rgb, gray):
        for previous, prev_gray in reversed(self.history):
            # On cuts or abrupt lighting changes, use only the current frame.
            if np.mean(np.abs(gray.astype(np.float32) - prev_gray)[self.ring]) > 30:
                break
            flow = cv2.calcOpticalFlowFarneback(gray, prev_gray, None, 0.5, 3, 17, 3, 5, 1.2, 0)
            # Interpolate the estimated motion inside the covered area from its
            # surroundings, where the actual background is visible.
            mask = self.hole.astype(np.uint8)
            for channel in range(2):
                flow[:, :, channel] = cv2.inpaint(flow[:, :, channel], mask, 4, cv2.INPAINT_NS)
            mx, my = self.grid_x + flow[:, :, 0], self.grid_y + flow[:, :, 1]
            observed = cv2.remap(self.donor, mx, my, cv2.INTER_LINEAR)
            warped = cv2.remap(previous, mx, my, cv2.INTER_LINEAR).astype(np.float32)
            clean = self.ring & (observed > 0.99)
            if np.count_nonzero(clean) < 24:
                continue
            residual = rgb[clean].astype(np.float32) - warped[clean]
            shift = np.median(residual, axis=0)
            error = np.mean(np.abs(residual - shift))
            if error >= 10 or np.max(np.abs(shift)) >= 24:
                continue
            weight = np.clip(cv2.GaussianBlur((observed > 0.99).astype(np.float32), (5, 5), 0), 0, 1)
            weight *= (observed > 0.99) * self.opaque * (0.8 * (1 - error/10))
            result += weight[:, :, None] * (warped + shift - result)


def frame_pixels(frame):
    return np.stack([np.frombuffer(p, np.uint8).reshape(frame.height, p.line_size)[:, :frame.width]
                     for p in frame.planes], axis=2)


class SparkleProfile:
    """Estimate the opacity of a fixed white sparkle on a smooth background."""
    def __init__(self, opacity, support, geometry):
        self.support = support
        self.geometry = geometry
        # Chroma has lower spatial resolution in most source videos.
        chroma = cv2.GaussianBlur(opacity, (5, 5), 1)
        self.opacity = np.stack((opacity, chroma, chroma), axis=2)
        self.white = np.array([235, 128, 128], np.float32)

    def apply(self, pixels):
        restored = (pixels - self.white * self.opacity) / (1 - self.opacity)
        # Video compression can leave a fine outline after reversing the blend.
        # On flat backgrounds use the clean surround to suppress that outline.
        # Keep local edges when the recovered image disagrees with the fit.
        smooth = self.geometry.smooth_fill(pixels)
        if smooth is not None:
            difference = np.max(np.abs(restored - smooth), axis=2)
            agreement = np.clip((20 - cv2.GaussianBlur(difference, (7, 7), 0)) / 12, 0, 1)
            restored += (smooth - restored) * agreement[:, :, None]
        output = np.zeros((*pixels.shape[:2], 4), np.uint8)
        output[self.support, :3] = np.clip(np.rint(restored[self.support]), 0, 255)
        output[self.support, 3] = 255
        return output


def sparkle_candidate(pixels, geometry):
    background = geometry.smooth_fill(pixels)
    if background is None:
        return None
    background = background.astype(np.float32)
    direction = np.array([235, 128, 128], np.float32) - background
    strength = np.sum(direction * direction, axis=2)
    if np.median(strength[geometry.hole]) < 45**2:
        return None
    opacity = np.sum((pixels - background) * direction, axis=2) / np.maximum(strength, 1)
    binary = (geometry.hole & (opacity > 0.12)).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(binary)
    if len(stats) < 2:
        return None
    label = 1 + np.argmax(stats[1:, -1])
    x, y, w, h, count = stats[label]
    if min(w, h) < 8 or not 0.78 < w/h < 1.28 or not 0.22 < count/(w*h) < 0.52:
        return None
    shape = (labels[y:y+h, x:x+w] == label)
    # Four pointed tips, narrow diagonals, and a wide center distinguish the
    # sparkle from bright scene objects. Keep the tested fallback for other marks.
    rows = shape.mean(axis=1)
    cols = shape.mean(axis=0)
    for widths in (rows, cols):
        n = len(widths)
        if widths[n//2] < .68 or max(widths[n//6], widths[-1-n//6]) > .44:
            return None
    interior = cv2.erode((labels == label).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    if not interior.any():
        return None
    level = np.median(opacity[interior])
    if not .15 < level < .62 or np.percentile(abs(opacity[interior]-level), 90) > .065:
        return None
    residual = pixels - (background + direction * opacity[:, :, None])
    if np.percentile(abs(residual[interior]), 90) > 7:
        return None
    support = cv2.dilate((labels == label).astype(np.uint8), np.ones((7, 7), np.uint8)).astype(bool)
    return np.where(support, np.clip(opacity, 0, level + .025), 0)


def learn_sparkle(stream, rect, area, cancelled):
    if area[2] * area[3] > 512**2:
        return None
    geometry = PatchRepair(rect, area)
    candidates = []
    with av.open(VideoPipe(stream), format="nut") as source:
        for frame in source.decode(video=0):
            if cancelled.is_set():
                return None
            candidate = sparkle_candidate(frame_pixels(frame), geometry)
            if candidate is not None and len(candidates) < 7:
                candidates.append(candidate)
    if len(candidates) < 3:
        return None
    opacity = np.median(np.stack(candidates), axis=0)
    mask = opacity > .12
    if not mask.any() or any(np.count_nonzero(mask ^ (c > .12)) > .15 * mask.sum()
                             for c in candidates):
        return None
    plateau = np.median(opacity[cv2.erode(mask.astype(np.uint8), np.ones((3,3), np.uint8)) > 0])
    if not np.isfinite(plateau):
        return None
    # Uniform interior and a measured anti-aliased edge keep background detail
    # from the calibration frames out of the restored video.
    opacity = np.where(opacity >= .87 * plateau, plateau, opacity)
    opacity = np.where(opacity < .012, 0, opacity).astype(np.float32)
    support = cv2.dilate((opacity > 0).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    return SparkleProfile(opacity, support, geometry)


def write_patch(stream, target, rect, area, cancelled, progress, profile=None):
    """Encode the repaired patch with the decoder's original timestamps."""
    cv2.setNumThreads(1)
    with av.open(VideoPipe(stream), format="nut") as source, av.open(str(target), "w", format="nut") as out:
        video = source.streams.video[0]
        patch = out.add_stream("ffv1", rate=video.average_rate or Fraction(30))
        patch.width, patch.height = area[2:]
        patch.pix_fmt = "yuva444p"
        patch.time_base = patch.codec_context.time_base = video.time_base
        patch.codec_context.thread_count = 1
        repair = profile if profile is not None else PatchRepair(rect, area)
        next_update = 0
        count = 0
        for frame in source.decode(video):
            if cancelled.is_set():
                return
            pixels = repair.apply(frame_pixels(frame))
            repaired = av.VideoFrame(frame.width, frame.height, "yuva444p")
            for index, plane in enumerate(repaired.planes):
                rows = np.zeros((frame.height, plane.line_size), dtype=np.uint8)
                rows[:, :frame.width] = pixels[:, :, index]
                plane.update(rows)
            repaired.pts, repaired.time_base = frame.pts, frame.time_base
            repaired.duration = frame.duration
            count += 1
            seconds = float(frame.pts * frame.time_base)
            if seconds >= next_update:
                progress(seconds)
                next_update = seconds + 0.5
            for packet in patch.encode(repaired):
                out.mux(packet)
        if not count:
            raise ValueError("No frames at this time. Try an earlier preview time.")
        for packet in patch.encode():
            out.mux(packet)


def patch_start(path):
    with av.open(str(path)) as patch:
        return (patch.start_time or 0) / av.time_base
