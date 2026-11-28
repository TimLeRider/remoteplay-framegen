"""PS Smooth — point d'entrée."""
import multiprocessing as mp


def main():
    from core import winutils
    winutils.set_dpi_aware()
    from ui.app import App
    App().mainloop()


if __name__ == "__main__":
    mp.freeze_support()  # indispensable pour PyInstaller + multiprocessing (spawn)
    main()
