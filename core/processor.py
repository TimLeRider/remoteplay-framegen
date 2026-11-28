"""Fluidification GPU : estimation de mouvement + interpolation/extrapolation + netteté."""
import time

import moderngl

from . import shaders
from .config import PROFILES, SOURCE_MODES

# Profils de rendu
#  - extrapolate : affiche l'image reçue immédiatement puis la « pousse » selon le mouvement
#                  mesuré => AUCUN retard ajouté, mais artefacts possibles sur les bords.
#  - interpolate : calcule les images entre N-1 et N => rendu plus propre, mais retard
#                  d'une image source (≈33 ms à 30 FPS).
PROFILE_PARAMS = {
    PROFILES[0]: dict(mode="extrapolate", radius=6, stride=2, quality=False),
    PROFILES[1]: dict(mode="interpolate", radius=8, stride=2, quality=False),
    PROFILES[2]: dict(mode="interpolate", radius=8, stride=1, quality=True),
}


def _set(prog, name, value):
    try:
        prog[name].value = value
    except KeyError:      # uniform supprimé par le compilateur (inutilisé)
        pass


class FrameProcessor:
    def __init__(self, ctx: moderngl.Context):
        self.ctx = ctx
        mk = lambda fs: ctx.program(vertex_shader=shaders.VERT, fragment_shader=fs)
        self.p_luma, self.p_me = mk(shaders.LUMA), mk(shaders.MOTION)
        self.p_warp, self.p_final = mk(shaders.WARP), mk(shaders.FINAL)
        self.v_luma, self.v_me = ctx.vertex_array(self.p_luma, []), ctx.vertex_array(self.p_me, [])
        self.v_warp, self.v_final = ctx.vertex_array(self.p_warp, []), ctx.vertex_array(self.p_final, [])
        self._res = []
        self.w = self.h = 0
        self.n = 0                      # nombre d'images sources reçues depuis (ré)allocation
        self.cur = 0
        self.ts_cur = 0.0
        self.period = 1 / 30
        self.push_ms = 0.0              # temps de traitement par image source
        self.enabled, self.fixed30 = True, False
        self.params = PROFILE_PARAMS[PROFILES[0]]
        self.bicubic, self.sharp = False, 0.0

    # ------------------------------------------------------------------ configuration
    def configure(self, cfg: dict):
        self.enabled = bool(cfg["enabled"])
        self.params = PROFILE_PARAMS[cfg["profile"]]
        post = bool(cfg["upscaling"]) or self.params["quality"]
        self.bicubic = post
        self.sharp = float(cfg["sharpness"]) if post else 0.0
        self.fixed30 = cfg["source_fps"] == SOURCE_MODES[1]
        if self.fixed30:
            self.period = 1 / 30

    @property
    def interpolating(self) -> bool:
        return self.enabled and self.params["mode"] == "interpolate"

    @property
    def latency_ms(self) -> float:
        """Retard estimé ajouté par rapport à la fenêtre Remote Play native."""
        extra = self.period * 1000.0 if self.interpolating and self.n >= 2 else 0.0
        return extra + self.push_ms

    @property
    def out_size(self):
        return self.w, self.h

    # ------------------------------------------------------------------ ressources GPU
    def _tex(self, size, comps, dtype="f1"):
        t = self.ctx.texture(size, comps, dtype=dtype)
        t.filter = (moderngl.LINEAR, moderngl.LINEAR)
        t.repeat_x = t.repeat_y = False
        self._res.append(t)
        return t

    def _alloc(self, w, h):
        for r in self._res:
            r.release()
        self._res = []
        self.w, self.h = w, h
        lw, lh = max(1, w // 2), max(1, h // 2)
        gw, gh = (lw + 7) // 8, (lh + 7) // 8
        self.frames = [self._tex((w, h), 4), self._tex((w, h), 4)]
        for t in self.frames:
            t.swizzle = "BGRA"          # dxcam fournit du BGRA
        self.lumas = [self._tex((lw, lh), 1), self._tex((lw, lh), 1)]
        self.luma_fbos = [self.ctx.framebuffer(color_attachments=[t]) for t in self.lumas]
        self.mv = self._tex((gw, gh), 4, "f2")
        self.mv_fbo = self.ctx.framebuffer(color_attachments=[self.mv])
        self.mv_fbo.clear(0.0, 0.0, 1.0, 1.0)
        self.out = self._tex((w, h), 4)
        self.out_fbo = self.ctx.framebuffer(color_attachments=[self.out])
        self._res += self.luma_fbos + [self.mv_fbo, self.out_fbo]
        self.n, self.cur = 0, 0

    # ------------------------------------------------------------------ nouvelle image source
    def push(self, frame, ts):
        h, w = frame.shape[:2]
        if (w, h) != (self.w, self.h):
            self._alloc(w, h)
        t0 = time.perf_counter()
        if self.n == 0:
            for t in self.frames:
                t.write(frame)
            self._luma(0)
            self._luma(1)
            self.cur = 0
        else:
            self.cur ^= 1
            self.frames[self.cur].write(frame)
            self._luma(self.cur)
            self._motion()
            self.ctx.finish()
            self.push_ms = self.push_ms * 0.8 + (time.perf_counter() - t0) * 1000.0 * 0.2
        if self.n >= 1 and not self.fixed30:
            dt = ts - self.ts_cur
            if 1 / 120 < dt < 1 / 15:   # ignore les trous (pause, changement de fenêtre)
                self.period = self.period * 0.85 + dt * 0.15
        self.ts_cur = ts
        self.n += 1

    def _luma(self, i):
        self.luma_fbos[i].use()
        self.frames[i].use(0)
        _set(self.p_luma, "src", 0)
        self.v_luma.render(moderngl.TRIANGLES, vertices=3)

    def _motion(self):
        self.mv_fbo.use()
        self.lumas[self.cur].use(0)
        self.lumas[self.cur ^ 1].use(1)
        _set(self.p_me, "cur", 0)
        _set(self.p_me, "prev", 1)
        _set(self.p_me, "radius", self.params["radius"])
        _set(self.p_me, "stride", self.params["stride"])
        self.v_me.render(moderngl.TRIANGLES, vertices=3)

    # ------------------------------------------------------------------ image à afficher
    def render(self, now) -> bool:
        """Calcule l'image intermédiaire pour l'instant `now`. False si rien à afficher."""
        if self.w == 0:
            return False
        mode, s = 0, 0.0
        if self.enabled and self.n >= 2:
            s = min(1.0, max(0.0, (now - self.ts_cur) / self.period))
            mode = 1 if self.params["mode"] == "interpolate" else 2
        self.out_fbo.use()
        self.frames[self.cur].use(0)
        self.frames[self.cur ^ 1].use(1)
        self.mv.use(2)
        _set(self.p_warp, "cur", 0)
        _set(self.p_warp, "prev", 1)
        _set(self.p_warp, "mv", 2)
        _set(self.p_warp, "mode", mode)
        _set(self.p_warp, "s", s)
        self.v_warp.render(moderngl.TRIANGLES, vertices=3)
        return True

    def draw_final(self):
        """Dessine l'image traitée dans le framebuffer courant (upscaling + netteté)."""
        self.out.use(0)
        _set(self.p_final, "src", 0)
        _set(self.p_final, "src_size", (float(self.w), float(self.h)))
        _set(self.p_final, "sharpness", self.sharp)
        _set(self.p_final, "bicubic", 1 if self.bicubic else 0)
        self.v_final.render(moderngl.TRIANGLES, vertices=3)
