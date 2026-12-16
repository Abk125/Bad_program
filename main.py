
import os
import sys
import subprocess
import logging
import shutil

from backup_manager import run_backup


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
P_FILE = os.path.join(BASE_DIR, "p.py")

STARTUP_DIR = os.path.join(
    os.environ["APPDATA"],
    "Microsoft",
    "Windows",
    "Start Menu",
    "Programs",
    "Startup"
)

VBS_FILE = os.path.join(
    STARTUP_DIR,
    "EncryptedBackup.vbs"
)

LOG_FILE = os.path.join(BASE_DIR, "main.log")


def install_startup():

    os.makedirs(STARTUP_DIR, exist_ok=True)

    python_path = sys.executable
    main_path = os.path.abspath(__file__)

    vbs_content = f'''
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run """{python_path}"" """{main_path}""", 0, False
'''

    with open(VBS_FILE, "w", encoding="utf-8") as f:
        f.write(vbs_content)


def start_next_program():

    if not os.path.isfile(P_FILE):
        logging.error("p.py پیدا نشد.")
        return False

    subprocess.Popen(
        [sys.executable, P_FILE],
        cwd=BASE_DIR
    )

    return True


def main():

    logging.basicConfig(
        filename=LOG_FILE,
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s"
    )

    try:

        # ثبت خودکار در Startup ویندوز
        install_startup()

        logging.info("main.py شروع شد.")

        # اجرای عملیات بکاپ
        result = run_backup()

        if result is True:

            logging.info("بکاپ با موفقیت کامل شد.")

            start_next_program()

        else:

            logging.warning(
                "بکاپ کامل نشده است؛ p.py اجرا نشد."
            )

    except Exception:

        logging.exception("خطا در اجرای main.py")


if __name__ == "__main__":
    main()
