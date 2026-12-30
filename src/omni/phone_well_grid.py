"""只核对已授权画面中的单个圆槽阵列。像素层没有问句、目标数、模型答案或代办入口。"""
from dataclasses import dataclass
from itertools import combinations

import cv2 as cv
import numpy as np


@dataclass
class _Oval:
    """多层亮度等值线中稳定的暗色椭圆，附以直径为单位的局部变换。"""

    xy: np.ndarray
    norm: np.ndarray
    level: float
    quality: float
    axes: tuple


@dataclass
class _Lattice:
    """矩形内的槽位坐标、到图像的透视变换和每个槽口的估计半径。"""

    shape: tuple
    sites: np.ndarray
    matrix: np.ndarray
    radii: np.ndarray


def _project(matrix, points):
    """执行平面投影，拒绝穿过投影奇点的矩阵。"""
    den = np.einsum("...i,i->...", points, matrix[2, :2]) + matrix[2, 2]
    if not np.isfinite(den).all() or np.any(np.abs(den) < 1e-6) or np.min(den) < 0 < np.max(den):
        raise ValueError("invalid projection")
    num = np.einsum("...i,ji->...j", points, matrix[:2, :2]) + matrix[:2, 2]
    result = num / den[..., None]
    if not np.isfinite(result).all() or np.max(np.abs(result)) >= 1e6:
        raise ValueError("unbounded coordinates")
    return result


def _level_sets(gray):
    """按多个亮度层提取完整椭圆轮廓，不推测不可见的槽口。"""
    h, w = gray.shape
    limit = min(h, w)
    smooth = cv.GaussianBlur(gray, (3, 3), 0.72)
    lower, upper = np.percentile(smooth[::3, ::3], [0.5, 97])
    if upper - lower < 36:
        return []
    candidates = []
    for level in np.linspace(lower + 6, upper - 10, 29):
        dark = cv.threshold(smooth, float(level), 255, cv.THRESH_BINARY_INV)[1]
        contours = cv.findContours(dark, cv.RETR_LIST, cv.CHAIN_APPROX_NONE)[0]
        if len(contours) > 3000:
            return []
        for contour in contours:
            if len(contour) < 32 or len(contour) > 4 * limit:
                continue
            area = -cv.contourArea(contour, oriented=True)
            if not 130 < area < h * w * 0.12:
                continue
            x, y, a, b = cv.boundingRect(contour)
            if x <= 2 or y <= 2 or x + a >= w - 2 or y + b >= h - 2:
                continue
            center, axes, angle = cv.fitEllipse(contour)
            short, long = axes
            if short < 11 or short < 0.19 * long or long > limit * .65:
                continue
            fill = 4 * area / (np.pi * short * long)
            if not .80 < fill < 1.07:
                continue
            theta = np.radians(angle)
            v, s = np.cos(theta), np.sin(theta)
            transform = np.array([[v, s], [-s, v]]) / np.array(axes)[:, None]
            xy = np.asarray(center)
            radial = np.linalg.norm(np.einsum("ni,ji->nj", contour[:, 0, :] - xy, transform), axis=1)
            err = np.mean(np.minimum(.2, abs(radial - .5)))
            if err > .056:
                continue
            q = abs(1 - fill) + 3 * err
            candidates.append(_Oval(xy, transform, level, q, axes))
            if len(candidates) > 1800:
                return []
    return candidates


def _stable(gray):
    """合并同一槽口的嵌套轮廓，每个必须在两个以上亮度层出现。"""
    levels = _level_sets(gray)
    if not levels:
        return []
    xy = np.array([o.xy for o in levels])
    axes = np.array([o.axes for o in levels])
    used = np.zeros(len(levels), bool)
    out = []
    for i in np.argsort([o.quality for o in levels]):
        if used[i]:
            continue
        o = levels[i]
        ratio = axes / axes[i]
        aligned = np.linalg.norm(np.einsum("ni,ji->nj", xy - o.xy, o.norm), axis=1) < .12
        matches = np.flatnonzero(aligned & np.all((ratio > .70) & (ratio < 1.4), axis=1) & ~used)
        if len(matches) < 2:
            continue
        used[matches] = True
        subset = [levels[j] for j in matches]
        if len({x.level for x in subset}) < 2:
            continue
        # 取稳定区域的中间亮度层，避免把内壁高光或阴影当作完整边缘。
        good = [p for p in subset if p.quality <= o.quality + .12]
        pick = sorted(good, key=lambda p: p.level)[len(good) // 2]
        if pick.quality < .19:
            out.append(pick)
    if len(out) > 220:
        return []
    # 抑制同一槽口内的多层阴影，保留不同槽位的外轮廓。
    clean = []
    for p in sorted(out, key=lambda q: -np.prod(q.axes)):
        if all(np.linalg.norm(np.einsum("ij,j->i", q.norm, p.xy - q.xy)) >= .36 for q in clean):
            clean.append(p)
    return clean if len(clean) <= 120 else []


def _fit(sites, xy):
    """用全部点拟合透视矩阵，拒绝退化解。"""
    if len(sites) < 5:
        raise ValueError("too few observations")
    h = cv.findHomography(np.float64(sites), np.float64(xy), 0)[0]
    if h is None or not np.isfinite(h).all() or abs(np.linalg.det(h)) < 1e-7:
        raise ValueError("degenerate map")
    return h


def _lattice(inds, sites, xy, norms):
    """核对全部格点，再仅用四角预测其余中心，拒绝有空洞或重复的阵列。"""
    pts = xy[inds]
    sites = sites - sites.min(axis=0)
    w, h = sites.max(axis=0) + 1
    if w * h != len(sites) or min(w, h) < 2:
        return None
    corners = ((sites[:, 0] == 0) | (sites[:, 0] == w - 1)) & ((sites[:, 1] == 0) | (sites[:, 1] == h - 1))
    if np.sum(corners) != 4 or len(set(map(tuple, sites))) != len(sites):
        return None
    corner_map = cv.getPerspectiveTransform(sites[corners].astype(np.float32), pts[corners].astype(np.float32))
    diff = _project(np.linalg.inv(corner_map), pts) - sites
    if np.max(np.linalg.norm(diff[~corners], axis=1)) > .125:
        return None
    delta = _project(corner_map, np.eye(2)) - _project(corner_map, np.zeros((1, 2)))
    if abs(delta[1, 0]) / np.linalg.norm(delta[1]) > abs(delta[0, 0]) / np.linalg.norm(delta[0]):
        sites = sites[:, ::-1].copy()
        delta = delta[::-1]
        w, h = h, w
    if delta[0, 0] < 0:
        sites[:, 0] = w - 1 - sites[:, 0]
    if delta[1, 1] < 0:
        sites[:, 1] = h - 1 - sites[:, 1]
    order = np.lexsort((sites[:, 0], sites[:, 1]))
    sites, pts, inds = sites[order], pts[order], inds[order]
    mat = _fit(sites, pts)
    pred = _project(np.linalg.inv(mat), pts)
    err = np.max(np.linalg.norm(pred - sites, axis=1))
    if err > .071:
        return None
    # 投影复原后每个椭圆都应接近圆形，且相对槽距的半径大致相等。
    d = sites[:, None, :] + .01 * np.eye(2)
    jac = (_project(mat, d) - _project(mat, sites)[:, None, :]).transpose(0, 2, 1) / .01
    singular = np.linalg.svd(np.einsum("nij,njk->nik", norms[inds], jac), compute_uv=False)
    if not np.isfinite(singular).all() or np.min(singular) < 1e-6:
        return None
    radii = .5 / singular
    radii_mean = radii.mean(axis=1)
    if np.min(radii) < .225 or np.max(radii) > .535:
        return None
    if np.max(radii[:, 1] / radii[:, 0]) > 1.32 or np.ptp(radii_mean) > .104:
        return None
    return _Lattice((int(h), int(w)), sites, mat, radii_mean)


def _propose(ovals):
    """在槽口局部坐标中找近似正交且等距的两轴，逐步恢复透视网格。"""
    if len(ovals) < 6:
        return
    xy = np.array([o.xy for o in ovals])
    norm = np.array([o.norm for o in ovals])
    undo = np.linalg.inv(norm)
    tried = set()
    attempts = 0
    handled = set()
    for i, o in enumerate(ovals):
        if i in handled:
            continue
        similarity = np.linalg.svd(np.einsum("ij,njk->nik", o.norm, undo), compute_uv=False)
        similar = np.all((similarity > .61) & (similarity < 1.65), axis=1)
        if np.sum(similar) < 6:
            continue
        diff = xy - o.xy
        white = np.einsum("ni,ji->nj", diff, o.norm)
        dist = np.linalg.norm(white, axis=1)
        neighbors = np.flatnonzero(similar & (dist > .905) & (dist < 1.9))
        for a, b in combinations(neighbors, 2):
            if i in handled:
                break
            if max(dist[a], dist[b]) > 1.27 * min(dist[a], dist[b]):
                continue
            if abs(np.sum(white[a] * white[b])) > .29 * dist[a] * dist[b]:
                continue
            attempts += 1
            if attempts > 320:
                raise ValueError("ambiguous components")
            try:
                uv = np.einsum("ni,ij->nj", diff, np.linalg.inv(diff[[a, b]]))
                if not np.isfinite(uv).all() or np.max(abs(uv)) >= 1e6:
                    continue
                for step in range(4):
                    grid = np.rint(uv).astype(np.int32)
                    off = np.linalg.norm(uv - grid, axis=1)
                    inds = np.flatnonzero(similar & (off < (.31 if step == 0 else .16)))
                    if len(inds) < 6 or max(np.ptp(grid[inds], axis=0)) > 40:
                        break
                    if min(np.ptp(grid[inds], axis=0)) < 1:
                        break
                    if step == 3:
                        key = tuple(inds)
                        if key not in tried:
                            result = _lattice(inds, grid[inds], xy, norm)
                            if result is not None:
                                tried.add(key)
                                handled.update(key)
                                yield result
                        break
                    h = _fit(grid[inds], xy[inds])
                    uv = _project(np.linalg.inv(h), xy)
            except (ValueError, np.linalg.LinAlgError, cv.error):
                continue


def _sample(src, grid, uv):
    """按复原后的几何位置取样，单独记录出界点。"""
    image_xy = _project(grid.matrix, uv)
    x, y = image_xy[..., 0], image_xy[..., 1]
    h, w = src.shape[:2]
    inside = (x >= 2) & (x <= w - 3) & (y >= 2) & (y <= h - 3)
    flat = image_xy.reshape((-1, 1, 2))
    shape = x.shape + src.shape[2:]
    blocks = [cv.remap(src, arr.astype('float32'), None, cv.INTER_LINEAR)
              for arr in np.array_split(flat, len(flat) // 30000 + 1)]
    return np.concatenate(blocks, axis=0).reshape(shape).astype(float), inside


def _interior(img, grid):
    """量取各槽的明暗、径向曲率与颜色差异，检查一致的内壁纹理。"""
    r = float(np.median(grid.radii))
    delta = np.linspace(-.8, .8, 25)
    coords = np.stack(np.meshgrid(delta, delta), axis=-1).reshape(-1, 2)
    offsets = coords[np.linalg.norm(coords, axis=1) <= .77]
    patch, valid = _sample(img, grid, grid.sites[:, None, :] + offsets * r)
    if not valid.all():
        raise ValueError('truncated')
    gray = patch.mean(axis=-1)
    gray_dc = gray.mean(axis=1, keepdims=True)
    centered = gray - gray_dc
    spread = np.sqrt(np.mean(centered ** 2, axis=1))
    normed = centered / np.maximum(1, spread[:, None])
    center = np.median(normed, axis=0)
    likeness = np.einsum("ni,i->n", normed, center) / (np.linalg.norm(center) * np.sqrt(len(center)) + 1e-6)
    # 逐项累加窄矩阵，避免部分 Accelerate 版本对有限亮度样本误报浮点异常。
    plane = np.linalg.lstsq(offsets, centered.T, rcond=None)[0]
    curvature = np.std(centered.T - np.einsum("ij,jn->in", offsets, plane), axis=0)
    rho = np.linalg.norm(offsets, axis=1)
    # 先扣除平面光照趋势，再查沿半径的曲率和剩余纹理，排除相同凸起物。
    basis = np.column_stack((offsets, np.ones(len(rho)), rho ** 2))
    coef = np.linalg.lstsq(basis, gray.T, rcond=None)[0]
    if not np.isfinite(coef).all() or not np.isfinite(plane).all():
        raise ValueError("invalid light estimate")
    residual = np.std(gray.T - np.einsum("ij,jn->in", basis, coef), axis=0)
    chroma = patch - gray[..., None]
    distance = np.max(np.abs(chroma - np.median(chroma, axis=0)), axis=-1)
    fit = centered - np.median(centered, axis=0)
    return dict(likeness=likeness, dc=gray_dc.ravel(), spread=spread, curve=curvature,
                radial=coef[-1], residual=residual, slope=np.hypot(coef[0], coef[1]),
                local_delta=np.percentile(np.abs(fit), 95, axis=1),
                chroma=np.percentile(distance, 97, axis=1))


def _rim_metrics(gray, grid):
    """从原始亮度图沿半径重新寻找槽口，不复用前面的轮廓分割。"""
    theta = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    r = float(np.median(grid.radii))
    samples = np.linspace(.52 * r, min(.56, 1.42 * r), 27)
    vec = np.stack((np.cos(theta), np.sin(theta)), axis=1)
    profile, valid = _sample(gray, grid,
                             grid.sites[:, None, None, :] + vec[:, None, :] * samples[:, None])
    if not valid.all():
        raise ValueError('truncated')
    outer = np.argmin(np.abs(samples - 1.10 * r))
    inner = np.argmin(np.abs(samples - .77 * r))
    weight = profile[..., 6:] - profile[..., :-6]
    edge_radius = (samples[:-6] + samples[6:]) * .5
    score = weight * np.exp(-((edge_radius / r - 1.0) / .22)**2)
    size = edge_radius[score.argmax(axis=-1)]
    support = (score.max(axis=-1) >= 12) & (profile[..., outer] - profile[..., inner] > 7)
    return dict(support=support.mean(axis=1), edge=np.median(size, axis=1),
                contrast=np.median(profile[..., outer] - profile[..., inner], axis=1),
                radius_scatter=np.median(abs(size - r), axis=1), strength=np.median(score.max(axis=-1), axis=1))


def _rail(gray, grid, axis, sign):
    """垂直于每边取连续剖面，覆盖每两槽之间的空隙。"""
    dimensions = grid.shape[::-1]
    along = np.arange((dimensions[1 - axis] - 1) * 12 + 1) / 12
    outward = np.arange(19, 80) / 50
    uv = np.zeros((len(along), len(outward), 2))
    uv[..., axis] = (dimensions[axis] - 1 if sign > 0 else 0) + sign * outward
    uv[..., 1 - axis] = along[:, None]
    strip, valid = _sample(gray, grid, uv)
    return along, outward, strip, valid


def _rail_evidence(gray, grid):
    """检查四边边框和前侧与格距一致的槽体投影起伏。"""
    checks = []
    axis_size = np.array(grid.shape[::-1])
    center = (axis_size - 1) / 2
    origin = _project(grid.matrix, center)
    jac = (_project(grid.matrix, center + .01 * np.eye(2)) - origin).T / .01
    _, vals, directions = np.linalg.svd(jac)
    tilt = directions[-1]
    if not np.isfinite(vals).all() or np.min(vals) < 1e-6:
        raise ValueError("singular projection")
    if np.sum(tilt * grid.matrix[2, :2]) > 0:
        tilt *= -1
    # 由板面的局部投影估计靠近相机的一边，在该方向独立查槽体的侧壁。
    perspective = np.linalg.norm(grid.matrix[2, :2])
    ratio = vals[-1] / vals[0]
    for axis in (0, 1):
        for sign in (-1, 1):
            along, outward, strip, valid = _rail(gray, grid, axis, sign)
            # 外面至少能看到一格距离，否则可能漏掉整行或整列。
            if not valid[:, outward <= 1.04].all():
                raise ValueError('clipped rail')
            dt = np.abs(strip[:, 4:] - strip[:, :-4])
            dt *= valid[:, 4:] & valid[:, :-4]
            centers = outward[2:-2]
            lo = max(.48, float(np.median(grid.radii)) + .048)
            dt[:, (centers < lo) | (centers > .95)] = 0.
            edge = np.max(dt, axis=1)
            peak = centers[np.argmax(dt, axis=1)]
            # 短基线的峰值用于比较两侧边距，降低宽梯度平台造成的定位偏差。
            fine = np.abs(np.diff(strip, axis=1))
            mid = (outward[1:] + outward[:-1]) / 2
            fine[:, (mid < lo) | (mid > .95)] = 0.
            offset = np.median(mid[np.argmax(fine, axis=1)])
            # 逐个槽间隙检查外框。裁掉半列时两边仍有梯度，间隙正中却没有。
            valleys = np.array([min(edge[i], np.median(edge[i-1:i+2]))
                                for i in range(6, len(edge), 12)])
            span = np.max(np.sum((dt > 17).astype(float), axis=0)) / len(along)
            zones = (np.arange(len(along) - 1) // 12)
            d = np.bincount(zones, weights=(edge[:-1] > 17)) / 12
            # 对照外框前后的明暗变化，测一倍槽距的起伏能否连续出现，排除平整印刷图。
            band = (outward >= .64) & (outward <= .84)
            distal = (outward >= 1.08) & (outward <= 1.56)
            if valid[:, band | distal].all():
                shadow = np.mean(strip[:, band], axis=1)
                recovery = np.percentile(strip[:, distal], 84, axis=1) - shadow
                lip = np.mean(strip[:, (outward >= .44) & (outward <= .50)], axis=1) - shadow
                cycles = shadow[:-1].reshape(-1, 12)
                periodic = np.fft.rfft(cycles, axis=1)[:, 1] / 6
                dark = (lip > 22) & (recovery > 17)
                frac = float(dark.mean())
                amplitude = float(np.abs(np.mean(periodic)))
                coherence = float(np.abs(np.mean(periodic)) / (np.mean(np.abs(periodic)) + .001))
                variation = float(np.percentile(np.abs(periodic), 30))
            else:
                frac = amplitude = coherence = variation = 0.
            checks.append(dict(axis=axis, sign=sign, near=float(tilt[axis] * sign),
                               valley=float(valleys.min()), coverage=float(np.mean(edge > 17)), weakest=float(d.min()),
                               span=float(span), median=float(np.median(peak)), offset=float(offset),
                               dark=frac, amp=amplitude, align=coherence, periodic=variation))
    return ratio, perspective, checks


def _registered(img, grid):
    """对齐各槽的主反光带，再找局部遮挡和异常亮度。"""
    radius = float(np.median(grid.radii))
    scale = np.linspace(-.88, .88, 33)
    coordinates = np.stack(np.meshgrid(scale, scale), axis=-1)
    colors, valid = _sample(img, grid, grid.sites[:, None, None, :] + radius * coordinates)
    if not valid.all():
        raise ValueError('clipped interior')
    light = np.mean(colors, axis=-1).astype(np.float32)
    # 只做小范围配准，吸收轮廓采样误差后查每个槽中剩余的局部遮挡。
    target = np.median(light[:, 6:-6, 6:-6], axis=0)
    aligned, outer = [], []
    for image in light:
        response = cv.matchTemplate(image[3:-3, 3:-3], target, cv.TM_CCOEFF_NORMED)
        _, _, _, (x, y) = cv.minMaxLoc(response)
        x, y = x + 3, y + 3
        aligned.append(image[y:y + target.shape[0], x:x + target.shape[1]])
        outer.append(image[y - 3:y + target.shape[0] + 3, x - 3:x + target.shape[1] + 3])
    aligned = np.array(aligned)
    aligned -= np.median(aligned, axis=(1, 2), keepdims=True)
    difference = aligned - np.median(aligned, axis=0)
    error = np.sqrt(np.mean(difference ** 2, axis=(1, 2)))
    coarse = np.array([cv.GaussianBlur(d, (5, 5), .98) for d in difference])
    center = np.max(abs(coarse[:, 4:-4, 4:-4]), axis=(1, 2))
    step = np.array([np.max(np.abs(cv.Laplacian(d, cv.CV_32F)[1:-1, 1:-1])) for d in difference])
    outer = np.array(outer)
    outer -= np.median(outer, axis=(1, 2), keepdims=True)
    delta = outer - np.median(outer, axis=0)
    filtered = np.array([cv.GaussianBlur(d, (5, 5), .98) for d in delta])
    mask = np.linalg.norm(coordinates[3:-3, 3:-3], axis=-1) <= .69
    local = np.max(abs(filtered[:, mask]), axis=1)
    return dict(error=error, center=center, step=step, local=local)


def _verify(img, gray, grid):
    """逐槽交叉核验。只要一处无法确证，整盘不报数。"""
    rim = _rim_metrics(gray, grid)
    if (rim['support'].min() < .76 or rim['contrast'].min() < 27
            or rim['strength'].min() < 19 or rim['radius_scatter'].max() > .049
            or np.max(abs(rim['edge'] - grid.radii)) > .062):
        return False
    appearance = _interior(img, grid)
    dc = appearance["dc"]
    flat = np.c_[np.ones(len(dc)), grid.sites]
    trend = np.einsum("ni,i->n", flat, np.linalg.lstsq(flat, dc, rcond=None)[0])
    if not np.isfinite(trend).all():
        return False
    spread = appearance['spread']
    # 哑光板上的局部色差可能很小。按同帧色噪和反光强度收紧色差阈值。
    tint_limit = min(16., max(1.5, 3 * np.median(appearance['chroma']),
                              .4 * np.median(appearance['residual'])))
    if (spread.min() < 8 or appearance['curve'].min() < 4
            or appearance['radial'].min() < -15
            or np.any((appearance['residual'] < 7)
                      & ((appearance['radial'] < 16) | (appearance['slope'] < 13)))
            or np.ptp(spread) > .52 * np.median(spread) or np.ptp(dc) > 50
            or np.max(abs(dc - trend)) > 13
            or appearance['likeness'].min() < .78
            or np.max(appearance['local_delta'] / spread) > 1.45
            or appearance['chroma'].max() > tint_limit):
        return False
    registered = _registered(img, grid)
    if (registered['local'].max() > min(34., 1.95 * np.median(registered['local']) + .05)
            or registered['center'].max() > 23 or registered['step'].max() > 52
            or registered['error'].max() > 14):
        return False
    ratio, perspective, sides = _rail_evidence(gray, grid)
    if any(q['coverage'] < .88 or q['weakest'] < .72 or q['span'] < .34 or q['valley'] < 16
           or not .48 <= q['median'] <= .86 for q in sides):
        return False
    # 与倾斜方向正交的两边很少受侧壁遮挡。边距不对称可能是遮罩截掉整列后的假边。
    for left, right in (sides[:2], sides[2:]):
        if abs(left['near']) < .33 and abs(left['offset'] - right['offset']) > .05:
            return False
    if ratio > .82 or not any((q['near'] > .33 or perspective < .008)
                              and q['dark'] > .53 and q['amp'] > 9
                              and q['align'] > .44 and q['periodic'] > 8
                              for q in sides):
        return False
    return True


def empty_well_shape(bgr: np.ndarray) -> tuple[int, int] | None:
    """仅向后台同帧复核提供确定的空槽行列，不能证明物体尺寸、用途或安全性。"""
    if (not isinstance(bgr, np.ndarray) or bgr.dtype != np.uint8 or bgr.ndim != 3
            or bgr.shape[2] != 3 or min(bgr.shape[:2]) < 96 or max(bgr.shape[:2]) > 960):
        return None
    try:
        # 取最亮通道，防止有色把手与暗槽连接在一起。
        ovals = _stable(cv.max(bgr[..., 0], cv.max(bgr[..., 1], bgr[..., 2])))
        grids = list(_propose(ovals))
        if len(grids) != 1:
            return None
        grid = grids[0]
        if len(ovals) - len(grid.sites) > 2:
            # 第二个残缺托盘可能只留下若干独立圆口，不能擅自选择其中一盘。
            return None
        corners = np.array([(0., 0.), (0., 1.), (1., 0.), (1., 1.)])
        outside = _project(grid.matrix, corners * (np.array(grid.shape[::-1]) - 1) + (corners - .5) * .96)
        if np.min(outside) < 3 or np.any(outside >= np.array(bgr.shape[:2][::-1]) - 3):
            return None
        gray = cv.cvtColor(bgr, cv.COLOR_BGR2GRAY)
        return grid.shape if _verify(bgr, gray, grid) else None
    except (ValueError, cv.error, np.linalg.LinAlgError, ArithmeticError):
        return None
