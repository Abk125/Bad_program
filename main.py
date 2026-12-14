
import subprocess
import sys
import os
import winreg
from pathlib import Path

from zip import run_backup


def setup_startup():
    """Register main.py to run automatically at Windows login."""

    main_path = Path(__file__).resolve()
    python_path = Path(sys.executable).resolve()

    command = f'"{python_path}" "{main_path}"'

    registry_path = (
        r"Software\Microsoft\Windows\CurrentVersion\Run"
    )

    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER,
        registry_path
    ) as key:
        winreg.SetValueEx(
            key,
            "EncryptedBackup",
            0,
            winreg.REG_SZ,
            command
        )


def main():
    print("Starting backup...")

    try:
        # ثبت اجرای خودکار ویندوز
        setup_startup()

        # اجرای بکاپ
        result = run_backup()

        if result is True:
            print("100% Backup completed successfully.")

            # اجرای p.py فقط پس از موفقیت بکاپ
            p_file = Path(__file__).resolve().parent / "p.py"

            if p_file.exists():
                subprocess.run(
                    [sys.executable, str(p_file)],
                    check=True
                )
            else:
                print("p.py was not found.")

        else:
            print("Backup failed. p.py will not run.")

    except Exception as error:
        print(f"Error: {error}")
        print("Backup failed. p.py will not run.")


if __name__ == "__main__":
    main()
