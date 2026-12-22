import os
import sys
import tempfile
from pathlib import Path

# данные тестов — во временный каталог, чтобы не трогатьрабочую data/
_TEST_DATA = tempfile.mkdtemp(prefix="normai_test_")
os.environ.setdefault("NORMAI_DATA", _TEST_DATA)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).parent / "fixtures"
