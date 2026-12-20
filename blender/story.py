"""Motor de historias da Emily no Blender.

Le um roteiro JSON (o mesmo formato de 3d/series/*/epN.json), importa os personagens do Roblox com rig,
monta os cenarios, anima tudo (andar, correr, falar, acenar, cair...), cria as cameras e os cortes, coloca
legendas, titulo, chamada final e musica, e gera um video vertical 1080x1920 a 30 fps.

Terminal:
    blender -b -P blender/story.py -- blender/series/emily-and-lokii/ep1.json --render
Opcoes:
    --out PASTA         onde salvar historia.blend e historia.mp4 (padrao: blender/out/<nome do roteiro>)
    --timing ARQ.json   tempos e audios das vozes (timing.json de um job do projeto 3d); sem isso o tempo
                        de cada fala e estimado pelo numero de palavras
    --render            gera o MP4
    --stills 3,9,15     renderiza so esses segundos em PNG (para conferir rapido)
    --trecho 0-5        renderiza so esse pedaco do video em MP4 (segundos)
    --engine CYCLES     motor de render (padrao EEVEE); --samples N; --res 50 (porcentagem da resolucao)
Dentro do Blender: abra no Text Editor, ajuste ROTEIRO e clique em Run Script.

Coordenadas: toda a logica roda em "studs" do Roblox (Y para cima, camera do lado -Z, personagem olhando
para -Z), igual ao motor original; `rb()` converte para o Blender so na hora de gravar as chaves.
"""
import json
import math
import re
import sys
from pathlib import Path

import bpy
import bmesh
from mathutils import Vector

ROTEIRO = "//series/emily-and-lokii/ep1.json"  # usado quando roda dentro do Blender

try:
    AQUI = Path(__file__).resolve().parent
except NameError:
    AQUI = Path(bpy.path.abspath("//")).resolve()
if not (AQUI / "assets").exists() and (AQUI / "blender" / "assets").exists():
    AQUI = AQUI / "blender"
sys.path.insert(0, str(AQUI.parent / "tools"))
import roblox_import as ri  # noqa: E402

ASSETS = AQUI / "assets"
FPS = 30

# ----------------------------------------------------------------------------- utilidades


def rb(v):
    """Roblox (x, y para cima, z) -> Blender (x, -z, y)."""
    return Vector((v[0], -v[2], v[1]))


def imul(a, b):
    return (a * b) & 0xFFFFFFFF


def seed_from_id(s):
    h = 0x811C9DC5
    for ch in s:
        h = imul(h ^ ord(ch), 0x01000193)
    return h


def mulberry32(seed):
    a = seed & 0xFFFFFFFF

    def nxt():
        nonlocal a
        a = (a + 0x6D2B79F5) & 0xFFFFFFFF
        t = imul(a ^ (a >> 15), a | 1)
        t = (t ^ ((t + imul(t ^ (t >> 7), t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296
    return nxt


def clamp01(x):
    return min(1.0, max(0.0, x))


def ramp(u, span):
    c = clamp01(u / span)
    return c * c * (3 - 2 * c)


def osc(t, period, phase=0.0):
    return math.sin(2 * math.pi * t / period + phase)


def smooth(x):
    return x * x * (3 - 2 * x)


def ease_in_out(x):
    return 2 * x * x if x < 0.5 else 1 - 2 * (1 - x) * (1 - x)


def yaw_toward(a, b, fallback):
    dx, dz = b[0] - a[0], b[2] - a[2]
    return fallback if math.hypot(dx, dz) < 1e-6 else math.atan2(-dx, -dz)


def lerp_angle(a, b, w):
    return a + math.atan2(math.sin(b - a), math.cos(b - a)) * w


def strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", "", s)).strip()


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def srgb_to_linear(c):
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


# ----------------------------------------------------------------------------- linha do tempo

BEAT_PAD, TAIL = 0.15, 0.5
ACTION_MIN = {"walk_to": 1.2, "run_to": 0.8}
PALAVRAS_POR_SEG = 2.6
SHOT_ARITY = {"wide": 0, "medium": 0, "closeup": 1, "over_shoulder": 1, "two_shot": 2, "push_in": 1, "orbit": 0, "shake": 0}


def parse_shot(s):
    kind, _, rest = s.partition(":")
    targets = rest.split(",") if rest else []
    if kind not in SHOT_ARITY or len(targets) != SHOT_ARITY[kind]:
        raise ValueError(f'camera invalida "{s}"')
    return {"kind": kind, "targets": targets}


def compile_timeline(story, timing=None):
    lines = {l["beatId"]: l for l in (timing or {}).get("lines", [])}
    protagonist = story.get("protagonist") or next(c["id"] for c in story["cast"] if c.get("ref"))
    beats, scenes, t = [], [], 0.0
    for si, scene in enumerate(story["scenes"]):
        s0 = t
        for bi, beat in enumerate(scene["beats"]):
            bid = f"{si}.{bi}"
            raw = beat["say"]["line"] if "say" in beat else beat["narrate"]
            text = strip_tags(raw)
            line = lines.get(bid)
            dur = line["duration"] if line else max(1.4, len(text.split()) / PALAVRAS_POR_SEG + 0.35)
            by_who = {}
            for d in beat["do"]:
                by_who.setdefault(d["who"], []).append(d)
            need = max([0] + [sum(ACTION_MIN.get(d["act"], 0) for d in ds) for ds in by_who.values()])
            start = t
            end = start + max(dur + BEAT_PAD, need)
            actions = []
            for ds in by_who.values():
                at = start
                for i, d in enumerate(ds):
                    s = at
                    at = end if i == len(ds) - 1 else at + ACTION_MIN.get(d["act"], 0)
                    actions.append({**d, "start": s, "end": at})
            if line:
                words = [{"word": w["word"], "start": w["start"] + start, "end": w["end"] + start} for w in line["words"]]
            else:  # sem audio: espalha as palavras pela duracao, proporcional ao tamanho
                ws = text.split()
                total = sum(len(w) + 1 for w in ws) or 1
                words, k = [], start
                for w in ws:
                    d = dur * (len(w) + 1) / total
                    words.append({"word": w, "start": k, "end": k + d})
                    k += d
            beats.append({
                "id": bid, "scene": si, "start": start, "end": end,
                "speaker": beat["say"]["who"] if "say" in beat else protagonist,
                "kind": "say" if "say" in beat else "narrate", "text": text, "words": words,
                "shot": parse_shot(beat["shot"]), "actions": actions,
                "audio": line.get("file") if line else None,
            })
            t = end
        scenes.append({"index": si, "set": scene["set"], "time": scene["time"], "music": scene.get("music", story["music"]),
                       "start": s0, "end": t, "cast": scene.get("cast"), "starts": scene.get("starts", {})})
    return {"duration": t + TAIL, "scenes": scenes, "beats": beats, "protagonist": protagonist}


# ----------------------------------------------------------------------------- acoes (poses)
# Sinais iguais ao motor original: +X no ombro/quadril/cotovelo leva o membro para frente (-Z); -X no joelho dobra
# para tras; +X no pescoco/cintura inclina para tras. RightShoulder +Z levanta o braco para o lado; o esquerdo espelhado.


def in_place(ctx, joints, dy=0.0, face=False):
    yaw = yaw_toward(ctx["from"], ctx["lookAt"], ctx["fromYaw"]) if face and ctx.get("lookAt") else ctx["fromYaw"]
    f = ctx["from"]
    return {"pos": [f[0], f[1] + dy, f[2]], "yaw": yaw, "joints": joints}


def a_idle(u, t, ctx):
    r = mulberry32(ctx["seed"])
    p1, p2, p3, p4 = (r() * 2 * math.pi for _ in range(4))
    sway = 0.02 * osc(t, 3.2, p4)
    return in_place(ctx, {
        "Waist": [0.03 * osc(t, 3.2, p1), 0, 0], "Root": [0, 0, 0.012 * osc(t, 5.4, p3)],
        "Neck": [0.04 * osc(t, 4.3, p2), 0.1 * osc(t, 6.1, p3), 0.03 * osc(t, 7.3, p1)],
        "RightShoulder": [0, 0, 0.07 + sway], "LeftShoulder": [0, 0, -0.07 - sway],
    })


def mover(stride, leg, arm, bounce, lean):
    def fn(u, _t, ctx):
        to = ctx.get("to") or ctx["from"]
        f = ctx["from"]
        e = 0.5 * u + 0.5 * u * u * (3 - 2 * u)
        travel_yaw = yaw_toward(f, to, ctx["fromYaw"])
        dist = math.hypot(to[0] - f[0], to[2] - f[2])
        phase = 2 * math.pi * dist * e / stride
        s = math.sin(phase)
        amp = min(1, 0.5 + 3 * u * (1 - u)) * min(1, dist / 1.5)
        pos = [f[i] + (to[i] - f[i]) * e for i in range(3)]
        pos[1] += bounce * amp * abs(math.cos(phase))
        end_yaw = yaw_toward(to, ctx["lookAt"], travel_yaw) if ctx.get("lookAt") else travel_yaw
        return {"pos": pos, "yaw": lerp_angle(travel_yaw, end_yaw, smooth(clamp01((u - 0.75) / 0.25))), "joints": {
            "LeftHip": [leg * amp * s, 0, 0], "RightHip": [-leg * amp * s, 0, 0],
            "LeftKnee": [-amp * max(0, -s), 0, 0], "RightKnee": [-amp * max(0, s), 0, 0],
            "LeftAnkle": [0.25 * amp * max(0, s), 0, 0], "RightAnkle": [0.25 * amp * max(0, -s), 0, 0],
            "LeftShoulder": [-arm * amp * s, 0, 0], "RightShoulder": [arm * amp * s, 0, 0],
            "LeftElbow": [0.25 * amp + 0.35 * amp * max(0, s), 0, 0], "RightElbow": [0.25 * amp + 0.35 * amp * max(0, -s), 0, 0],
            "Waist": [-lean * amp, 0.14 * amp * s, 0], "Root": [0, 0, 0.03 * amp * s], "Neck": [lean * 0.6 * amp, 0, 0],
        }}
    return fn


TALK_STYLES = [
    lambda t, p1, p2: (lambda gR, gL: {"RightShoulder": [0.35 + 0.65 * gR, 0, 0.18 + 0.25 * gR], "RightElbow": [0.7 + 0.6 * gR, 0, 0],
                                        "LeftShoulder": [0.25 + 0.55 * gL, 0, -0.14 - 0.2 * gL], "LeftElbow": [0.6 + 0.5 * gL, 0, 0]})(
        max(0, osc(t, 1.7, p2)) ** 1.5, max(0, osc(t, 1.7, p2 + math.pi)) ** 1.5),
    lambda t, p1, p2: (lambda o: {"RightShoulder": [0.55, 0, 0.35 + 0.3 * o], "RightElbow": [1.0, 0, 0.2 * o],
                                  "LeftShoulder": [0.55, 0, -0.35 - 0.3 * o], "LeftElbow": [1.0, 0, -0.2 * o]})(0.5 + 0.5 * osc(t, 1.4)),
    lambda t, p1, p2: (lambda tap: {"RightShoulder": [1.0 + 0.15 * tap, 0, 0.12], "RightElbow": [0.35 + 0.2 * tap, 0, 0],
                                    "LeftShoulder": [0.15, 0, -0.1], "LeftElbow": [0.4, 0, 0]})(0.5 + 0.5 * osc(t, 0.8)),
    lambda t, p1, p2: (lambda s: {"RightShoulder": [0.3, 0, 0.45 + 0.15 * s], "RightElbow": [1.1, 0, 0.3],
                                  "LeftShoulder": [0.3, 0, -0.45 - 0.15 * s], "LeftElbow": [1.1, 0, -0.3], "Neck": [0.05, 0, 0.1 * s]})(0.5 + 0.5 * osc(t, 1.6)),
]


def mix_joints(a, b, w):
    out = {}
    for k in set(a) | set(b):
        x, y = a.get(k, [0, 0, 0]), b.get(k, [0, 0, 0])
        out[k] = [x[i] + (y[i] - x[i]) * w for i in range(3)]
    return out


def a_talk(_u, t, ctx):
    r = mulberry32(ctx["seed"])
    p1, p2, p3 = (r() * 2 * math.pi for _ in range(3))
    beat = abs(osc(t, 0.9, p1))
    phase = t / 1.7 + p3
    k = math.floor(phase)
    f = phase - k
    fade = 0.4 / 1.7
    w = smooth((f - (1 - fade)) / fade) if f > 1 - fade else 0
    j = mix_joints(TALK_STYLES[k % 4](t, p1, p2), TALK_STYLES[(k + 1) % 4](t, p1, p2), w)
    n = j.get("Neck", [0, 0, 0])
    j["Neck"] = [0.05 + 0.1 * beat + n[0], 0.07 * osc(t, 2.3, p2), 0.04 * osc(t, 3.1, p1) + n[2]]
    j["Waist"] = [-0.06 - 0.03 * beat, 0.04 * osc(t, 2.3, p1), 0]
    return in_place(ctx, j, 0.05 * beat, True)


def a_wave(u, t, ctx):
    k = ramp(u, 0.15)
    return in_place(ctx, {"RightShoulder": [0, 0, 2.6 * k], "RightElbow": [0, 0, 0.5 * k * osc(t, 0.5)]}, 0, True)


def a_point(u, _t, ctx):
    k = ramp(u, 0.15)
    return in_place(ctx, {"RightShoulder": [1.57 * k, 0, 0.1 * k], "Waist": [0, 0.15 * k, 0]}, 0, True)


def a_shocked(u, t, ctx):
    k = ramp(u, 0.1)
    p = in_place(ctx, {
        "RightShoulder": [0, 0, 1.9 * k], "LeftShoulder": [0, 0, -1.9 * k], "RightElbow": [0, 0, 0.9 * k], "LeftElbow": [0, 0, -0.9 * k],
        "Waist": [0.3 * k, 0, 0], "Neck": [0.2 * k + 0.03 * osc(t, 0.12), 0, 0.03 * osc(t, 0.1)],
    }, 0.12 * math.sin(math.pi * min(1, u * 6)) * (1 if u < 0.17 else 0))
    p["pos"][2] += 0.45 * k
    return p


def a_laugh(u, t, ctx):
    k, b = ramp(u, 0.15), osc(t, 0.3)
    return in_place(ctx, {"Neck": [0.5 * k, 0, 0], "Waist": [(0.25 + 0.08 * b) * k, 0, 0],
                          "RightShoulder": [0.4 * k, 0, -0.2 * k], "LeftShoulder": [0.4 * k, 0, 0.2 * k],
                          "RightElbow": [1.2 * k, 0, 0], "LeftElbow": [1.2 * k, 0, 0]}, 0.08 * k * abs(b))


def a_cry(u, t, ctx):
    k = ramp(u, 0.2)
    sob = 0.08 * k * osc(t, 0.25)
    return in_place(ctx, {"RightShoulder": [1.5 * k, 0, -1.5 * k + sob], "LeftShoulder": [1.5 * k, 0, 1.5 * k - sob],
                          "RightElbow": [1.4 * k, 0, 0], "LeftElbow": [1.4 * k, 0, 0], "Neck": [-0.25 * k, 0, 0]})


def a_facepalm(u, _t, ctx):
    k = ramp(u, 0.15)
    return in_place(ctx, {"RightShoulder": [1.9 * k, 0, -1.1 * k], "RightElbow": [0.8 * k, 0, 0], "Neck": [-0.25 * k, 0, 0], "Waist": [-0.1 * k, 0, 0]})


def a_jump(u, _t, ctx):
    air = (u - 0.25) / 0.55 if 0.25 < u < 0.8 else -1
    crouch = 0 if air >= 0 else math.sin(math.pi * (u / 0.25 if u < 0.25 else (u - 0.8) / 0.2))
    up = math.sin(math.pi * air) if air >= 0 else 0
    dy = 8 * air * (1 - air) if air >= 0 else -0.4 * crouch
    return in_place(ctx, {"LeftHip": [0.9 * crouch + 0.4 * up, 0, 0], "RightHip": [0.9 * crouch + 0.4 * up, 0, 0],
                          "LeftKnee": [-1.2 * crouch - 0.6 * up, 0, 0], "RightKnee": [-1.2 * crouch - 0.6 * up, 0, 0],
                          "RightShoulder": [-0.4 * crouch, 0, 2.4 * up], "LeftShoulder": [-0.4 * crouch, 0, -2.4 * up],
                          "Waist": [-0.3 * crouch, 0, 0]}, dy)


def seated(ctx, k):
    return in_place(ctx, {"LeftHip": [1.57 * k, 0, 0], "RightHip": [1.57 * k, 0, 0], "LeftKnee": [-1.57 * k, 0, 0], "RightKnee": [-1.57 * k, 0, 0],
                          "LeftShoulder": [0.5 * k, 0, 0], "RightShoulder": [0.5 * k, 0, 0]}, -0.5 * k)


def lying(ctx, k):
    return in_place(ctx, {"Root": [1.57 * k, 0, 0], "RightShoulder": [0, 0, 1.3 * k], "LeftShoulder": [0, 0, -1.3 * k],
                          "LeftHip": [0.3 * k, 0, 0], "RightKnee": [-0.5 * k, 0, 0]}, -1.35 * k)


def a_sit(u, _t, ctx):
    return seated(ctx, ramp(u, 0.3))


def a_stand_up(u, _t, ctx):
    k = 1 - ramp(u, 0.7)
    if ctx.get("posture") == "lie":
        return lying(ctx, k)
    p = seated(ctx, k)
    p["joints"]["Waist"] = [-0.4 * math.sin(math.pi * min(1, u / 0.7)), 0, 0]
    return p


def a_fall(u, t, ctx):
    k = ramp(u, 0.4)
    flail = (1 - k) * 0.4 * osc(t, 0.2)
    p = lying(ctx, k)
    p["joints"]["RightShoulder"][2] += flail
    p["joints"]["LeftShoulder"][2] -= flail
    return p


def a_hug(u, _t, ctx):
    k = ramp(u, 0.2)
    return in_place(ctx, {"RightShoulder": [1.4 * k, 0, -0.5 * k], "LeftShoulder": [1.4 * k, 0, 0.5 * k],
                          "RightElbow": [0.4 * k, 0, 0], "LeftElbow": [0.4 * k, 0, 0], "Waist": [-0.15 * k, 0, 0]}, 0, True)


ACTIONS = {"idle": a_idle, "walk_to": mover(3.4, 0.6, 0.5, 0.1, 0.05), "run_to": mover(5.2, 0.9, 0.9, 0.25, 0.22),
           "sit": a_sit, "stand_up": a_stand_up, "talk": a_talk, "point": a_point, "wave": a_wave, "hug": a_hug,
           "jump": a_jump, "fall": a_fall, "cry": a_cry, "laugh": a_laugh, "facepalm": a_facepalm, "shocked": a_shocked}
BLEND, STOP_SHORT, SPREAD = 0.2, 2.4, 1.9
LAYERED = {"idle", "talk", "point", "wave", "hug", "cry", "laugh", "facepalm", "shocked"}
UPPER = ["Waist", "Neck", "LeftShoulder", "RightShoulder", "LeftElbow", "RightElbow", "LeftWrist", "RightWrist"]
LEAVES = {"sit": "sit", "fall": "lie", "stand_up": "stand", "walk_to": "stand", "run_to": "stand", "jump": "stand"}


def fn_for(act, posture):
    fn = ACTIONS[act]
    if posture == "stand" or act not in LAYERED:
        return fn

    def held(u, t, ctx):
        base = seated(ctx, 1) if posture == "sit" else lying(ctx, 1)
        top = fn(u, t, ctx)
        for j in UPPER:
            if j in top["joints"]:
                base["joints"][j] = top["joints"][j]
        if posture == "sit":
            base["yaw"] = top["yaw"]
        return base
    return held


def mix_pose(a, b, w):
    return {"pos": [a["pos"][i] + (b["pos"][i] - a["pos"][i]) * w for i in range(3)],
            "yaw": lerp_angle(a["yaw"], b["yaw"], w), "joints": mix_joints(a["joints"], b["joints"], w)}


def slot_offset(k):
    return 0 if k <= 0 else math.ceil(k / 2) * SPREAD * (1 if k % 2 else -1)


def pose_at(who, t, beats, marks, home, seed, others=None):
    s = (seed ^ seed_from_id(who)) & 0xFFFFFFFF
    alls = [a for b in beats for a in b["actions"]]
    acts = sorted((a for a in alls if a["who"] == who), key=lambda a: a["start"])
    st = {"pos": list(home), "yaw": 0.0, "posture": "stand"}

    def ctx_of(extra=None):
        c = {"from": list(st["pos"]), "fromYaw": st["yaw"], "seed": s, "posture": st["posture"]}
        c.update(extra or {})
        return c
    segs = [{"fn": fn_for("idle", "stand"), "start": -math.inf, "end": math.inf, "ctx": ctx_of()}]

    def push(seg):
        while len(segs) > 1 and segs[-1]["start"] >= seg["start"]:
            segs.pop()
        segs.append(seg)

    def moving(x):
        return x["act"] in ("walk_to", "run_to")
    for a in acts:
        if a["start"] > t:
            break
        at = a.get("at")
        slot = 0
        if moving(a) and at in marks:
            same = [x for x in alls if moving(x) and x.get("at") == at and x["start"] == a["start"]]
            slot = max(0, next((i for i, x in enumerate(same) if x["who"] == who), 0))
        base = marks.get(at) if at is not None else None
        mark = [base[0] + slot_offset(slot), base[1], base[2]] if base and slot else base
        cast = None if (mark or at is None or at == who or not others) else others(at, a["start"])
        look = mark or cast
        to = None
        if moving(a):
            to = mark or st["pos"]
            if cast:
                dx, dz = cast[0] - st["pos"][0], cast[2] - st["pos"][2]
                d = math.hypot(dx, dz)
                k = (d - STOP_SHORT) / d if d > STOP_SHORT else 0
                to = [st["pos"][0] + dx * k, st["pos"][1], st["pos"][2] + dz * k]
        seg = {"fn": fn_for(a["act"], st["posture"]), "start": a["start"], "end": a["end"], "ctx": ctx_of({"to": to, "lookAt": look})}
        push(seg)
        endp = seg["fn"](1, a["end"], seg["ctx"])
        st["pos"] = [endp["pos"][0], home[1], endp["pos"][2]]
        st["yaw"] = endp["yaw"]
        st["posture"] = LEAVES.get(a["act"], st["posture"])
        if a["end"] <= t:
            push({"fn": fn_for("idle", st["posture"]), "start": a["end"], "end": math.inf, "ctx": ctx_of()})

    def ev(sg):
        u = clamp01((t - sg["start"]) / (sg["end"] - sg["start"])) if math.isfinite(sg["end"]) and sg["end"] > sg["start"] else 1
        return sg["fn"](u, t, sg["ctx"])
    cur = segs[-1]
    pose = ev(cur)
    if len(segs) > 1:
        w = (t - cur["start"]) / BLEND
        if w < 1:
            return mix_pose(ev(segs[-2]), pose, w)
    return pose


# ----------------------------------------------------------------------------- cena em cada instante

PERSONAL_SPACE, TURN = 3.0, 0.35


def last_started(xs, frame):
    ok = [x for x in xs if math.ceil(x["start"] * FPS) <= frame]
    return ok[-1] if ok else xs[0]


def item_of(who, t, beats):
    item, start = None, -math.inf
    for b in beats:
        for a in b["actions"]:
            if a["who"] == who and "item" in a and a["start"] <= t and a["start"] >= start:
                start = a["start"]
                item = None if a["item"] == "none" else a["item"]
    return item


def separate(ids, poses, moving):
    mv = {i: moving(i) for i in ids}
    for _ in range(3):
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                A, B = poses[ids[i]]["pos"], poses[ids[j]]["pos"]
                dx, dz = A[0] - B[0], A[2] - B[2]
                d = math.hypot(dx, dz)
                if d >= PERSONAL_SPACE:
                    continue
                nx, nz = (dx / d, dz / d) if d > 1e-6 else (1, 0)
                push = PERSONAL_SPACE - d
                wa = 0.5 if mv[ids[i]] == mv[ids[j]] else (1 if mv[ids[i]] else 0)
                sx, sz = -nz, nx
                for P, w, sg in ((A, wa, 1), (B, 1 - wa, -1)):
                    P[0] += w * push * (0.35 * nx + 0.65 * sx) * sg
                    P[2] += w * push * (0.35 * nz + 0.65 * sz) * sg


def face_each_other(ids, poses, beats, t, moving, others):
    talks = []
    for b in beats:
        if b["kind"] != "say" or b["speaker"] not in ids:
            continue
        fr = others(b["speaker"], b["start"])
        rest = [x for x in ids if x != b["speaker"]]
        if not rest:
            continue
        near = min(rest, key=lambda x: math.hypot(others(x, b["start"])[0] - fr[0], others(x, b["start"])[2] - fr[2]))
        talks.append({**b, "near": near})
    base = {i: poses[i]["yaw"] for i in ids}
    pos = {i: list(poses[i]["pos"]) for i in ids}
    for i in ids:
        if moving(i):
            continue
        mine = sorted((b for b in talks if b["speaker"] == i or b["near"] == i), key=lambda b: b["start"])
        runs = []
        for b in mine:
            partner = b["near"] if b["speaker"] == i else b["speaker"]
            if runs and b["start"] - runs[-1]["end"] < 0.1:
                runs[-1]["end"] = max(runs[-1]["end"], b["end"])
                runs[-1]["with"].append((b["start"], b["end"], partner))
            else:
                runs.append({"start": b["start"], "end": b["end"], "with": [(b["start"], b["end"], partner)]})
        run = next((r for r in runs if r["start"] - 1e-6 <= t <= r["end"] + 1e-6), None)
        if not run:
            continue
        x = clamp01(min(t - run["start"], run["end"] - t) / TURN)
        w = 0.85 * x * x * (3 - 2 * x)
        partner = next((p for s, e, p in run["with"] if s <= t <= e), run["with"][-1][2])
        poses[i]["yaw"] = lerp_angle(base[i], yaw_toward(pos[i], pos[partner], base[i]), w)


def homes_for(scene, sset, ids):
    hs = sset["homes"]
    mid = [(hs[1][0] + hs[2][0]) / 2, hs[1][1], hs[1][2]] if len(hs) >= 3 else hs[0]
    out = {}
    for i, cid in enumerate(ids):
        mk = scene["starts"].get(cid)
        if mk and mk in sset["marks"]:
            out[cid] = list(sset["marks"][mk])
        elif len(ids) == 2:
            out[cid] = [mid[0] + (2.2 if i == 0 else -2.2), mid[1], mid[2]]
        elif len(ids) == 1:
            out[cid] = list(mid)
        else:
            last = len(hs) - 1
            h = hs[min(i, last)]
            out[cid] = [h[0] + 1.5 * max(0, i - last), h[1], h[2]]
    return out


def compute(time, P, lock=None):
    tl, story, seed = P["timeline"], P["story"], P["seed"]
    frame = round(time * FPS)
    t = frame / FPS
    scene = last_started(tl["scenes"], frame)
    sset = P["sets"][scene["index"]]
    beats = [b for b in tl["beats"] if b["scene"] == scene["index"]]
    beat = last_started(beats, frame)
    ids = scene["cast"] or [c["id"] for c in story["cast"]]
    homes = homes_for(scene, sset, ids)
    marks = sset["marks"]

    def others(cid, tt):
        return pose_at(cid, tt, beats, marks, homes[cid], seed)["pos"] if cid in homes else marks.get("center", [0, 0, 0])

    poses = {i: pose_at(i, t, beats, marks, homes[i], seed, others) for i in ids}
    items = {i: item_of(i, t, tl["beats"]) for i in ids}

    def moving(i):
        a = pose_at(i, t - 1 / FPS, beats, marks, homes[i], seed, others)["pos"]
        b = pose_at(i, t + 1 / FPS, beats, marks, homes[i], seed, others)["pos"]
        return math.hypot(b[0] - a[0], b[2] - a[2]) > 1e-4
    mv = {i: moving(i) for i in ids}
    for i in ids:
        if items[i] and not mv[i]:
            poses[i]["joints"] = {**poses[i]["joints"], "RightShoulder": [0.08, 0, 0.1], "RightElbow": [0.22, 0, 0]}
    if beat["kind"] == "say":
        for i in ids:
            if i == beat["speaker"] or mv[i]:
                continue
            nod = max(0, math.sin(2 * math.pi * (t - beat["start"]) / 1.9 + seed % 7)) ** 3
            n = poses[i]["joints"].get("Neck", [0, 0, 0])
            poses[i]["joints"] = {**poses[i]["joints"], "Neck": [n[0] + 0.11 * nod, n[1], n[2]]}
    hugging = any(a["act"] == "hug" for a in beat["actions"])
    if not hugging:
        separate(ids, poses, lambda i: mv[i])
        face_each_other(ids, poses, beats, t, lambda i: mv[i], others)
    heads = {i: [poses[i]["pos"][0], poses[i]["pos"][1] + P["head_h"][i], poses[i]["pos"][2]] for i in ids}
    yaws = {i: poses[i]["yaw"] for i in ids}
    dur = beat["end"] - beat["start"]
    t_in = t - beat["start"]
    u = clamp01(t_in / dur if dur > 0 else 1)
    cam = camera_at(beat["shot"], u, dur, t_in, heads, sset, seed, beat["speaker"], yaws, lock)
    if beat["kind"] == "say" and any("!" in w["word"] for w in beat["words"]) and t_in < 0.35:
        k = t_in / 0.35
        cam["fov"] *= 0.88 + 0.12 * (1 - (1 - k) ** 3)
    return {"scene": scene["index"], "ids": ids, "poses": poses, "items": items, "camera": cam, "heads": heads, "yaws": yaws,
            "beat_start": math.ceil(beat["start"] * FPS) / FPS, "beat_end": beat["end"]}


def scene_state(time, P):
    first = compute(time, P)
    settled = compute(max(first["beat_start"], min(first["beat_end"] - 1 / FPS, first["beat_start"] + 0.5)), P)
    return compute(time, P, {"heads": settled["heads"], "yaws": settled["yaws"]})


# ----------------------------------------------------------------------------- camera

VFOV = 40
TAN_H = math.tan(math.radians(VFOV / 2)) * 9 / 16
THREE_QUARTER = 0.6


def mid3(ps):
    return [sum(p[i] for p in ps) / len(ps) for i in range(3)]


def cam_frame(c, d, dy, ty, fov, min_z=None):
    return {"pos": [c[0], c[1] + dy, (c[2] if min_z is None else min_z) - d], "target": [c[0], c[1] + ty, c[2]], "fov": fov}


def cam_facing(c, yaw, d, dy, ty, fov):
    return {"pos": [c[0] - d * math.sin(yaw), c[1] + dy, c[2] - d * math.cos(yaw)], "target": [c[0], c[1] + ty, c[2]], "fov": fov}


def seg_dist(p, a, b):
    ux, uz = b[0] - a[0], b[2] - a[2]
    k = clamp01(((p[0] - a[0]) * ux + (p[2] - a[2]) * uz) / ((ux * ux + uz * uz) or 1))
    return math.hypot(p[0] - a[0] - k * ux, p[2] - a[2] - k * uz)


def handheld(t, seed):
    r = mulberry32(seed)
    out = []
    for _ in range(3):
        p1, p2, p3 = (r() * 2 * math.pi for _ in range(3))
        w = 2 * math.pi * t
        out.append(0.03 * (0.6 * math.sin(w / 2.7 + p1) + 0.25 * math.sin(w / 1.7 + p2) + 0.15 * math.sin(w / 1.1 + p3)))
    return out


def camera_at(shot, u, beat_dur, t_in, heads, sset, seed, speaker, yaws, lock=None):
    if beat_dur > 3.4 and u > 0.55:
        ids = list(heads)
        alt = None
        if shot["kind"] == "wide" and len(ids) >= 2:
            alt = {"kind": "two_shot", "targets": ids[:2]}
        elif shot["kind"] == "two_shot":
            alt = {"kind": "closeup", "targets": [shot["targets"][1]]}
        elif shot["kind"] == "medium" and speaker:
            alt = {"kind": "closeup", "targets": [speaker]}
        if alt:
            shot, u = alt, (u - 0.55) / 0.45
    allh = list(heads.values())
    fallback = allh[0] if allh else [0, 4.5, 0]
    bounds = sset.get("bounds")

    def inside(p):
        return not bounds or (bounds["minX"] <= p[0] <= bounds["maxX"] and p[2] <= bounds["maxZ"])

    def head(i):
        return heads.get(i, fallback) if i else fallback

    def face_on(i, d, dy, ty, fov):
        c, yaw = head(i), yaws.get(i, 0)
        dh, dyaws = (lock or {}).get("heads", heads), (lock or {}).get("yaws", yaws)
        c0, yaw0 = dh.get(i, c), dyaws.get(i, yaw)
        oth = [p for k, p in dh.items() if k != i]

        def clear(cm):
            return min([math.inf] + [seg_dist(p, cm["pos"], c0) for p in oth])
        a0, b0 = cam_facing(c0, yaw0 + THREE_QUARTER, d, dy, ty, fov), cam_facing(c0, yaw0 - THREE_QUARTER, d, dy, ty, fov)
        ia, ib = inside(a0["pos"]), inside(b0["pos"])
        sign = (1 if ia else -1) if ia != ib else (-1 if clear(b0) > clear(a0) else 1)
        return cam_facing(c, yaw0 + sign * THREE_QUARTER, d, dy, ty, fov)

    def fit(half, base):
        return max(base, (half + 2.2) / TAN_H)
    k = shot["kind"]
    tg = shot["targets"]
    if k == "wide":
        c = mid3(allh or [fallback])
        span = max([abs(p[0] - c[0]) for p in allh] + [0])
        cam = cam_frame(c, fit(span, 10.5 if len(allh) <= 2 else 14), 1.5, -1.5, VFOV, min([p[2] for p in allh] + [c[2]]))
    elif k in ("medium", "shake"):
        cam = face_on(speaker, 9, -0.3, 0, VFOV)
        if k == "shake" and t_in < 0.4:
            q = 0.15 * (1 - t_in / 0.4)
            cam["pos"] = [cam["pos"][0] + q * math.sin(t_in * 90), cam["pos"][1] + q * math.cos(t_in * 70), cam["pos"][2]]
    elif k == "closeup":
        cam = face_on(tg[0], 10.5, 0, 0.7, 30)  # um pouco mais aberto que o original: o chapeu cabe no quadro
    elif k == "push_in":
        cam = face_on(tg[0], 12 - 3 * ease_in_out(u), -0.2, 0.4, 35)
    elif k == "two_shot":
        a, b = head(tg[0]), head(tg[1])
        cam = cam_frame(mid3([a, b]), fit(abs(a[0] - b[0]) / 2, 9.5), -0.3, -0.2, VFOV, min(a[2], b[2]))
    elif k == "over_shoulder":
        x = head(tg[0])
        rest = sorted((p for i, p in heads.items() if i != tg[0]), key=lambda p: math.hypot(p[0] - x[0], p[2] - x[2]))
        o = rest[0] if rest else None
        l = math.hypot(x[0] - o[0], x[2] - o[2]) if o else 0
        if not o or l < 0.5:
            cam = face_on(tg[0], 9, -0.3, 0, VFOV)
        else:
            nx, nz = (x[0] - o[0]) / l, (x[2] - o[2]) / l
            cam = {"pos": [o[0] - nx * 5.5 - nz * 1.7, o[1] + 0.6, o[2] - nz * 5.5 + nx * 1.7], "target": [x[0], x[1] - 0.2, x[2]], "fov": 40}
    else:  # orbit
        c = mid3(allh or [fallback])
        r = fit(max([math.hypot(p[0] - c[0], p[2] - c[2]) for p in allh] + [0]), 14)
        a = math.radians(-20 + 40 * u)
        cam = {"pos": [c[0] + r * math.sin(a), c[1] + 1.5, c[2] - r * math.cos(a)], "target": [c[0], c[1] - 1.5, c[2]], "fov": VFOV}
    if k in ("wide", "medium", "two_shot", "over_shoulder", "closeup"):
        q = 1 - 0.07 * ease_in_out(clamp01(u))
        cam["pos"] = [cam["target"][i] + (cam["pos"][i] - cam["target"][i]) * q for i in range(3)]
    if bounds:
        cam["pos"] = [min(bounds["maxX"], max(bounds["minX"], cam["pos"][0])), cam["pos"][1], min(bounds["maxZ"], cam["pos"][2])]
    n = handheld(t_in, seed)
    cam["pos"] = [cam["pos"][i] + n[i] for i in range(3)]
    return cam


# ----------------------------------------------------------------------------- cenarios

_mats = {}


def mat(color, rough=0.85):
    key = (color, rough)
    if key not in _mats:
        m = bpy.data.materials.new(f"cor_{color:06x}")
        m.diffuse_color = (*srgb_to_linear(hex_rgb(f"{color:06x}")), 1)
        m.use_nodes = True
        bsdf = m.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = m.diffuse_color
            bsdf.inputs["Roughness"].default_value = rough
        _mats[key] = m
    return _mats[key]


def add_mesh(col, name, build, color, loc, rough=0.85):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat(color, rough))
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    col.objects.link(ob)
    return ob


def box(col, w, h, d, color, x, y, z, rough=0.85):
    """Caixa com a base em y (studs do Roblox)."""
    def b(bm):
        bmesh.ops.create_cube(bm, size=1)
        bmesh.ops.scale(bm, vec=(w, d, h), verts=bm.verts)
    return add_mesh(col, "caixa", b, color, rb((x, y + h / 2, z)), rough)


def cyl(col, r, h, color, x, y, z):
    def b(bm):
        bmesh.ops.create_cone(bm, cap_ends=True, segments=20, radius1=r, radius2=r, depth=h)
    return add_mesh(col, "cilindro", b, color, rb((x, y + h / 2, z)))


def sphere(col, r, color, x, y, z, sz=1.0):
    def b(bm):
        bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=12, radius=r)
        bmesh.ops.scale(bm, vec=(1, 1, sz), verts=bm.verts)
    return add_mesh(col, "esfera", b, color, rb((x, y, z)))


def room(col, wall, floor, ceiling=None):
    box(col, 24, 0.2, 60, floor, 0, -0.2, -21)          # chao, ate bem perto da camera
    box(col, 24.4, 14, 0.4, wall, 0, 0, 9.1)             # parede do fundo
    for x in (-12.2, 12.2):
        box(col, 0.4, 14, 60, wall, x, 0, -21)           # paredes laterais
    box(col, 24.4, 0.4, 0.3, 0xffffff, 0, 0, 8.8)        # rodape
    if ceiling:
        box(col, 24.4, 0.3, 60, ceiling, 0, 14, -21)


def door(col, x, z, color=0x8a5a2b):
    box(col, 0.3, 7, 3.4, color, x, 0, z)
    sphere(col, 0.18, 0xd4af37, x - 0.25, 3.5, z - 1.2)


def tree(col, x, z, s=1.0):
    cyl(col, 0.45 * s, 4 * s, 0x7a4f2a, x, 0, z)
    sphere(col, 2.4 * s, 0x4caf50, x, 5.2 * s, z)
    sphere(col, 1.7 * s, 0x66bb6a, x + 1.2 * s, 6.3 * s, z - 0.4)


def bench(col, x, z, w=5):
    box(col, w, 0.4, 1.6, 0xa0703c, x, 1.6, z)
    box(col, w, 1.4, 0.25, 0xa0703c, x, 2.0, z + 0.75)
    for dx in (-w / 2 + 0.3, w / 2 - 0.3):
        box(col, 0.4, 1.6, 1.4, 0x3a3a3a, x + dx, 0, z)


def set_hallway(col):
    room(col, 0xcfe3ec, 0xe9e4d6)
    for i in range(10):  # armarios
        x = -10.8 + i * 2.4
        box(col, 2.3, 7.5, 1.0, [0x3f7fd0, 0x2f6fb5][i % 2], x, 0, 8.4, 0.5)
        box(col, 0.15, 0.8, 0.1, 0xdddddd, x + 0.7, 3.8, 7.85)
        for y in (6.2, 6.6):
            box(col, 1.6, 0.08, 0.1, 0x1d3f6e, x, y, 7.85)
    box(col, 14, 1.6, 0.2, 0xf2c14e, 0, 9.5, 8.7)   # faixa
    box(col, 3, 3, 0.2, 0xffffff, -8, 9, 8.7)       # mural
    door(col, 11.9, -2, 0x2f6fb5)
    bench(col, 7, 6.0)
    cyl(col, 0.8, 1.8, 0x6f7c8a, -7.4, 0, 6.6)
    return {"marks": {"center": [0, 0, 0], "door": [9, 0, -2], "lockers": [0, 0, 6.2], "entry": [7, 0, -1], "exit": [-10.5, 0, -1]},
            "homes": [[-6, 0, -1], [-2, 0, -1], [2, 0, -1], [6, 0, -1]]}


def set_classroom(col):
    room(col, 0xe7f1f5, 0xd9a066)
    box(col, 12, 5, 0.3, 0x2e5e3e, 0, 4, 8.7)        # quadro verde
    box(col, 12.6, 0.3, 0.6, 0x8a5a2b, 0, 3.8, 8.5)
    box(col, 5, 2.6, 2.4, 0xa0703c, 0, 0, 6)           # mesa do professor
    sphere(col, 0.35, 0xe2574c, 1.6, 2.95, 6)
    sphere(col, 0.8, 0x4a90e2, -1.6, 3.5, 6)
    for x, z in ((-8.5, 3.5), (-4, 3.5), (4, 3.5), (8.5, 3.5), (-8.5, 7), (-4, 7), (4, 7), (8.5, 7)):
        box(col, 3, 0.3, 2.2, 0xe0b57a, x, 2.4, z)
        for dx in (-1.25, 1.25):
            for dz in (-0.9, 0.9):
                box(col, 0.25, 2.4, 0.25, 0x8c939b, x + dx, 0, z + dz)
        box(col, 2, 0.3, 1.6, 0x4a90e2, x, 1.4, z + 2.2)     # cadeira
        box(col, 2, 1.8, 0.2, 0x4a90e2, x, 1.7, z + 3.0)
    cyl(col, 0.7, 1, 0xb9854a, 10.5, 0, 7.5)
    sphere(col, 1, 0x4caf50, 10.5, 2.3, 7.5)
    door(col, 11.9, -4)
    return {"marks": {"center": [0, 0, 0], "door": [9, 0, -4], "desk": [-6, 0, 0.6], "board": [0, 0, 7], "entry": [7, 0, -2], "exit": [-10.5, 0, -2]},
            "homes": [[-6, 0, -2], [-2, 0, -2], [2, 0, -2], [6, 0, -2]]}


def set_park(col):
    box(col, 240, 0.2, 240, 0x6cbf4f, 0, -0.2, 0)                     # grama
    box(col, 6, 0.05, 44, 0xc9b79c, 0, 0, 5)                          # caminho
    for x, z, r, c in ((-40, 95, 38, 0x6bbf5a), (30, 105, 46, 0x5fb34f), (100, 90, 34, 0x74c564), (-110, 80, 30, 0x66b956)):
        sphere(col, r, c, x, -r * 0.55, z, 0.7)                       # morros
    for i in range(9):
        tree(col, -36 + i * 9 + (i % 2) * 3, 30 + (i % 3) * 5, 1.5 + (i % 3) * 0.2)
    for x, z, s in ((-20, 18, 1.2), (-8, 22, 1), (20, 20, 1.3), (26, 8, 1), (-26, 6, 1.1)):
        tree(col, x, z, s)
    for i in range(8):
        sphere(col, 1.3, 0x4caf50 if i % 2 else 0x66bb6a, -16 + i * 5, 0.9, 14, 0.8)
    for i in range(24):
        box(col, 0.35, 2, 0.2, 0xd9a066, -23 + i * 2, 0, 12.5)
    box(col, 48, 0.25, 0.15, 0xa0703c, 0, 1.2, 12.4)
    bench(col, -9, 9, 6)
    for x, z, c in ((-4, 7, 0xff7eb6), (11, 6, 0xf2c14e), (-14, 7, 0xe2574c), (15, 9, 0xff7eb6), (3, 9, 0xf2c14e)):
        cyl(col, 0.08, 0.8, 0x2e7d32, x, 0, z)
        sphere(col, 0.35, c, x, 0.9, z)
    return {"marks": {"center": [0, 0, 3], "door": [15, 0, 4], "bench": [-9, 0, 5.5], "tree": [8, 0, 7.5], "entry": [9, 0, 3], "exit": [-11, 0, 3]},
            "homes": [[-6, 0, 3], [-2, 0, 3], [2, 0, 3], [6, 0, 3]], "outdoor": True}


def set_street(col):
    box(col, 240, 0.2, 240, 0x8fb86a, 0, -0.2, 0)
    box(col, 240, 0.05, 10, 0x55585e, 0, 0, -3)
    box(col, 240, 0.25, 4, 0xbdbdbd, 0, 0, 4)
    for i, c in enumerate((0xf2c14e, 0xe2574c, 0x4a90e2, 0x8fdc8f)):
        x = -24 + i * 16
        box(col, 12, 9, 8, c, x, 0, 14)
        box(col, 13, 0.6, 9, 0x6d4c41, x, 9, 14)
        box(col, 2.4, 4.5, 0.3, 0x5d4037, x, 0, 9.9)
    box(col, 7, 2.4, 3.4, 0xe53935, 10, 0.6, -6)
    return {"marks": {"center": [0, 0, 0], "door": [-24, 0, 8], "car": [10, 0, -3], "house": [-8, 0, 7], "entry": [9, 0, 1], "exit": [-11, 0, 1]},
            "homes": [[-6, 0, 1], [-2, 0, 1], [2, 0, 1], [6, 0, 1]], "outdoor": True}


def set_home(wall, floor, extra):
    def build(col):
        room(col, wall, floor)
        extra(col)
        door(col, 11.9, -2)
        return {"marks": {"center": [0, 0, 0], "door": [9, 0, -2], "bed": [-6, 0, 5], "window": [6, 0, 7], "sofa": [-4, 0, 4],
                          "tv": [5, 0, 7], "table": [0, 0, 4], "fridge": [8, 0, 7], "entry": [7, 0, -1], "exit": [-10.5, 0, -1]},
                "homes": [[-6, 0, -1], [-2, 0, -1], [2, 0, -1], [6, 0, -1]]}
    return build


SETS = {
    "school_hallway": set_hallway, "classroom": set_classroom, "park": set_park, "street": set_street,
    "bedroom": set_home(0xf3d9e8, 0xc8a27a, lambda c: (box(c, 7, 1.6, 9, 0xffffff, -6, 0, 5), box(c, 7, 0.8, 9, 0x9575cd, -6, 1.6, 5),
                                                        box(c, 6, 5, 0.2, 0xbfe3ff, 6, 4, 8.8))),
    "living_room": set_home(0xfdf1dc, 0xb58863, lambda c: (box(c, 9, 2, 3, 0x6d8fd6, -4, 0, 6), box(c, 9, 2.8, 0.8, 0x5c7ec4, -4, 2, 7.2),
                                                           box(c, 6, 3.4, 0.3, 0x111111, 5, 3, 8.7))),
    "kitchen": set_home(0xe8f5e9, 0xdedede, lambda c: (box(c, 14, 3.4, 2.4, 0xffffff, 0, 0, 7.6), box(c, 3, 7, 2.6, 0xcfd8dc, 8, 0, 7.4),
                                                       box(c, 5, 2.6, 3, 0xa0703c, 0, 0, 3))),
}
INDOOR_BOUNDS = {"minX": -11.2, "maxX": 11.2, "maxZ": 8.2}
LIGHT = {  # cor do sol, angulo (elevacao, direcao), forca do sol, cor do ceu
    "morning": ((1.0, 0.95, 0.86), (28, -60), 3.0, (0.62, 0.78, 1.0)),
    "afternoon": ((1.0, 1.0, 1.0), (60, 20), 3.5, (0.55, 0.75, 1.0)),
    "night": ((0.62, 0.7, 1.0), (45, -30), 0.6, (0.05, 0.07, 0.16)),
}


def build_set(name, time, col):
    pasta = ASSETS / "sets" / name
    modelos = sorted(p for p in pasta.glob("*") if p.suffix.lower() in (".obj", ".fbx")) if pasta.exists() else []
    if modelos:  # cenario exportado do Roblox Studio
        for m in modelos:
            for o in ri.importar(m):
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                col.objects.link(o)
        info = json.loads((pasta / "marks.json").read_text()) if (pasta / "marks.json").exists() else {}
        lay = {"marks": info.get("marks", {"center": [0, 0, 0], "entry": [9, 0, 0], "exit": [-11, 0, 0]}),
               "homes": info.get("homes", [[-6, 0, 0], [-2, 0, 0], [2, 0, 0], [6, 0, 0]]), "outdoor": not info.get("indoor", False)}
        if info.get("bounds"):
            lay["bounds"] = info["bounds"]
        print(f"[historia] cenario {name}: importado de {pasta}")
    else:
        lay = SETS.get(name, SETS["bedroom"])(col)
        if not lay.get("outdoor"):
            lay["bounds"] = INDOOR_BOUNDS
    if not lay.get("outdoor"):  # luz quente de dentro de casa
        lamp = bpy.data.lights.new("lampada", "POINT")
        lamp.energy, lamp.color, lamp.shadow_soft_size = 2500, (1, 0.86, 0.65), 2
        ob = bpy.data.objects.new("lampada", lamp)
        ob.location = rb((0, 11, 0))
        col.objects.link(ob)
        fill = bpy.data.lights.new("preenchimento", "AREA")
        fill.energy, fill.size = 4000, 14
        ob = bpy.data.objects.new("preenchimento", fill)
        ob.location = rb((0, 7, -26))
        ob.rotation_euler = (math.radians(90), 0, 0)
        col.objects.link(ob)
    return lay


# ----------------------------------------------------------------------------- personagens

JOINT_BONE = {"Root": "LowerTorso", "Waist": "UpperTorso", "Neck": "Head",
              "LeftShoulder": "LeftUpperArm", "RightShoulder": "RightUpperArm", "LeftElbow": "LeftLowerArm", "RightElbow": "RightLowerArm",
              "LeftWrist": "LeftHand", "RightWrist": "RightHand", "LeftHip": "LeftUpperLeg", "RightHip": "RightUpperLeg",
              "LeftKnee": "LeftLowerLeg", "RightKnee": "RightLowerLeg", "LeftAnkle": "LeftFoot", "RightAnkle": "RightFoot"}
PROPS = {"backpack": ((1.2, 1.4, 0.6), 0xe2574c), "gift": ((1.0, 1.0, 1.0), 0x9c6ade), "phone": ((0.4, 0.75, 0.1), 0x222222),
         "cake": ((1.2, 0.8, 1.2), 0xfff6e0), "door": ((0.2, 2, 1), 0x8a5a2b), "bed": ((1.5, 0.5, 2), 0xffffff),
         "table": ((1.5, 1, 1), 0xa0703c), "chair": ((1, 1.2, 1), 0x4a90e2), "car": ((1.6, 0.8, 0.8), 0xe53935), "dog": ((1.2, 0.8, 0.6), 0xc8a27a)}


def load_character(cid, roster, col):
    pasta = roster / cid
    info = json.loads((pasta / "character.json").read_text())
    obj = pasta / info["model"]["obj"]
    novos = ri.importar(obj)
    for o in novos:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        col.objects.link(o)
    malhas = [o for o in novos if o.type == "MESH"]
    tirar = set(ri.REMOVER.get(obj.stem, []))
    for o in [o for o in malhas if o.name.split(".")[0] in tirar]:
        malhas.remove(o)
        bpy.data.objects.remove(o)
    grupos = json.loads((pasta / "parts.json").read_text())["groups"] if (pasta / "parts.json").exists() else {}
    nomes, presos, acess = {}, {}, []
    for o in malhas:
        g = grupos.get(o.name.split(".")[0], {})
        if "part" in g:
            nomes[o] = g["part"]
        else:
            acess.append(o)
            if "attach" in g:
                presos[o] = g["attach"]
    if len(nomes) == 15:
        frente = Vector((0, 1, 0))  # exportes do Roblox Studio olham para -Z, que no Blender e +Y
    else:
        corpo = [o for o in malhas if not o.name.startswith("Handle")]
        acess = [o for o in malhas if o.name.startswith("Handle")]
        nomes, frente = ri.classificar(corpo)
    ri.endireitar(malhas, frente, olhar=Vector((0, 1, 0)))
    head_top = ri.bbox(next(o for o, n in nomes.items() if n == "Head"))
    head_h = (head_top[0].z + head_top[1].z) / 2
    rig = ri.montar_rig(cid, {n: o for o, n in nomes.items()}, acess, col, vertical=True, presos=presos)
    for pb in rig.pose.bones:
        pb.rotation_mode = "ZYX"  # mesma ordem do Euler 'XYZ' do three.js
    return rig, head_h, info


def make_prop(rig, item, col):
    """Objeto na mao direita. As pecas sao montadas em volta do centro do objeto (coordenadas do Roblox)."""
    (w, h, d), color = PROPS[item]
    ob = box(col, w, h, d, color, 0, -h / 2, 0)
    pecas = []
    if item == "backpack":  # bolso, alcas e alca de mao, para nao parecer um tijolo
        pecas = [box(col, w * 0.7, h * 0.45, 0.22, 0xb33c33, 0, -h * 0.4, -d / 2 - 0.1),
                 box(col, 0.16, 0.6, 0.16, 0x2b2b2b, -w * 0.25, h / 2, 0), box(col, 0.16, 0.6, 0.16, 0x2b2b2b, w * 0.25, h / 2, 0),
                 box(col, w * 0.66, 0.16, 0.16, 0x2b2b2b, 0, h / 2 + 0.6, 0)]
    elif item == "gift":
        pecas = [box(col, w + 0.05, h + 0.05, 0.22, 0xf2c14e, 0, -h / 2 - 0.02, 0), box(col, 0.22, h + 0.05, d + 0.05, 0xf2c14e, 0, -h / 2 - 0.02, 0)]
    for p in pecas:
        p.parent = ob
    ob.name = f"{rig.name}_{item}"
    ob.parent = rig
    ob.parent_type = "BONE"
    ob.parent_bone = "RightHand"
    ob.rotation_euler = (-math.pi / 2, 0, 0)  # o eixo Y do osso aponta para cima; o Z do objeto tambem passa a apontar
    ob.location = (0, -1.0 - h / 2, -0.1)     # pendurado logo abaixo da mao
    return ob


# ----------------------------------------------------------------------------- montagem


def key_hide(obs, frame, hidden):
    obs = [x for o in obs for x in [o, *o.children_recursive]]
    for o in obs:
        o.hide_render = o.hide_viewport = hidden
        o.keyframe_insert("hide_render", frame=frame)
        o.keyframe_insert("hide_viewport", frame=frame)


def build_story(story_path, timing_path=None, engine="BLENDER_EEVEE", samples=32, res=100):
    story = json.loads(Path(story_path).read_text())
    timing = json.loads(Path(timing_path).read_text()) if timing_path else None
    tl = compile_timeline(story, timing)
    roster = ASSETS / "characters"
    seed = seed_from_id(story["title"])

    if bpy.app.background:  # terminal: comeca de um arquivo vazio
        bpy.ops.wm.read_factory_settings(use_empty=True)
        s3d = bpy.context.scene
        s3d.name = "Historia3D"
    else:  # dentro do Blender: cria cenas novas sem apagar o que ja existe
        s3d = bpy.data.scenes.new("Historia3D")
        bpy.context.window.scene = s3d  # os importadores trabalham na cena ativa
    edit = bpy.data.scenes.new("Video")
    for sc in (edit, s3d):
        sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = 1080, 1920, res
        sc.render.fps = FPS
        sc.frame_start, sc.frame_end = 1, math.ceil(tl["duration"] * FPS)
    s3d.render.engine = engine
    if engine == "CYCLES":
        s3d.cycles.samples = samples
        s3d.cycles.device = "CPU"
    s3d.view_settings.view_transform = "Standard"

    def nova_col(nome):
        c = bpy.data.collections.new(nome)
        s3d.collection.children.link(c)
        return c

    sets, set_objs, built = {}, {}, {}
    for sc in tl["scenes"]:
        key = (sc["set"], sc["time"])
        if key not in built:
            col = nova_col(f"cenario_{sc['set']}_{sc['time']}")
            built[key] = (build_set(sc["set"], sc["time"], col), col)
        sets[sc["index"]] = built[key][0]
        set_objs[sc["index"]] = list(built[key][1].all_objects)

    rigs, head_h, colors, props = {}, {}, {}, {}
    used = {c["id"] for c in story["cast"]}
    for c in story["cast"]:
        ref = c.get("ref") or c["id"]
        if not (roster / ref / "character.json").exists():
            print(f"[historia] {c['id']}: personagem nao esta em {roster} - pulei")
            used.discard(c["id"])
            continue
        col = nova_col(f"personagem_{c['id']}")
        rig, hh, info = load_character(ref, roster, col)
        rigs[c["id"]], head_h[c["id"]], colors[c["id"]] = rig, hh, info.get("color", "#ff8fb1")
        items = {a["item"] for b in tl["beats"] for a in b["actions"] if a["who"] == c["id"] and a.get("item") not in (None, "none")}
        props[c["id"]] = {it: make_prop(rig, it, col) for it in items if it in PROPS}
    for sc in tl["scenes"]:
        if sc["cast"]:
            sc["cast"] = [i for i in sc["cast"] if i in rigs]
    story["cast"] = [c for c in story["cast"] if c["id"] in rigs]

    # sol e ceu (mudam a cada cena)
    sun_d = bpy.data.lights.new("sol", "SUN")
    sun = bpy.data.objects.new("sol", sun_d)
    s3d.collection.objects.link(sun)
    world = bpy.data.worlds.new("ceu")
    s3d.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    cam_d = bpy.data.cameras.new("camera")
    cam_d.sensor_fit, cam_d.sensor_height, cam_d.clip_start, cam_d.clip_end = "VERTICAL", 24, 0.1, 1000
    cam = bpy.data.objects.new("camera", cam_d)
    s3d.collection.objects.link(cam)
    s3d.camera = cam

    todos_cenarios = list({o for obs in set_objs.values() for o in obs})
    P = {"timeline": tl, "story": story, "seed": seed, "sets": sets, "head_h": head_h}
    for sc in tl["scenes"]:
        f0 = math.ceil(sc["start"] * FPS) + 1
        atual = set(set_objs[sc["index"]])
        key_hide([o for o in todos_cenarios if o not in atual], f0, True)
        key_hide(list(atual), f0, False)
        on = set(sc["cast"] or rigs)
        for cid, rig in rigs.items():
            key_hide([rig] + list(rig.children), f0, cid not in on)
        color, (elev, azim), strength, sky = LIGHT[sc["time"]]
        sun_d.color, sun_d.energy = color, strength
        sun.rotation_euler = (math.radians(90 - elev), 0, math.radians(azim))
        bg.inputs["Color"].default_value = (*sky, 1)
        bg.inputs["Strength"].default_value = 1.0 if sc["time"] != "night" else 0.4
        sun_d.keyframe_insert("color", frame=f0)
        sun_d.keyframe_insert("energy", frame=f0)
        sun.keyframe_insert("rotation_euler", frame=f0)
        bg.inputs["Color"].keyframe_insert("default_value", frame=f0)
        bg.inputs["Strength"].keyframe_insert("default_value", frame=f0)

    # anima quadro a quadro (as contas sao as do motor original; aqui so gravamos o resultado)
    n_frames = s3d.frame_end
    print(f"[historia] {story['title']}: {len(tl['beats'])} falas, {tl['duration']:.1f} s, {n_frames} quadros")
    shown_item = {cid: None for cid in rigs}
    for f in range(n_frames):
        st = scene_state(f / FPS, P)
        fr = f + 1
        for cid in st["ids"]:
            rig, p = rigs[cid], st["poses"][cid]
            rig.location = rb(p["pos"])
            rig.rotation_euler = (0, 0, p["yaw"])
            rig.keyframe_insert("location", frame=fr)
            rig.keyframe_insert("rotation_euler", frame=fr)
            for j, bone in JOINT_BONE.items():
                pb = rig.pose.bones.get(bone)
                if pb:
                    pb.rotation_euler = p["joints"].get(j, (0, 0, 0))
                    pb.keyframe_insert("rotation_euler", frame=fr)
            it = st["items"].get(cid)
            if it != shown_item[cid]:
                for name, ob in props[cid].items():
                    for o in [ob, *ob.children]:
                        o.hide_render = o.hide_viewport = name != it
                        o.keyframe_insert("hide_render", frame=fr)
                        o.keyframe_insert("hide_viewport", frame=fr)
                shown_item[cid] = it
        c = st["camera"]
        pos, tgt = rb(c["pos"]), rb(c["target"])
        cam.location = pos
        cam.rotation_euler = (tgt - pos).to_track_quat("-Z", "Y").to_euler()
        cam_d.lens = cam_d.sensor_height / (2 * math.tan(math.radians(c["fov"]) / 2))
        cam.keyframe_insert("location", frame=fr)
        cam.keyframe_insert("rotation_euler", frame=fr)
        cam_d.keyframe_insert("lens", frame=fr)
        if f % 150 == 0:
            print(f"[historia]   quadro {fr}/{n_frames}")
    for o in list(rigs.values()) + [cam]:  # quadro a quadro: sem suavizar entre um corte e outro
        ad = o.animation_data
        if ad and ad.action:
            for fc in all_fcurves(ad.action):
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"

    if bpy.context.window:
        bpy.context.window.scene = edit
    edit_video(edit, s3d, story, tl, colors, timing_path)
    return edit, s3d


def all_fcurves(action):
    if hasattr(action, "fcurves") and not hasattr(action, "layers"):
        return list(action.fcurves)
    out = []
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for bag in strip.channelbags:
                out += list(bag.fcurves)
    return out


# ----------------------------------------------------------------------------- legendas, titulo, chamada e som

MAX_WORDS, MAX_CHARS = 4, 21


def caption_chunks(beats):
    out = []
    for b in beats:
        words = [w for w in b["words"] if re.sub(r"\[[^\]]*\]?|\]", "", w["word"]).strip()]
        groups, cur = [], []
        for i, w in enumerate(words):
            cur.append(w)
            nxt = words[i + 1] if i + 1 < len(words) else None
            chars = sum(len(x["word"]) + 1 for x in cur)
            if len(cur) == MAX_WORDS or (nxt and chars + len(nxt["word"]) + 1 > MAX_CHARS) or re.search(r"[.,!?][\"')]*$", w["word"]):
                groups.append(cur)
                cur = []
        if cur:
            groups.append(cur)
        for i, g in enumerate(groups):
            end = groups[i + 1][0]["start"] if i + 1 < len(groups) else g[-1]["end"] + 0.2
            out.append({"start": g[0]["start"], "end": end, "text": " ".join(re.sub(r"\[[^\]]*\]?|\]", "", w["word"]) for w in g).strip(),
                        "speaker": b["speaker"], "kind": b["kind"]})
    return out


def text_strip(se, text, f0, f1, ch, y, size, color=(1, 1, 1, 1), font=None, outline=0.25):
    st = se.strips.new_effect(name=text[:20] or "texto", type="TEXT", channel=ch, frame_start=f0, length=max(1, f1 - f0))
    st.text, st.font_size, st.color = text, size, color
    st.location = (0.5, y)
    st.anchor_x, st.anchor_y, st.alignment_x = "CENTER", "CENTER", "CENTER"
    st.use_outline, st.outline_color, st.outline_width = True, (0, 0, 0, 1), outline
    st.use_shadow = False
    st.wrap_width = 0.9
    if font:
        st.font = font
    return st


def edit_video(edit, s3d, story, tl, colors, timing_path):
    se = edit.sequence_editor_create()
    se.strips.new_scene("historia", s3d, 1, 1)
    fonte = ASSETS / "fonts" / "LilitaOne-Regular.ttf"
    font = bpy.data.fonts.load(str(fonte)) if fonte.exists() else None
    fr = lambda s: int(round(s * FPS)) + 1  # noqa: E731
    for c in caption_chunks(tl["beats"]):
        cor = (1, 1, 1, 1) if c["kind"] == "narrate" else (*hex_rgb(colors.get(c["speaker"], "#ff8fb1")), 1)
        text_strip(se, c["text"].upper(), fr(c["start"]), fr(c["end"]), 3, 0.70, 92, cor, font)
    ep = story.get("episode")
    topo = f"PART {ep['number']}" if ep else ""
    if topo:
        text_strip(se, topo, 1, fr(3), 4, 0.90, 130, (1, 0.84, 0.04, 1), font, 0.3)
    text_strip(se, story["title"].upper(), 1, fr(3), 5, 0.82, 72, (1, 1, 1, 1), font)
    cta = story.get("cta")
    if cta:
        last = tl["beats"][-1]
        f0, f1 = fr(last["start"]), edit.frame_end + 1
        if cta["kind"] == "subscribe":
            if cta.get("next"):
                text_strip(se, f"PART {cta['next']} SOON", f0, f1, 4, 0.86, 110, (1, 0.84, 0.04, 1), font, 0.3)
            text_strip(se, "LIKE + SUBSCRIBE", f0, f1, 5, 0.22, 100, (1, 0.25, 0.25, 1), font, 0.3)
        else:
            text_strip(se, cta.get("question", "").upper(), f0, f1, 4, 0.86, 76, (1, 1, 1, 1), font)
            text_strip(se, f"A: {cta.get('a', '')}".upper(), f0, f1, 5, 0.25, 80, (0.3, 0.85, 1, 1), font)
            text_strip(se, f"B: {cta.get('b', '')}".upper(), f0, f1, 6, 0.18, 80, (1, 0.45, 0.45, 1), font)
    # musica de cada cena (volume baixo, para as vozes aparecerem)
    for sc in tl["scenes"]:
        pasta = ASSETS / "music" / sc["music"]
        faixas = sorted(pasta.glob("*.mp3")) if pasta.exists() else []
        if faixas:
            s = se.strips.new_sound(f"musica_{sc['index']}", str(faixas[0]), 7, fr(sc["start"]))
            s.volume = 0.22
            fim = fr(tl["duration"]) if sc is tl["scenes"][-1] else fr(sc["end"])
            if s.frame_final_end > fim:
                s.frame_final_end = fim
    if timing_path:  # vozes geradas pelo projeto 3d
        base = Path(timing_path).parent
        for b in tl["beats"]:
            if b["audio"] and (base / b["audio"]).exists():
                se.strips.new_sound(f"voz_{b['id']}", str(base / b["audio"]), 8, fr(b["start"]))


# ----------------------------------------------------------------------------- saida


def render(edit, out, stills=None, trecho=None):
    out.mkdir(parents=True, exist_ok=True)
    if trecho:  # so um pedaco do video, em segundos
        edit.frame_start, edit.frame_end = int(trecho[0] * FPS) + 1, int(trecho[1] * FPS)
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "historia.blend"))
    print(f"[historia] salvo {out / 'historia.blend'}")
    if True:
        if stills:
            edit.render.image_settings.file_format = "PNG"
            for s in stills:
                edit.frame_set(int(round(s * FPS)) + 1)
                edit.render.filepath = str(out / f"quadro_{s:05.1f}s.png")
                bpy.ops.render.render(write_still=True, scene=edit.name)
                print(f"[historia] {edit.render.filepath}")
            return
        if hasattr(edit.render.image_settings, "media_type"):
            edit.render.image_settings.media_type = "VIDEO"
        edit.render.image_settings.file_format = "FFMPEG"
        ff = edit.render.ffmpeg
        ff.format, ff.codec, ff.constant_rate_factor = "MPEG4", "H264", "HIGH"
        ff.audio_codec, ff.audio_bitrate = "AAC", 192
        edit.render.filepath = str(out / "historia.mp4")
        bpy.ops.render.render(animation=True, scene=edit.name)
        print(f"[historia] video: {out / 'historia.mp4'}")


def main(argv):
    args = {"story": None, "out": None, "timing": None, "render": False, "stills": None, "engine": "BLENDER_EEVEE", "samples": 32, "res": 100, "trecho": None}
    it = iter(argv)
    for a in it:
        if a == "--render":
            args["render"] = True
        elif a in ("--out", "--timing", "--engine"):
            args[a[2:]] = next(it)
        elif a in ("--samples", "--res"):
            args[a[2:]] = int(next(it))
        elif a == "--trecho":
            args["trecho"] = [float(x) for x in next(it).split("-")]
            args["render"] = True
        elif a == "--stills":
            args["stills"] = [float(x) for x in next(it).split(",")]
        else:
            args["story"] = a
    story = Path(bpy.path.abspath(args["story"] or ROTEIRO)).resolve()
    out = Path(args["out"]) if args["out"] else AQUI / "out" / story.stem
    edit, _ = build_story(story, args["timing"], args["engine"], args["samples"], args["res"])
    if args["render"] or args["stills"]:
        render(edit, out.resolve(), args["stills"], args["trecho"])
    else:
        out.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str((out / "historia.blend").resolve()))
        print(f"[historia] salvo {out / 'historia.blend'} (use --render para gerar o MP4)")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
