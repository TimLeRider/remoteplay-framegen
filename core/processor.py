"""Fluidification GPU : estimation de mouvement + interpolation/extrapolation + netteté."""
import time

import moderngl
import numpy as np

from . import shaders
from .config import PROFILES, SOURCE_MODES

# Profils de rendu
#  - extrapolate : affiche l'image reçue immédiatement puis la « pousse » selon le mouvement
#                  mesuré => AUCUN retard ajouté, mais artefacts possibles sur les bords.
#  - interpolate : calcule les images entre N-1 et N => rendu plus propre, mais retard
#                  d'une image source (≈33 ms à 30 FPS).
# coarse = rayon de recherche grossière (1 unité = 8 px écran), fine = affinage (1 unité = 2 px).
PROFILE_PARAMS = {
    PROFILES[0]: dict(mode="extrapolate", coarse=16, fine=3, stride=2, quality=False),
    PROFILES[1]: dict(mode="interpolate", coarse=20, fine=4, stride=2, quality=False),
    PROFILES[2]: dict(mode="interpolate", coarse=24, fine=4, stride=1, quality=True),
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
        self.p_luma, self.p_down = mk(shaders.LUMA), mk(shaders.DOWN)
        self.p_coarse, self.p_me = mk(shaders.COARSE), mk(shaders.MOTION)
        self.p_warp, self.p_final = mk(shaders.WARP), mk(shaders.FINAL)
        va = lambda p: ctx.vertex_array(p, [])
        self.v_luma, self.v_down, self.v_coarse = va(self.p_luma), va(self.p_down), va(self.p_coarse)
        self.v_me, self.v_warp, self.v_final = va(self.p_me), va(self.p_warp), va(self.p_final)
        self._res = []
        self.w = self.h = 0
        self.n = 0                      # nombre d'images sources reçues depuis (ré)allocation
        self.cur = 0
        self.ts_cur = 0.0
        self.period = 1 / 30
        self.push_ms = 0.0              # temps de traitement par image source
        self.reliable, self.motion_px = 0.0, 0.0      # diagnostics (% de vecteurs fiables, px/image)
        self._pushes = 0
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
    def _tex(self, size, comps, dtype="f1", nearest=False):
        t = self.ctx.texture(size, comps, dtype=dtype)
        f = moderngl.NEAREST if nearest else moderngl.LINEAR
        t.filter = (f, f)
        t.repeat_x = t.repeat_y = False
        self._res.append(t)
        return t

    def _fbo(self, tex):
        f = self.ctx.framebuffer(color_attachments=[tex])
        self._res.append(f)
        return f

    def _alloc(self, w, h):
        for r in self._res:
            r.release()
        self._res = []
        self.w, self.h = w, h
        lw, lh = max(1, w // 2), max(1, h // 2)             # luminance 1/2
        cw, ch = max(1, (lw + 3) // 4), max(1, (lh + 3) // 4)   # luminance 1/8
        gw, gh = (lw + 7) // 8, (lh + 7) // 8               # grille de vecteurs fins
        gcw, gch = (cw + 3) // 4, (ch + 3) // 4             # grille de vecteurs grossiers
        self.frames = [self._tex((w, h), 4), self._tex((w, h), 4)]
        for t in self.frames:
            t.swizzle = "BGRA"          # dxcam fournit du BGRA
        self.lumas = [self._tex((lw, lh), 1), self._tex((lw, lh), 1)]
        self.luma_fbos = [self._fbo(t) for t in self.lumas]
        self.coarse = [self._tex((cw, ch), 1), self._tex((cw, ch), 1)]
        self.coarse_fbos = [self._fbo(t) for t in self.coarse]
        self.cmv = self._tex((gcw, gch), 4, "f2", nearest=True)
        self.cmv_fbo = self._fbo(self.cmv)
        self.cmv_fbo.clear(0.0, 0.0, 1.0, 1.0)
        self.mv = self._tex((gw, gh), 4, "f2")
        self.mv_fbo = self._fbo(self.mv)
        self.mv_fbo.clear(0.0, 0.0, 1.0, 1.0)
        self.out = self._tex((w, h), 4)
        self.out_fbo = self._fbo(self.out)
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
            self._pushes += 1
            if self._pushes % 15 == 0:
                self._sample_stats()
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
        self.coarse_fbos[i].use()
        self.lumas[i].use(0)
        _set(self.p_down, "src", 0)
        self.v_down.render(moderngl.TRIANGLES, vertices=3)

    def _motion(self):
        # 1) recherche grossière : grands déplacements
        self.cmv_fbo.use()
        self.coarse[self.cur].use(0)
        self.coarse[self.cur ^ 1].use(1)
        _set(self.p_coarse, "cur", 0)
        _set(self.p_coarse, "prev", 1)
        _set(self.p_coarse, "radius", self.params["coarse"])
        self.v_coarse.render(moderngl.TRIANGLES, vertices=3)
        # 2) affinage fin autour du vecteur grossier
        self.mv_fbo.use()
        self.lumas[self.cur].use(0)
        self.lumas[self.cur ^ 1].use(1)
        self.cmv.use(2)
        _set(self.p_me, "cur", 0)
        _set(self.p_me, "prev", 1)
        _set(self.p_me, "coarse", 2)
        _set(self.p_me, "radius", self.params["fine"])
        _set(self.p_me, "stride", self.params["stride"])
        self.v_me.render(moderngl.TRIANGLES, vertices=3)

    def _sample_stats(self):
        """Diagnostic : part de vecteurs fiables et mouvement typique (px écran / image source)."""
        try:
            a = np.frombuffer(self.mv.read(), dtype=np.float16).reshape(-1, 4).astype(np.float32)
            ok = a[:, 2] < 0.16
            mag = np.hypot(a[:, 0] * self.w, a[:, 1] * self.h)
            self.reliable = float(ok.mean() * 100.0)
            self.motion_px = float(np.percentile(mag[ok], 90)) if ok.any() else 0.0
        except Exception:
            pass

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
