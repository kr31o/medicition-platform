"""notification-service: الـ API.

    python main.py api       الـ API على منفذ الخدمة (NOTIFICATION_SERVICE_PORT في .env)

لا عامل لها: لا تنشر أحداثًا، والأحداث التي تهمها تصلها على POST /internal/v1/events من عمال
الخدمات الأخرى، فتنشئ الإشعارات. scripts/dev.py يشغّلها، فلا حاجة لتشغيلها باليد.
"""

from __future__ import annotations

import sys

from medplat.config import env_str, service_port


def api() -> None:
    from app import create_app

    create_app().run(
        host=env_str("NOTIFICATION_SERVICE_HOST", "127.0.0.1"),
        port=service_port("notification"),
        threaded=True,
        use_reloader=False,
    )


if __name__ == "__main__":
    {"api": api}[sys.argv[1] if len(sys.argv) > 1 else "api"]()
