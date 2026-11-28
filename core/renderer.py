"""Fenêtre de rendu fluide (GLFW + OpenGL) : plein écran sans bordure ou fenêtré."""
import glfw
import moderngl

from . import winutils

MOUSE_PASSTHROUGH = getattr(glfw, "MOUSE_PASSTHROUGH", 0x0002000D)
FOCUS_ON_SHOW = getattr(glfw, "FOCUS_ON_SHOW", 0x0002000C)
TITLE = "PS Smooth - Rendu"


class Renderer:
    def __init__(self, fullscreen: bool, click_through: bool):
        self.fullscreen = fullscreen
        self.click_through = click_through and fullscreen
        self.win = None
        self.ctx = None
        self.refresh = 60
        self.effective_hz = 60.0
        self.excluded = False

    def open(self, monitor_rect=None):
        if not glfw.init():
            raise RuntimeError("Initialisation GLFW impossible")
        mons = glfw.get_monitors()
        target = mons[0]
        if monitor_rect:   # moniteur le plus proche du coin haut-gauche de la fenêtre cible
            def dist(m):
                x, y = glfw.get_monitor_pos(m)
                return abs(x - monitor_rect[0]) + abs(y - monitor_rect[1])
            target = min(mons, key=dist)
        mx, my = glfw.get_monitor_pos(target)
        mode = glfw.get_video_mode(target)
        self.refresh = mode.refresh_rate or 60

        glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
        glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
        glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
        if self.fullscreen:
            glfw.window_hint(glfw.DECORATED, glfw.FALSE)
            glfw.window_hint(glfw.RESIZABLE, glfw.FALSE)
            glfw.window_hint(glfw.FLOATING, glfw.TRUE)
            glfw.window_hint(glfw.AUTO_ICONIFY, glfw.FALSE)
            glfw.window_hint(glfw.FOCUSED, glfw.FALSE)       # ne vole pas le focus à Remote Play
            glfw.window_hint(FOCUS_ON_SHOW, glfw.FALSE)
            if self.click_through:
                glfw.window_hint(MOUSE_PASSTHROUGH, glfw.TRUE)
            w, h = mode.size.width, mode.size.height
        else:
            w, h = 1280, 720
        self.win = glfw.create_window(w, h, TITLE, None, None)
        if not self.win:
            glfw.terminate()
            raise RuntimeError("Création de la fenêtre OpenGL impossible (pilote NVIDIA à jour ?)")
        if self.fullscreen:
            glfw.set_window_pos(self.win, mx, my)
        # Opacité 99,6 % : imperceptible, mais empêche Windows de considérer Remote Play
        # comme « totalement masqué » (certaines applis suspendent alors leur rendu).
        glfw.set_window_opacity(self.win, 0.996)
        glfw.make_context_current(self.win)
        glfw.set_key_callback(self.win, self._on_key)
        self.ctx = moderngl.create_context()
        self.excluded = winutils.exclude_from_capture(glfw.get_win32_window(self.win))
        self.set_target_fps(self.refresh)

    def _on_key(self, win, key, scancode, action, mods):
        if key == glfw.KEY_ESCAPE and action == glfw.PRESS:
            glfw.set_window_should_close(win, True)

    def set_target_fps(self, fps: int):
        """Cadence = fréquence écran / n (n entier) : pas de judder, V-Sync actif."""
        # Fenêtré : DWM ignore les intervalles > 1, la cadence est alors limitée par le moteur.
        n = max(1, round(self.refresh / max(1, fps))) if self.fullscreen else 1
        glfw.swap_interval(n)
        self.effective_hz = self.refresh / n

    def poll(self):
        glfw.poll_events()

    def should_close(self) -> bool:
        return glfw.window_should_close(self.win)

    def present(self, proc, now) -> bool:
        """Calcule + affiche une image. Retourne True si une image a été présentée."""
        W, H = glfw.get_framebuffer_size(self.win)
        if W == 0 or H == 0:     # fenêtre réduite
            return False
        scr = self.ctx.screen
        scr.use()
        scr.viewport = (0, 0, W, H)
        scr.clear(0.0, 0.0, 0.0, 1.0)
        shown = proc.render(now)
        scr.use()
        if shown:
            sw, sh = proc.out_size
            k = min(W / sw, H / sh)                       # bandes noires, ratio conservé
            vw, vh = int(sw * k), int(sh * k)
            scr.viewport = ((W - vw) // 2, (H - vh) // 2, vw, vh)
            proc.draw_final()
        glfw.swap_buffers(self.win)
        self.ctx.finish()        # évite que le pilote accumule des images en file (latence)
        return shown

    def close(self):
        if self.win:
            glfw.destroy_window(self.win)
            self.win = None
        glfw.terminate()
