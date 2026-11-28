"""Capture rapide de la zone cliente d'une fenêtre (DXGI Desktop Duplication via dxcam).

La fenêtre de rendu est exclue de la capture (WDA_EXCLUDEFROMCAPTURE) : on capture donc
toujours la fenêtre Remote Play située « dessous », sans effet miroir.
"""
import threading
import time

import numpy as np

from . import winutils

DUP_TOL = 0.25  # écart moyen (sur 255) sous lequel deux images sont considérées identiques


class WindowCapture:
    def __init__(self, title_filter: str, monitor_index: int = -1):
        self.title_filter = title_filter
        self.monitor_index = monitor_index
        self.status = "Recherche de la fenêtre…"
        self.monitor_rect = None       # (l, t, r, b) du moniteur de la fenêtre cible
        self.dups = 0                  # images en double ignorées (diagnostic)
        self.raw = 0                   # nouvelles images brutes reçues de DXGI (diagnostic)
        self._lock = threading.Lock()
        self._frame, self._seq, self._ts = None, 0, 0.0
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="capture", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(2.0)

    def latest(self):
        """(numéro de séquence, horodatage perf_counter, image BGRA h×w×4)."""
        with self._lock:
            return self._seq, self._ts, self._frame

    def _run(self):
        import dxcam  # créé dans CE thread (COM / contexte D3D11)

        cams, hwnd, region, out_idx, last_check, sig = {}, None, None, 0, 0.0, None
        while not self._stop.is_set():
            now = time.perf_counter()
            if hwnd is None or now - last_check > 0.5:
                last_check = now
                hwnd = winutils.find_window(self.title_filter)
                if hwnd is None:
                    self.status = f"Fenêtre « {self.title_filter} » introuvable"
                    time.sleep(0.2)
                    continue
                geo = winutils.client_geometry(hwnd)
                if geo is None:
                    self.status = "Fenêtre réduite ou invalide"
                    hwnd = None
                    time.sleep(0.2)
                    continue
                ml, mt, mr, mb = geo["monitor"]
                self.monitor_rect = geo["monitor"]
                l, t, r, b = geo["rect"]
                region = (max(0, l - ml), max(0, t - mt), min(mr - ml, r - ml), min(mb - mt, b - mt))
                out_idx = self.monitor_index if self.monitor_index >= 0 else geo["mon_index"]
                if region[2] - region[0] < 32 or region[3] - region[1] < 32:
                    self.status = "Fenêtre hors du moniteur"
                    hwnd = None
                    time.sleep(0.2)
                    continue
                if out_idx not in cams:
                    try:
                        cams[out_idx] = dxcam.create(output_idx=out_idx, output_color="BGRA")
                    except Exception as exc:  # moniteur / sortie DXGI inexistant
                        self.status = f"Capture impossible (sortie {out_idx}) : {exc}"
                        hwnd = None
                        time.sleep(1.0)
                        continue
                self.status = "Capture active"

            try:
                frame = cams[out_idx].grab(region=region)   # None si aucune nouvelle image
            except Exception as exc:
                self.status = f"Erreur de capture : {exc}"
                time.sleep(0.1)
                continue
            if frame is None:
                time.sleep(0.0005)
                continue
            ts = time.perf_counter()
            self.raw += 1
            # Écarte les images « en double » : bureau modifié ailleurs, ou flux Remote Play à 60 Hz
            # qui répète l'image 30 FPS (réencodée => jamais strictement identique, d'où une tolérance).
            small = frame[::8, ::8, :3].astype(np.int16)
            dup = sig is not None and small.shape == sig.shape and np.abs(small - sig).mean() < DUP_TOL
            sig = small                       # comparaison avec l'image CAPTURÉE précédente
            if dup:
                self.dups += 1
                continue
            frame = np.ascontiguousarray(np.array(frame))   # copie : le tampon dxcam est réutilisé
            if frame.shape[2] == 3:                          # sécurité : force 4 canaux (BGRA)
                frame = np.dstack([frame, np.full(frame.shape[:2] + (1,), 255, np.uint8)])
            with self._lock:
                self._frame, self._ts = frame, ts
                self._seq += 1

        for cam in cams.values():
            try:
                cam.release()
            except Exception:
                pass
