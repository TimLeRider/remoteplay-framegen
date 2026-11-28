"""Interface CustomTkinter — thème sombre, contrôle du moteur dans un processus séparé."""
import multiprocessing as mp
import queue
import time

import customtkinter as ctk

from core import winutils
from core.config import (DISPLAY_MODES, HOTKEYS, PROFILES, RESTART_KEYS, SOURCE_MODES,
                         TARGET_FPS, Config, app_dir)
from core.gpu_info import GpuMonitor
from core.hotkey import GlobalHotkey
from ui import theme as T

ctk.set_appearance_mode("dark")


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("PS Smooth")
        self.geometry("540x960")
        self.minsize(540, 900)
        self.configure(fg_color=T.BG)

        self.cfg = Config()
        self.gpu = GpuMonitor()
        self.events = queue.Queue()
        self.proc = self.cmd_q = self.stat_q = self.hotkey = None
        self._restart = False
        self._tick = 0
        self._windows = []

        self._build()
        self.refresh_windows()
        self._register_hotkey()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)

    # ------------------------------------------------------------------ construction UI
    def _card(self, title):
        card = ctk.CTkFrame(self, fg_color=T.CARD, corner_radius=14)
        card.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkLabel(card, text=title.upper(), font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=T.ACCENT).pack(anchor="w", padx=16, pady=(12, 4))
        return card

    def _row(self, parent, label):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=4)
        ctk.CTkLabel(row, text=label, text_color=T.TEXT, anchor="w").pack(side="left")
        return row

    def _menu(self, parent, label, key, values, width=250):
        row = self._row(parent, label)
        menu = ctk.CTkOptionMenu(row, values=values, width=width, fg_color=T.CARD2,
                                 button_color=T.CARD2, button_hover_color="#2a2d33",
                                 dropdown_fg_color=T.CARD2, text_color=T.TEXT,
                                 command=lambda v, k=key: self._opt(k, v))
        menu.set(self.cfg.get(key))
        menu.pack(side="right")
        return menu

    def _switch(self, parent, label, key):
        row = self._row(parent, label)
        var = ctk.BooleanVar(value=self.cfg.get(key))
        sw = ctk.CTkSwitch(row, text="", variable=var, progress_color=T.ACCENT, width=46,
                           command=lambda k=key, v=var: self._opt(k, v.get()))
        sw.pack(side="right")
        return var

    def _build(self):
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(18, 10))
        ctk.CTkLabel(head, text="PS SMOOTH", font=ctk.CTkFont(size=26, weight="bold"),
                     text_color=T.TEXT).pack(side="left")
        self.status = ctk.CTkLabel(head, text="● Arrêté", text_color=T.MUTED,
                                   font=ctk.CTkFont(size=13, weight="bold"))
        self.status.pack(side="right")

        # --- Cible
        c = self._card("Fenêtre cible")
        row = self._row(c, "Fenêtre")
        ctk.CTkButton(row, text="⟳", width=36, fg_color=T.CARD2, hover_color="#2a2d33",
                      command=self.refresh_windows).pack(side="right", padx=(6, 0))
        self.win_menu = ctk.CTkOptionMenu(row, values=["…"], width=300, fg_color=T.CARD2,
                                          button_color=T.CARD2, dropdown_fg_color=T.CARD2,
                                          command=lambda v: self._opt("window_title", v))
        self.win_menu.pack(side="right")
        self._menu(c, "FPS d'origine", "source_fps", SOURCE_MODES)
        ctk.CTkFrame(c, height=8, fg_color="transparent").pack()

        # --- Fluidification
        c = self._card("Fluidification")
        self._switch(c, "Frame generation (temps réel)", "enabled")
        self._menu(c, "Profil de rendu", "profile", PROFILES, 300)
        self._menu(c, "FPS cible", "target_fps", TARGET_FPS, 120)
        self._switch(c, "Upscaling + netteté GPU", "upscaling")
        row = self._row(c, "Netteté")
        sl = ctk.CTkSlider(row, from_=0, to=1, number_of_steps=20, width=250, progress_color=T.ACCENT,
                           button_color=T.ACCENT, button_hover_color=T.ACCENT_H,
                           command=lambda v: self._opt("sharpness", round(float(v), 2)))
        sl.set(self.cfg.get("sharpness"))
        sl.pack(side="right")
        ctk.CTkFrame(c, height=8, fg_color="transparent").pack()

        # --- Affichage
        c = self._card("Affichage")
        self._menu(c, "Mode", "display_mode", DISPLAY_MODES, 250)
        self._menu(c, "Raccourci global", "hotkey", HOTKEYS, 180)
        self._switch(c, "Masquer l'interface au démarrage", "hide_ui_on_start")
        self._switch(c, "Rendu transparent aux clics (plein écran)", "click_through")
        ctk.CTkFrame(c, height=8, fg_color="transparent").pack()

        # --- Bouton principal
        self.btn = ctk.CTkButton(self, text="▶  DÉMARRER", height=48, corner_radius=12,
                                 font=ctk.CTkFont(size=16, weight="bold"), fg_color=T.ACCENT,
                                 hover_color=T.ACCENT_H, text_color="#0d0e10", command=self.toggle)
        self.btn.pack(fill="x", padx=16, pady=(2, 10))

        # --- Temps réel
        c = self._card("Temps réel")
        grid = ctk.CTkFrame(c, fg_color="transparent")
        grid.pack(fill="x", padx=12, pady=(0, 6))
        self.m_fps = self._metric(grid, "FPS affichés", 0)
        self.m_src = self._metric(grid, "FPS source", 1)
        self.m_lat = self._metric(grid, "Latence ajoutée", 2)
        self.gpu_lbl = ctk.CTkLabel(c, text="GPU : " + self.gpu.text(), text_color=T.TEXT, anchor="w")
        self.gpu_lbl.pack(fill="x", padx=16)
        self.info_lbl = ctk.CTkLabel(c, text="", text_color=T.MUTED, anchor="w", justify="left", wraplength=480)
        self.info_lbl.pack(fill="x", padx=16, pady=(2, 12))

        self.hint = ctk.CTkLabel(self, text="", text_color=T.MUTED, font=ctk.CTkFont(size=12))
        self.hint.pack(pady=(0, 8))
        self._update_hint()

    def _metric(self, parent, caption, col):
        parent.grid_columnconfigure(col, weight=1)
        f = ctk.CTkFrame(parent, fg_color=T.CARD2, corner_radius=10)
        f.grid(row=0, column=col, padx=4, sticky="nsew")
        v = ctk.CTkLabel(f, text="—", font=ctk.CTkFont(size=24, weight="bold"), text_color=T.TEXT)
        v.pack(pady=(10, 0))
        ctk.CTkLabel(f, text=caption, font=ctk.CTkFont(size=11), text_color=T.MUTED).pack(pady=(0, 10))
        return v

    # ------------------------------------------------------------------ fenêtres / réglages
    def refresh_windows(self):
        titles = [t for _, t in winutils.list_windows()]
        wanted = self.cfg.get("window_title")
        match = next((t for t in titles if t.lower() == wanted.lower()), None) \
            or next((t for t in titles if wanted.lower() in t.lower()), None) \
            or next((t for t in titles if "remote play" in t.lower()), None)
        current = match or wanted
        values = sorted(set(titles + [current]), key=str.lower)
        self.win_menu.configure(values=[v[:70] for v in values])
        self.win_menu.set(current[:70])
        if match and match != wanted:
            self.cfg.set("window_title", match)

    def _opt(self, key, value):
        self.cfg.set(key, value)
        if key == "hotkey":
            self._register_hotkey()
            self._update_hint()
        if self.proc and self.proc.is_alive():
            if key in RESTART_KEYS:
                self._restart = True
                self.stop()
            else:
                self.cmd_q.put(("config", self.cfg.as_dict()))

    def _update_hint(self):
        self.hint.configure(text=f"Raccourci global : {self.cfg.get('hotkey')} (démarrer / arrêter)")

    def _register_hotkey(self):
        if self.hotkey:
            self.hotkey.stop()
        self.hotkey = GlobalHotkey(self.cfg.get("hotkey"), lambda: self.events.put("toggle"))
        if not self.hotkey.start():
            self.info_lbl.configure(text="⚠ Raccourci indisponible (déjà utilisé par une autre application ?)")

    # ------------------------------------------------------------------ moteur
    def toggle(self):
        if self.proc and self.proc.is_alive():
            self.stop()
        else:
            self.start()

    def start(self):
        if self.proc and self.proc.is_alive():
            return
        from core.engine import run_engine           # import tardif : UI légère au lancement
        ctx = mp.get_context("spawn")
        self.cmd_q, self.stat_q = ctx.Queue(), ctx.Queue()
        self.proc = ctx.Process(target=run_engine, args=(self.cfg.as_dict(), self.cmd_q, self.stat_q),
                                daemon=True)
        self.proc.start()
        self.btn.configure(text="■  ARRÊTER", fg_color=T.RED, hover_color=T.RED_H, text_color="white")
        self._set_status("● Démarrage…", T.ORANGE)
        self.info_lbl.configure(text="")
        if self.cfg.get("hide_ui_on_start"):
            self.withdraw()

    def stop(self):
        if not self.proc:
            return
        try:
            self.cmd_q.put(("stop",))
        except Exception:
            pass
        self.after(2000, self._force_kill)

    def _force_kill(self):
        if self.proc and self.proc.is_alive():
            self.proc.terminate()

    def _engine_stopped(self):
        self.proc = None
        self.btn.configure(text="▶  DÉMARRER", fg_color=T.ACCENT, hover_color=T.ACCENT_H, text_color="#0d0e10")
        self._set_status("● Arrêté", T.MUTED)
        for lbl in (self.m_fps, self.m_src, self.m_lat):
            lbl.configure(text="—", text_color=T.TEXT)
        self.deiconify()
        if self._restart:
            self._restart = False
            self.after(300, self.start)

    def _set_status(self, text, color):
        self.status.configure(text=text, text_color=color)

    def _handle(self, msg):
        kind = msg.get("type")
        if kind == "stats":
            self._set_status("● Actif", T.ACCENT)
            self.m_fps.configure(text=f"{msg['fps']:.0f}")
            self.m_src.configure(text=f"{msg['src_fps']:.0f}")
            lat = msg["latency"]
            color = T.ACCENT if lat < 20 else (T.ORANGE if lat < 45 else T.RED_H)
            self.m_lat.configure(text=f"~{lat:.0f} ms", text_color=color)
            self.info_lbl.configure(
                text=f"{msg['capture']} · {msg['res']} · sortie {msg['hz']:.0f} Hz\n"
                     f"Vecteurs fiables {msg['reliable']:.0f} % · mouvement ≈ {msg['motion']:.0f} px/image · "
                     f"captures brutes {msg['raw']:.0f}/s · doublons ignorés {msg['dups']:.0f}/s")
        elif kind == "log":
            self.info_lbl.configure(text=msg["msg"])
        elif kind == "error":
            try:
                with open(app_dir() / "error.log", "a", encoding="utf-8") as f:
                    f.write(time.strftime("[%Y-%m-%d %H:%M:%S]\n") + msg["msg"] + "\n")
            except OSError:
                pass
            last = [l for l in msg["msg"].strip().splitlines() if l.strip()][-1]
            self.info_lbl.configure(text=f"⚠ {last[:300]}")
            self._set_status("● Erreur", T.RED_H)
            self._restart = False

    def _poll(self):
        try:
            while True:
                if self.events.get_nowait() == "toggle":
                    self.toggle()
        except queue.Empty:
            pass
        if self.stat_q:
            try:
                while True:
                    self._handle(self.stat_q.get_nowait())
            except queue.Empty:
                pass
        if self.proc and not self.proc.is_alive():
            self._engine_stopped()
        self._tick += 1
        if self._tick % 10 == 0:
            self.gpu_lbl.configure(text="GPU : " + self.gpu.text())
        self.after(100, self._poll)

    def _on_close(self):
        if self.hotkey:
            self.hotkey.stop()
        if self.proc and self.proc.is_alive():
            self.proc.terminate()
        self.destroy()
