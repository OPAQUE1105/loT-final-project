"""測試共用工具：把暫存資料庫放在工作區內，避免系統暫存目錄的權限限制。"""

from pathlib import Path
import tempfile


PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_TMP_ROOT = PROJECT_ROOT / ".test-tmp"


def temporary_directory() -> tempfile.TemporaryDirectory:
    TEST_TMP_ROOT.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=TEST_TMP_ROOT)
