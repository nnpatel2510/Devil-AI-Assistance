"""Start the DEVIL desktop app without opening a console window."""
from __future__ import annotations

import os
import site
import sys
import traceback
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
LOG_DIR = APP_DIR / "logs"
LOG_FILE = LOG_DIR / "devil.log"


def main() -> None:
    os.chdir(APP_DIR)
    # The bundled embeddable Python uses python313._pth, which intentionally
    # omits the script's parent from sys.path. Add the app folder explicitly so
    # `from main import ...` works for desktop shortcuts launched via pythonw.
    app_dir = str(APP_DIR)
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    # Some embedded Python runtimes also omit a sibling virtual environment's
    # site-packages. When this launcher is run by <venv>\Scripts\pythonw.exe,
    # load that environment's packages before importing the app.
    exe_dir = Path(sys.executable).resolve().parent
    if exe_dir.name.casefold() == "scripts":
        venv_site = exe_dir.parent / "Lib" / "site-packages"
        if venv_site.is_dir():
            site.addsitedir(str(venv_site))
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_FILE.open("a", encoding="utf-8", buffering=1)
    sys.stdout = log
    sys.stderr = log
    try:
        from main import main as run_app
        run_app()
    except BaseException as exc:
        traceback.print_exc()
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None,
                f"DEVIL could not start: {type(exc).__name__}: {exc}\n\n"
                f"Full details were saved to:\n{LOG_FILE}",
                "DEVIL",
                0x10,
            )
        except Exception:
            pass
    finally:
        try:
            log.flush()
            log.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
