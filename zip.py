import os
import json
import hashlib
import logging
import ctypes
import msvcrt
import pyzipper

from datetime import datetime


# =====================================================
# تنظیمات اصلی
# =====================================================

# رمز ثابت برنامه؛ آن را به رمز دلخواه خود تغییر دهید.
# توجه: هر کسی که به فایل پایتون دسترسی داشته باشد می‌تواند این رمز را ببیند.
PASSWORD = b"MyFixedPassword_2026"

# درایوهایی که نباید اسکن شوند.
EXCLUDED_DRIVES = {"C:\\"}

# فایل‌های ZIP و فایل‌های موقت ZIP دوباره پردازش نمی‌شوند.
EXCLUDED_EXTENSIONS = (".zip", ".zip.tmp")

# محل ذخیره گزارش و وضعیت بکاپ
APP_DATA = os.environ.get(
    "LOCALAPPDATA",
    os.path.expanduser("~")
)

STATE_DIR = os.path.join(APP_DATA, "EncryptedBackup")
STATE_FILE = os.path.join(STATE_DIR, "backup_state.json")
LOG_FILE = os.path.join(STATE_DIR, "backup.log")
LOCK_FILE = os.path.join(STATE_DIR, "backup.lock")

# اندازه قطعه برای محاسبه SHA256
CHUNK_SIZE = 4 * 1024 * 1024  # چهار مگابایت

# برای سرعت بیشتر False است؛ در صورت True شدن، پس از ساخت هر ZIP
# تمام محتوای آرشیو یک بار دیگر خوانده و صحت رمزگذاری بررسی می‌شود.
# این کار اطمینان بیشتری می‌دهد اما زمان و I/O را افزایش می‌دهد.
VERIFY_ARCHIVE_AFTER_WRITE = False


# =====================================================
# آماده‌سازی گزارش‌گیری
# =====================================================

os.makedirs(STATE_DIR, exist_ok=True)

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    encoding="utf-8"
)

logger = logging.getLogger(__name__)


# =====================================================
# جلوگیری از اجرای هم‌زمان چند نسخه برنامه
# =====================================================

class BackupLock:

    def __init__(self, path):
        self.path = path
        self.file = None

    def acquire(self):
        self.file = open(self.path, "a+b")

        self.file.seek(0, os.SEEK_END)

        if self.file.tell() == 0:
            self.file.write(b"0")
            self.file.flush()

        self.file.seek(0)

        try:
            msvcrt.locking(
                self.file.fileno(),
                msvcrt.LK_NBLCK,
                1
            )
            return True

        except OSError:
            self.file.close()
            self.file = None
            return False

    def release(self):
        if self.file:
            try:
                self.file.seek(0)
                msvcrt.locking(
                    self.file.fileno(),
                    msvcrt.LK_UNLCK,
                    1
                )
            except OSError:
                pass

            self.file.close()
            self.file = None


# =====================================================
# شناسایی تمام درایوهای ویندوز
# =====================================================

def get_all_drives():

    drives = []
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()

    for i in range(26):
        if not (bitmask & (1 << i)):
            continue

        drive = chr(ord("A") + i) + ":\\"

        if drive in EXCLUDED_DRIVES:
            # درایو C اسکن نمی‌شود؛ فقط Documents کاربر بررسی می‌شود.
            if drive == "C:\\":
                documents = os.path.join(
                    os.path.expanduser("~"),
                    "Documents"
                )

                if os.path.isdir(documents):
                    drives.append(documents)

            continue

        if os.path.isdir(drive):
            drives.append(drive)

    return drives


# =====================================================
# محاسبه SHA256 فایل
# =====================================================

def calculate_sha256(file_path):

    sha256 = hashlib.sha256()

    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)

            if not chunk:
                break

            sha256.update(chunk)

    return sha256.hexdigest()


# =====================================================
# ذخیره امن وضعیت بکاپ
# =====================================================

def save_state(state):

    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(
            state,
            f,
            ensure_ascii=False,
            indent=2
        )

        f.flush()
        os.fsync(f.fileno())

    os.replace(temp_file, STATE_FILE)


# =====================================================
# خواندن وضعیت بکاپ
# =====================================================

def load_state():

    if not os.path.exists(STATE_FILE):
        return {"completed": {}}

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)

        if not isinstance(state, dict):
            raise ValueError("ساختار فایل وضعیت نامعتبر است.")

        if not isinstance(state.get("completed"), dict):
            raise ValueError("بخش completed در فایل وضعیت نامعتبر است.")

        return state

    except Exception as e:
        logger.exception(
            "خواندن فایل وضعیت بکاپ ناموفق بود: %s",
            e
        )

        # برای جلوگیری از بکاپ مجدد ناخواسته،
        # فایل وضعیت خراب را خودکار بازنویسی نمی‌کنیم.
        raise RuntimeError(
            "فایل وضعیت بکاپ خراب یا غیرقابل‌خواندن است. "
            "برنامه برای جلوگیری از پردازش مجدد متوقف شد."
        ) from e


# =====================================================
# بررسی اینکه مسیر داخل پوشه وضعیت است یا خیر
# =====================================================

def is_inside_state_dir(path):

    try:
        path = os.path.normcase(os.path.abspath(path))
        state_dir = os.path.normcase(os.path.abspath(STATE_DIR))

        return os.path.commonpath(
            [path, state_dir]
        ) == state_dir

    except ValueError:
        return False


# =====================================================
# پیمایش تمام فایل‌های درایوها
# =====================================================

def collect_files():

    def walk_error(error):
        logger.warning("خطا هنگام پیمایش مسیر: %s", error)

    for drive in get_all_drives():

        logger.info("شروع اسکن مسیر %s", drive)

        for root, dirs, files in os.walk(
            drive,
            topdown=True,
            followlinks=False,
            onerror=walk_error
        ):

            # حذف پوشه‌های لینک‌شده و پوشه وضعیت برنامه
            dirs[:] = [
                d for d in dirs
                if not os.path.islink(os.path.join(root, d))
                and not is_inside_state_dir(os.path.join(root, d))
            ]

            for filename in files:

                file_path = os.path.join(root, filename)

                if is_inside_state_dir(file_path):
                    continue

                if os.path.islink(file_path):
                    continue

                if filename.lower().endswith(EXCLUDED_EXTENSIONS):
                    continue

                if os.path.isfile(file_path):
                    yield file_path


# =====================================================
# بررسی ساختار ZIP رمزگذاری‌شده
# =====================================================

def is_valid_archive(
    archive_path,
    expected_name=None,
    expected_size=None
):
    """
    بررسی سریع ساختار ZIP بدون خواندن تمام محتوای فایل.
    این بررسی سرعت بالاتری دارد، اما جایگزین تست کامل داده‌ها نیست.
    """

    if not os.path.isfile(archive_path):
        return False

    try:
        with pyzipper.AESZipFile(archive_path, "r") as archive:

            infos = archive.infolist()

            if len(infos) != 1:
                return False

            info = infos[0]

            if expected_name is not None and info.filename != expected_name:
                return False

            if expected_size is not None and info.file_size != expected_size:
                return False

            # ZIP_STORED یعنی داده بدون فشرده‌سازی ذخیره شده است.
            if info.compress_type != pyzipper.ZIP_STORED:
                return False

            # بیت اول flag_bits نشان‌دهنده رمزگذاری بودن عضو ZIP است.
            if not (info.flag_bits & 0x1):
                return False

            return True

    except Exception:
        return False


def fully_verify_archive(archive_path):
    """بررسی کامل محتوای ZIP و صحت رمز عبور؛ کندتر از بررسی ساختاری است."""

    try:
        with pyzipper.AESZipFile(archive_path, "r") as archive:
            archive.pwd = PASSWORD
            return archive.testzip() is None
    except Exception:
        return False


# =====================================================
# بررسی اینکه فایل قبلاً بکاپ شده است یا خیر
# =====================================================

def already_completed(file_path, file_hash, state):

    key = os.path.normcase(os.path.abspath(file_path))
    record = state["completed"].get(key)

    if not isinstance(record, dict):
        return False

    archive_path = file_path + ".zip"

    if not os.path.isfile(archive_path):
        return False

    try:
        archive_size = os.path.getsize(archive_path)
        current_size = os.path.getsize(file_path)

        if archive_size != record.get("archive_size"):
            return False

        if current_size != record.get("size"):
            return False

        if file_hash != record.get("sha256"):
            return False

        # بررسی سریع ساختار آرشیو؛ بدون خواندن دوباره تمام داده‌ها
        if not is_valid_archive(
            archive_path,
            expected_name=os.path.basename(file_path),
            expected_size=current_size
        ):
            return False

        return True

    except OSError:
        return False


# =====================================================
# ساخت ZIP رمزگذاری‌شده AES-256 بدون فشرده‌سازی
# =====================================================

def create_archive(file_path, original_hash):

    archive_path = file_path + ".zip"
    temp_archive = archive_path + ".tmp"

    try:
        before = os.stat(file_path, follow_symlinks=False)

        # ساخت ZIP با ذخیره‌سازی مستقیم؛ بدون DEFLATE
        with pyzipper.AESZipFile(
            temp_archive,
            "w",
            compression=pyzipper.ZIP_STORED
        ) as archive:

            archive.setpassword(PASSWORD)

            archive.setencryption(
                pyzipper.WZ_AES,
                nbits=256
            )

            archive.write(
                file_path,
                arcname=os.path.basename(file_path),
                compress_type=pyzipper.ZIP_STORED
            )

        # بررسی اینکه فایل اصلی در طول بکاپ تغییر نکرده باشد
        after = os.stat(file_path, follow_symlinks=False)
        after_hash = calculate_sha256(file_path)

        if (
            before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or original_hash != after_hash
        ):

            logger.warning(
                "فایل هنگام بکاپ تغییر کرده است؛ در اجرای بعدی دوباره بررسی می‌شود: %s",
                file_path
            )

            if os.path.exists(temp_archive):
                os.remove(temp_archive)

            return None

        # بررسی سریع ساختار ZIP موقت
        if not is_valid_archive(
            temp_archive,
            expected_name=os.path.basename(file_path),
            expected_size=after.st_size
        ):
            raise RuntimeError("ساختار ZIP ساخته‌شده معتبر نیست.")

        # در صورت فعال بودن، تمام محتوای آرشیو نیز خوانده و تست می‌شود.
        if VERIFY_ARCHIVE_AFTER_WRITE:
            if not fully_verify_archive(temp_archive):
                raise RuntimeError("بررسی کامل ZIP ساخته‌شده ناموفق بود.")

        # جایگزینی اتمیک آرشیو قبلی
        os.replace(temp_archive, archive_path)

        archive_size = os.path.getsize(archive_path)

        return {
            "sha256": original_hash,
            "size": after.st_size,
            "mtime_ns": after.st_mtime_ns,
            "archive_size": archive_size,
            "backup_time": datetime.now().isoformat(),
            "encryption": "AES-256",
            "compression": "ZIP_STORED"
        }

    except Exception:
        logger.exception(
            "خطا در ساخت بکاپ فایل: %s",
            file_path
        )

        if os.path.exists(temp_archive):
            try:
                os.remove(temp_archive)
            except OSError:
                pass

        return None


# =====================================================
# اجرای اصلی بکاپ
# =====================================================

def run_backup():

    lock = BackupLock(LOCK_FILE)

    if not lock.acquire():
        logger.info("یک نمونه دیگر از برنامه در حال اجرا است.")
        return

    try:
        logger.info("========== شروع عملیات بکاپ ==========")

        state = load_state()

        total = 0
        skipped = 0
        successful = 0
        failed = 0

        for file_path in collect_files():

            total += 1

            try:
                if not os.path.isfile(file_path):
                    continue

                if os.path.islink(file_path):
                    continue

                # یک بار محاسبه هش برای تشخیص تغییر فایل
                file_hash = calculate_sha256(file_path)

                if already_completed(
                    file_path,
                    file_hash,
                    state
                ):
                    skipped += 1
                    continue

                logger.info("شروع بکاپ: %s", file_path)

                result = create_archive(file_path, file_hash)

                if result is None:
                    failed += 1
                    continue

                key = os.path.normcase(
                    os.path.abspath(file_path)
                )

                state["completed"][key] = result

                # پس از هر فایل، وضعیت ذخیره می‌شود
                save_state(state)

                successful += 1

                logger.info("بکاپ موفق: %s", file_path)

            except Exception:
                failed += 1

                logger.exception(
                    "خطا در پردازش فایل: %s",
                    file_path
                )

        logger.info(
            "پایان بکاپ | بررسی‌شده: %s | جدید: %s | ردشده: %s | ناموفق: %s",
            total,
            successful,
            skipped,
            failed
        )

        logger.info("========== پایان عملیات بکاپ ==========")

    finally:
        lock.release()


# =====================================================
# اجرای مستقیم این فایل
# =====================================================

if __name__ == "__main__":
    run_backup()
