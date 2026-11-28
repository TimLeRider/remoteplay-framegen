"""Moteur : capture -> traitement GPU -> rendu. Tourne dans un PROCESSUS séparé
(la GUI ne peut donc jamais gêner la boucle temps réel)."""
import queue
import time
import traceback

from .config import DISPLAY_MODES


def run_engine(cfg: dict, cmd_q, stat_q):
    from . import winutils
    winutils.set_dpi_aware()
    winutils.high_res_timer()
    try:
        _run(cfg, cmd_q, stat_q)
    except Exception:
        stat_q.put({"type": "error", "msg": traceback.format_exc()})
    finally:
        stat_q.put({"type": "stopped"})


def _drain(cmd_q):
    cmds = []
    while True:
        try:
            cmds.append(cmd_q.get_nowait())
        except queue.Empty:
            return cmds


def _run(cfg, cmd_q, stat_q):
    from .capture import WindowCapture
    from .processor import FrameProcessor
    from .renderer import Renderer

    cap = WindowCapture(cfg["window_title"], cfg["monitor_index"])
    cap.start()
    renderer = None
    try:
        t0 = time.perf_counter()
        while cap.monitor_rect is None:                      # attend la fenêtre cible
            if any(c[0] == "stop" for c in _drain(cmd_q)):
                return
            if time.perf_counter() - t0 > 15:
                stat_q.put({"type": "error",
                            "msg": f"Fenêtre « {cfg['window_title']} » introuvable. "
                                   f"Ouvre PS Remote Play puis clique sur Rafraîchir."})
                return
            time.sleep(0.1)

        renderer = Renderer(cfg["display_mode"] == DISPLAY_MODES[0], cfg["click_through"])
        renderer.open(cap.monitor_rect)
        if not renderer.excluded:
            stat_q.put({"type": "log", "msg": "⚠ Exclusion de capture indisponible (Windows 10 2004+ requis)"})
        proc = FrameProcessor(renderer.ctx)
        proc.configure(cfg)
        renderer.set_target_fps(int(cfg["target_fps"]))

        last_seq, shown, received, t_stat, running = 0, 0, 0, time.perf_counter(), True
        last_dups = last_raw = 0
        target, next_t = int(cfg["target_fps"]), 0.0
        while running and not renderer.should_close():
            renderer.poll()
            for cmd in _drain(cmd_q):
                if cmd[0] == "stop":
                    running = False
                elif cmd[0] == "config":
                    cfg = cmd[1]
                    proc.configure(cfg)
                    target = int(cfg["target_fps"])
                    renderer.set_target_fps(target)
            seq, ts, frame = cap.latest()
            if frame is not None and seq != last_seq:
                last_seq = seq
                proc.push(frame, ts)
                received += 1
            now = time.perf_counter()
            # Limiteur logiciel : fenêtré, ou si l'écran est plus rapide que la cible
            limit = (not renderer.fullscreen) or renderer.effective_hz > target * 1.2
            if not limit or now >= next_t:
                if renderer.present(proc, now):
                    shown += 1
                next_t += 1.0 / target
                if now - next_t > 2.0 / target:
                    next_t = now
            else:
                time.sleep(0.0005)
            if now - t_stat >= 0.5:
                dt = now - t_stat
                stat_q.put({"type": "stats", "fps": shown / dt, "src_fps": received / dt,
                            "latency": proc.latency_ms + 0.5 * 1000.0 / max(1.0, renderer.effective_hz),
                            "hz": renderer.effective_hz, "res": f"{proc.w}x{proc.h}",
                            "capture": cap.status, "reliable": proc.reliable,
                            "motion": proc.motion_px, "dups": (cap.dups - last_dups) / dt,
                            "raw": (cap.raw - last_raw) / dt})
                last_dups, last_raw = cap.dups, cap.raw
                shown, received, t_stat = 0, 0, now
    finally:
        cap.stop()
        if renderer:
            renderer.close()
