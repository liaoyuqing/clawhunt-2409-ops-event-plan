"""把应用的 OpenAPI 文档导出为 openapi.json（供前端与联调方直接取用）。"""

from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("IAM_JWT_SECRET", secrets.token_urlsafe(36))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def main() -> int:
    settings = Settings(database_url="sqlite+pysqlite:///:memory:")
    app = create_app(settings)
    target = ROOT / "openapi.json"
    text = json.dumps(app.openapi(), ensure_ascii=False, indent=2)
    target.write_text(text + "\n", encoding="utf-8")
    print(f"openapi.json: {target.stat().st_size} bytes, {len(app.openapi()['paths'])} paths")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
