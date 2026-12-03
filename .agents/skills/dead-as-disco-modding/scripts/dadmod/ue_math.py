"""Minimal quaternion/transform math in Unreal conventions (stdlib only).

Unreal FTransform composition: World(child) = Local(child) * World(parent), i.e.
  rot_w   = parent_rot * local_rot
  trans_w = parent_rot.rotate(local_trans * parent_scale) + parent_trans
Quaternions are (x, y, z, w).
"""
import math


def q_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def q_conj(q):
    return (-q[0], -q[1], -q[2], q[3])


def q_norm(q):
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    return tuple(c / n for c in q)


def q_rotate(q, v):
    p = (v[0], v[1], v[2], 0.0)
    r = q_mul(q_mul(q, p), q_conj(q))
    return (r[0], r[1], r[2])


def q_angle_deg(a, b):
    d = abs(sum(x * y for x, y in zip(q_norm(a), q_norm(b))))
    return math.degrees(2 * math.acos(min(1.0, d)))


def world_transforms(bones):
    """bones: list of {name,parent,rotation,translation,scale} in parent-before-child order.
    Returns list of (rot, trans, scale) in component space (Unreal units/handedness)."""
    out = []
    for b in bones:
        r, t, s = tuple(b["rotation"]), tuple(b["translation"]), tuple(b["scale"])
        p = b["parent"]
        if p < 0:
            out.append((q_norm(r), t, s))
            continue
        pr, pt, ps = out[p]
        ts = (t[0] * ps[0], t[1] * ps[1], t[2] * ps[2])
        rt = q_rotate(pr, ts)
        out.append((q_norm(q_mul(pr, r)), (rt[0] + pt[0], rt[1] + pt[1], rt[2] + pt[2]), (s[0] * ps[0], s[1] * ps[1], s[2] * ps[2])))
    return out
