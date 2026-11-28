# PS Smooth

Fluidifie la fenêtre **PS Remote Play** (30 → 60/75/100/120/144 FPS) par traitement GPU temps réel
(estimation de mouvement + interpolation/extrapolation + netteté), sans chiaki-ng.

## Lancer depuis les sources (Windows 10 2004+ / 11, GPU NVIDIA)
    py -3.11 -m venv .venv && .venv\Scripts\activate
    pip install -r requirements.txt
    python main.py

## Compiler l'exe en local
    pip install pyinstaller
    pyinstaller --noconfirm --onefile --windowed --name PSSmooth ^
      --collect-all customtkinter --collect-all dxcam --collect-all comtypes ^
      --collect-all glfw --collect-all moderngl --collect-all glcontext --collect-all pynvml main.py
    # -> dist\PSSmooth.exe

Build automatique : `.github/workflows/build.yml` (artefact à chaque push, release sur tag `v*`).

## Utilisation
1. Ouvre PS Remote Play (fenêtre visible, non réduite), lance la partie.
2. PS Smooth → Rafraîchir → « PS Remote Play » → Démarrer (ou F10).
3. Pour arrêter : même raccourci global (Échap en mode fenêtré).
Un plantage est consigné dans `error.log` à côté de l'exe.
