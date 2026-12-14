
import tkinter as tk
from tkinter import simpledialog, messagebox
from pynput import keyboard, mouse
import hashlib
import secrets
import json
import os
import sys
import time
import queue
import subprocess
import winreg
import ctypes

# =================================
# CHILD LOCK 2.0
# =================================

APP_NAME = "ChildLock"
APP_DIR = os.path.join(
    os.environ["APPDATA"], APP_NAME
)
CONFIG = os.path.join(APP_DIR, "config.json")

os.makedirs(APP_DIR, exist_ok=True)

# تنظیمات
ITERATIONS = 300000
MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 30

# وضعیت برنامه
locked = False
prompt_mode = False
pin_buffer = ""
wrong_attempts = 0
cooldown_until = 0

key_listener = None
mouse_listener = None

pressed_keys = set()
events = queue.Queue()

# =================================
# جلوگیری از اجرای همزمان
# =================================

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CreateMutexW.argtypes = [
    ctypes.c_void_p,
    ctypes.c_bool,
    ctypes.c_wchar_p
]

mutex_handle = kernel32.CreateMutexW(
    None, False, "Local\\ChildLock_Application"
)

if not mutex_handle or ctypes.get_last_error() == 183:
    if mutex_handle:
        kernel32.CloseHandle(mutex_handle)
    sys.exit(0)


# =================================
# رمز والدین
# =================================

def save_pin(pin):
    salt = secrets.token_bytes(16)

    hashed = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode(),
        salt,
        ITERATIONS
    )

    data = {
        "salt": salt.hex(),
        "hash": hashed.hex()
    }

    temp_file = CONFIG + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(data, f)

    os.replace(temp_file, CONFIG)


def check_pin(pin):
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            data = json.load(f)

        salt = bytes.fromhex(data["salt"])
        expected = bytes.fromhex(data["hash"])

        actual = hashlib.pbkdf2_hmac(
            "sha256",
            pin.encode(),
            salt,
            ITERATIONS
        )

        return secrets.compare_digest(actual, expected)

    except (OSError, ValueError, KeyError, TypeError):
        return False



def setup_password():
    if not os.path.exists(CONFIG):
        save_pin("1234")
        return True

    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            data = json.load(f)

        salt = bytes.fromhex(data["salt"])
        hashed = bytes.fromhex(data["hash"])

        return len(salt) == 16 and len(hashed) == 32

    except Exception:
        messagebox.showerror(
            "Child Lock",
            "فایل رمز خراب است."
        )
        return False


# =================================
# اجرای خودکار ویندوز
# =================================

def setup_startup():
    if getattr(sys, "frozen", False):
        command = subprocess.list2cmdline([sys.executable])
    else:
        pythonw = os.path.join(
            os.path.dirname(sys.executable),
            "pythonw.exe"
        )

        if not os.path.exists(pythonw):
            pythonw = sys.executable

        command = subprocess.list2cmdline([
            pythonw,
            os.path.abspath(__file__)
        ])

    key = winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Run",
        0,
        winreg.KEY_SET_VALUE
    )

    try:
        winreg.SetValueEx(
            key,
            APP_NAME,
            0,
            winreg.REG_SZ,
            command
        )
    finally:
        winreg.CloseKey(key)


# =================================
# رابط کاربری
# =================================

root = tk.Tk()
root.withdraw()
root.title("Child Lock")

root.configure(bg="black")

label = tk.Label(
    root,
    text="",
    font=("Tahoma", 35, "bold"),
    fg="white",
    bg="black",
    justify="center"
)

label.pack(expand=True)

root.protocol("WM_DELETE_WINDOW", lambda: None)


def show_message(text):
    label.config(text=text)
    root.deiconify()
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.lift()
    root.focus_force()


def show_lock():
    show_message("🔒\n\nقفل کودک")


def show_pin_screen():
    global pin_buffer

    label.config(
        text=(
            "🔒 قفل کودک\n\n"
            "رمز والدین را وارد کنید:\n\n"
            + "● " * len(pin_buffer)
            + "\n\nEnter: تأیید"
        )
    )


# =================================
# مدیریت Listenerها
# =================================

def stop_listeners():
    global key_listener, mouse_listener

    old_key = key_listener
    old_mouse = mouse_listener

    key_listener = None
    mouse_listener = None

    for listener in (old_key, old_mouse):
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

    for listener in (old_key, old_mouse):
        if listener is not None:
            try:
                listener.join(timeout=0.5)
            except Exception:
                pass


def start_normal_listener():
    global key_listener

    if key_listener is not None:
        return

    key_listener = keyboard.Listener(
        on_press=normal_key
    )

    key_listener.start()


# =================================
# تشخیص کلیدها
# =================================

def get_key_name(key):
    if isinstance(key, keyboard.KeyCode):
        if key.char:
            return key.char.lower()
        return ""

    if key == keyboard.Key.enter:
        return "enter"

    if key == keyboard.Key.backspace:
        return "backspace"

    if key == keyboard.Key.esc:
        return "esc"

    return str(key).replace("Key.", "").lower()


def normal_key(key):
    if key == keyboard.Key.f1:
        events.put(("lock", None))


def locked_key_press(key):
    global pressed_keys

    name = get_key_name(key)

    if name in ("ctrl_l", "ctrl_r"):
        pressed_keys.add("ctrl")

    if name in ("alt_l", "alt_r"):
        pressed_keys.add("alt")

    if prompt_mode:
        events.put(("input", name))

    elif (
        "ctrl" in pressed_keys
        and "alt" in pressed_keys
        and name == "p"
    ):
        events.put(("prompt", None))


def locked_key_release(key):
    name = get_key_name(key)

    if name in ("ctrl_l", "ctrl_r"):
        pressed_keys.discard("ctrl")

    if name in ("alt_l", "alt_r"):
        pressed_keys.discard("alt")


# =================================
# فعال کردن قفل
# =================================

def start_locked_listeners():
    global key_listener, mouse_listener

    try:
        key_listener = keyboard.Listener(
            on_press=locked_key_press,
            on_release=locked_key_release,
            suppress=True
        )

        key_listener.start()

        mouse_listener = mouse.Listener(
            on_move=lambda *args: None,
            on_click=lambda *args: None,
            on_scroll=lambda *args: None,
            suppress=True
        )

        mouse_listener.start()

    except Exception as error:
        stop_listeners()

        show_message(
            "قفل کودک\n\n"
            "خطا در فعال‌سازی محافظت ورودی‌ها\n"
            "سیستم را در حالت عادی نگه دارید.\n\n"
            + str(error)
        )


def activate_lock():
    global locked, prompt_mode, pin_buffer

    if locked:
        return

    stop_listeners()

    locked = True
    prompt_mode = False
    pin_buffer = ""

    pressed_keys.clear()

    show_lock()
    start_locked_listeners()


# =================================
# پنجره رمز والدین
# =================================

def begin_parent_login():
    global prompt_mode, pin_buffer

    if not locked or prompt_mode:
        return

    remaining = int(cooldown_until - time.monotonic())

    if remaining > 0:
        show_message(
            f"قفل کودک\n\n"
            f"لطفاً {remaining} ثانیه صبر کنید."
        )
        return

    pin_buffer = ""
    prompt_mode = True

    show_pin_screen()


def cancel_parent_login():
    global prompt_mode, pin_buffer

    prompt_mode = False
    pin_buffer = ""

    show_lock()


def verify_parent_pin():
    global locked, prompt_mode
    global wrong_attempts, pin_buffer

    if len(pin_buffer) != 4:
        return

    if check_pin(pin_buffer):
        prompt_mode = False
        pin_buffer = ""
        wrong_attempts = 0

        locked = False

        stop_listeners()

        pressed_keys.clear()

        root.withdraw()

        start_normal_listener()

        return

    wrong_attempts += 1
    pin_buffer = ""

    if wrong_attempts >= MAX_ATTEMPTS:
        global cooldown_until

        cooldown_until = (
            time.monotonic() + LOCKOUT_SECONDS
        )

        wrong_attempts = 0

        prompt_mode = False

        show_message(
            "رمز اشتباه است!\n\n"
            "برای تلاش دوباره ۳۰ ثانیه صبر کنید."
        )

        root.after(LOCKOUT_SECONDS * 1000, show_lock)

    else:
        show_message(
            "رمز اشتباه است!\n\n"
            "دوباره تلاش کنید."
        )

        prompt_mode = False

        root.after(1000, restore_pin_screen)


def restore_pin_screen():
    global prompt_mode

    if locked:
        prompt_mode = True
        show_pin_screen()


def handle_pin_key(name):
    global pin_buffer

    if not prompt_mode:
        return

    if name.isdigit() and len(name) == 1:
        if len(pin_buffer) < 4:
            pin_buffer += name

        show_pin_screen()

    elif name == "backspace":
        pin_buffer = pin_buffer[:-1]
        show_pin_screen()

    elif name == "enter":
        verify_parent_pin()

    elif name == "esc":
        cancel_parent_login()


# =================================
# پردازش صف رویدادها
# =================================

def process_events():
    try:
        while True:
            event, value = events.get_nowait()

            if event == "lock":
                activate_lock()

            elif event == "prompt":
                begin_parent_login()

            elif event == "input":
                handle_pin_key(value)

    except queue.Empty:
        pass

    root.after(30, process_events)


# =================================
# شروع برنامه
# =================================

def main():
    try:
        if not setup_password():
            root.destroy()
            return

        try:
            setup_startup()
        except Exception as error:
            messagebox.showwarning(
                "Startup",
                "ثبت اجرای خودکار ناموفق بود:\n"
                + str(error),
                parent=root
            )

        process_events()

        start_normal_listener()

        # قفل خودکار پس از ورود به ویندوز
        root.after(1500, activate_lock)

        root.mainloop()

    finally:
        stop_listeners()

        if mutex_handle:
            kernel32.CloseHandle(mutex_handle)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        try:
            messagebox.showerror(
                "Child Lock Error",
                str(error)
            )
        except Exception:
            pass
