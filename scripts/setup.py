#!/usr/bin/env python3
"""تجهيز المشروع بأمر واحد [إضافة]: ملف الإعدادات، مفتاحا توقيع الدخول، والقواعد الست.

    python scripts/setup.py                  # كل التجهيز. آمن للتكرار: لا يمس بيانات قائمة
    python scripts/setup.py --reset          # يحذف القواعد الست ويعيد إنشاءها فارغة (يطلب كتابة RESET)

تغيير الإعدادات (يُكتب في .env ثم يُطبَّق على MySQL):

    python scripts/setup.py --port-base 5101         # منافذ الخدمات الست: 5101 … 5109، كل خدمة على رقمها
    python scripts/setup.py --db-password VALUE      # كلمة مرور واحدة لحسابات القواعد الست
    python scripts/setup.py --set KEY=VALUE          # أي قيمة في .env (يتكرر)
    python scripts/setup.py --env-only --set ...     # .env وحده، بلا MySQL (إعداد للواجهة مثلًا)

أدمن حقيقي (لا يُسجَّل الأدمن من الواجهة):

    python scripts/setup.py --admin admin@example.com     # يسأل عن كلمة المرور

الخطوات بالترتيب:
  1. `.env`: يُنشأ من `.env.example` بأسرار عشوائية، أو تُضاف إليه المفاتيح الجديدة فقط.
  2. مفتاحا JWT في services/auth-service/keys/ إن لم يوجدا.
  3. القواعد الست وحساب svc_* لكل خدمة، والجداول من `db/medplat_schema.sql`، والصلاحيات،
     ثم التحقق: عدد الجداول (33)، صفر FK يعبر قاعدتين، وصلاحيات كل حساب كما مُنحت فعلًا.
بعد تغيير المنافذ أو الإعدادات: python scripts/dev.py restart
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import argparse
import getpass
import os
import re
import secrets
import string
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from dotenv import dotenv_values

import pymysql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "platform"))


# ================================================================ الإعدادات (.env)

TEMPLATE = ROOT / ".env.example"
TARGET = ROOT / ".env"
LINE = re.compile(r"^([A-Z0-9_]+)=(.*)$")

# حروف آمنة في كلمات مرور MySQL وفي روابط الاتصال (بلا @ : / % #).
_ALPHABET = string.ascii_letters + string.digits + "-_"


def _secret(length: int) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def _value_for(key: str, template_value: str) -> str:
    if template_value != "CHANGE_ME":
        return template_value
    if key in {"INTERNAL_API_TOKEN", "RATE_LIMIT_PEPPER"}:
        return _secret(48)
    return _secret(24)


def _parse(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            match = LINE.match(line.strip())
            if match:
                values[match.group(1)] = match.group(2)
    return values


# مفاتيح نسخ سابقة لم يعد يقرؤها شيء: تُحذف من .env عند التحديث بدل أن تبقى مضلِّلة.
RETIRED_KEYS = {"RABBITMQ_URL"}

USAGE = "الاستعمال: python scripts/setup.py [--set KEY=VALUE ...] [--port-base N] [--db-password VALUE]"


def _template_keys() -> list[str]:
    return [m.group(1) for m in map(LINE.match, TEMPLATE.read_text(encoding="utf-8").splitlines()) if m]


def _template_values() -> dict[str, str]:
    return {m.group(1): m.group(2) for m in map(LINE.match, TEMPLATE.read_text(encoding="utf-8").splitlines()) if m}


def _overrides(arguments: list[str]) -> dict[str, str]:
    """يقرأ --set KEY=VALUE (يتكرر) والاختصارين --port-base و --db-password. أي شيء آخر خطأ في الاستعمال."""
    values: dict[str, str] = {}
    index = 0
    while index < len(arguments):
        option = arguments[index]
        if option not in {"--set", "--port-base", "--db-password"} or index + 1 >= len(arguments):
            raise SystemExit(USAGE)
        argument = arguments[index + 1]
        if option == "--set":
            match = LINE.match(argument)
            if not match:
                raise SystemExit(f"صيغة غير صالحة: {argument} — المطلوب KEY=VALUE بأحرف كبيرة.")
            values[match.group(1)] = match.group(2)
        elif option == "--port-base":
            # كل خدمة على بُعدها في القالب: auth على N، و pharmacy على N+2، … و notification على N+8.
            ports = {key: int(value) for key, value in _template_values().items() if key.endswith("_SERVICE_PORT")}
            first, span = min(ports.values()), max(ports.values()) - min(ports.values())
            if not argument.isdigit() or not 1024 <= int(argument) <= 65535 - span:
                raise SystemExit(f"منفذ غير صالح: {argument} — المطلوب رقم بين 1024 و {65535 - span}.")
            values.update({key: str(int(argument) + port - first) for key, port in ports.items()})
        else:
            if not argument or any(character not in _ALPHABET for character in argument):
                raise SystemExit("كلمة مرور غير صالحة: المسموح أحرف لاتينية وأرقام و - و _ فقط (بلا مسافات ولا رموز).")
            values.update({key: argument for key in _template_keys() if key.endswith("_DB_PASSWORD")})
            if len(argument) < 12:
                print("تنبيه: كلمة مرور قصيرة لحسابات القواعد — مقبولة لتشغيل محلي على جهازك فقط.")
        index += 2
    return values


def write_env(overrides: dict[str, str]) -> int:
    if not TEMPLATE.exists():
        print(".env.example غير موجود.")
        return 1

    existing = {**_parse(TARGET), **overrides}
    output: list[str] = []
    added: list[str] = []

    for line in TEMPLATE.read_text(encoding="utf-8").splitlines():
        match = LINE.match(line.strip())
        if not match:
            output.append(line)
            continue
        key, template_value = match.groups()
        if key in existing and existing[key] != "CHANGE_ME":
            output.append(f"{key}={existing[key]}")
        else:
            output.append(f"{key}={_value_for(key, template_value)}")
            added.append(key)

    template_keys = set(_template_keys())
    extra = [key for key in existing if key not in template_keys and key not in RETIRED_KEYS]
    if extra:
        output += ["", "# ---------------------------------------------------------------------",
                   "# مفاتيح ليست في القالب (إعدادات اختيارية أو من نسخة سابقة) — يحفظها setup.py كما هي", "# ---------------------------------------------------------------------"]
        output += [f"{key}={existing[key]}" for key in extra]

    TARGET.write_text("\n".join(output) + "\n", encoding="utf-8")
    for key, value in overrides.items():
        print(f"  = {key}={value}")
    if existing:
        print(f"تم تحديث .env — مفاتيح جديدة: {len(added)}")
        for key in added:
            print(f"  + {key}")
    else:
        print(f"تم إنشاء .env بـ {len(added)} قيمة، وكل الأسرار عشوائية.")
    print("لا ترفع .env إلى Git ولا تشاركه.")
    return 0


# ================================================================ مفتاحا توقيع الدخول (JWT)

KEY_DIR = ROOT / "services" / "auth-service" / "keys"
PRIVATE_KEY_PATH = KEY_DIR / "private_key.pem"
PUBLIC_KEY_PATH = KEY_DIR / "public_key.pem"


def ensure_jwt_keys() -> None:
    """مفتاحا توقيع رموز الدخول (RS256). موجودان = لا شيء (مفتاح جديد يُبطل كل جلسة قائمة)."""
    if PRIVATE_KEY_PATH.exists() and PUBLIC_KEY_PATH.exists():
        print("مفتاحا توقيع الدخول (JWT) موجودان.")
        return
    if PRIVATE_KEY_PATH.exists() or PUBLIC_KEY_PATH.exists():
        raise SystemExit(f"أحد مفتاحي JWT ناقص في {KEY_DIR}. احذف الموجود منهما ثم أعد الأمر ليُنشأ الاثنان معًا.")

    KEY_DIR.mkdir(parents=True, exist_ok=True)

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    PRIVATE_KEY_PATH.write_bytes(private_pem)
    PUBLIC_KEY_PATH.write_bytes(public_pem)

    # Best-effort owner-only permission on POSIX systems.
    try:
        os.chmod(PRIVATE_KEY_PATH, 0o600)
        os.chmod(PUBLIC_KEY_PATH, 0o644)
    except OSError:
        pass

    print(f"أُنشئ مفتاحا توقيع الدخول (JWT RSA-2048) في {KEY_DIR}")


# ================================================================ القواعد والحسابات والصلاحيات


SERVICES: list[tuple[str, int]] = [
    # (البادئة في .env، عدد الجداول المتوقع)
    ("AUTH", 5),  # ومعها ملفات المرضى (دُمجت patient فيها)
    ("PHARMACY", 7),  # ومعها المخزون (دُمجت inventory فيها)
    ("MEDICATION", 5),  # ومعها مخزون الإدارة [قرار المستخدم]
    ("ORDER", 8),
    ("HEALTH", 8),
    ("NOTIFICATION", 2),
]

# قواعد نسخ أقدم من المشروع: patient و inventory دُمجتا، و ai حُذفت. --reset يحذفها مع حساباتها.
LEGACY_DATABASES = ("patient_db", "inventory_db", "ai_db")
LEGACY_USERS = ("svc_patient", "svc_inventory", "svc_ai")

# جداول تاريخية: التطبيق يضيف إليها ويقرأ منها فقط. BR-026 و FR-INV-10
# تقولان "لا يُمحى التاريخ"؛ هنا MySQL نفسها ترفض UPDATE و
# DELETE، فلا يستطيع خطأ برمجي ولا هجوم على الخدمة أن يعيد كتابة الماضي.
APPEND_ONLY_TABLES = {
    "PHARMACY": {"pharmacy_status_history", "stock_movements"},
    # [قرار المستخدم] الرسائل لا تُعدَّل ولا تُحذف.
    "ORDER": {"order_status_history", "messages"},
    "HEALTH": {"patient_medication_acquisitions"},
    # [قرار المستخدم] حركات مخزون الإدارة.
    "MEDICATION": {"stock_movements"},
}
HOSTS = ("localhost", "127.0.0.1")

# ترقية في المكان: أعمدة أضافتها نسخة أحدث تُضاف إلى قاعدة موجودة بلا مسح بياناتها.
# (البادئة، الجدول، عمود يدل على أن الترقية طُبّقت، العبارة، ما يُطبع)
UPGRADES = [
    (
        "PHARMACY",
        "pharmacies",
        "opens_at",
        "ALTER TABLE `pharmacies`"
        " ADD COLUMN `opens_at` time DEFAULT NULL AFTER `longitude`,"
        " ADD COLUMN `closes_at` time DEFAULT NULL AFTER `opens_at`,"
        " ADD COLUMN `open_24h` tinyint(1) NOT NULL DEFAULT '0' AFTER `closes_at`,"
        " ADD COLUMN `closed_days` tinyint unsigned NOT NULL DEFAULT '0' AFTER `open_24h`,"
        " ADD CONSTRAINT `chk_pharmacies_closed_days` CHECK (`closed_days` < 127),"
        " ADD CONSTRAINT `chk_pharmacies_hours` CHECK ((`open_24h` = 1 AND `opens_at` IS NULL AND `closes_at` IS NULL)"
        " OR (`open_24h` = 0 AND ((`opens_at` IS NULL AND `closes_at` IS NULL)"
        " OR (`opens_at` IS NOT NULL AND `closes_at` IS NOT NULL AND `opens_at` <> `closes_at`))))",
        "أُضيف دوام الصيدليات (أوقات الفتح والإغلاق)",
    ),
    (
        "MEDICATION",
        "medications",
        "stock_quantity",
        "ALTER TABLE `medications`"
        " ADD COLUMN `stock_quantity` int unsigned NOT NULL DEFAULT '5000' AFTER `is_active`,"
        " ADD COLUMN `low_stock_threshold` int unsigned NOT NULL DEFAULT '500' AFTER `stock_quantity`",
        "أُضيف مخزون الإدارة: 5000 علبة لكل دواء، والتنبيه عند 500",
    ),
]


def _tables_ar(n: int) -> str:
    """العدد بعد حرف جر: على جدول واحد، جدولين، 3 جداول، 11 جدولًا."""
    if n == 1:
        return "جدول واحد"
    if n == 2:
        return "جدولين"
    return f"{n} جداول" if 3 <= n % 100 <= 10 else f"{n} جدولًا"


SCHEMA_FILE = ROOT / "db" / "medplat_schema.sql"


def _load_schema() -> dict[str, dict[str, tuple[str, list[str]]]]:
    """ملف SQL → {القاعدة: {الجدول: (عبارة CREATE TABLE، أعمدته)}}.

    الملف مكتوب بصيغة `SHOW CREATE TABLE`: كل عبارة تنتهي بـ `;` في آخر سطر،
    وكل عمود في سطر يبدأ بمسافتين ثم اسمه بين علامتي `.
    """
    if not SCHEMA_FILE.exists():
        sys.exit(f"ملف المخطط غير موجود: {SCHEMA_FILE}")
    schema: dict[str, dict[str, tuple[str, list[str]]]] = {}
    database: str | None = None
    statement: list[str] = []
    for line in SCHEMA_FILE.read_text(encoding="utf-8").splitlines():
        if not statement and (not line.strip() or line.startswith("--")):
            continue
        statement.append(line)
        if not line.rstrip().endswith(";"):
            continue
        text = "\n".join(statement).rstrip().rstrip(";")
        statement = []
        use = re.match(r"USE `(\w+)`$", text)
        if use:
            database = use.group(1)
            schema.setdefault(database, {})
            continue
        create = re.match(r"CREATE TABLE `(\w+)` \(", text)
        if create and database:
            columns = re.findall(r"^  `(\w+)` ", text, flags=re.MULTILINE)
            schema[database][create.group(1)] = (text, columns)
    return schema


def _env() -> dict[str, str]:
    path = ROOT / ".env"
    if not path.exists():
        sys.exit(".env غير موجود. نفّذ: python scripts/setup.py")
    values = {k: v for k, v in dotenv_values(path).items() if v is not None}
    values.update({k: v for k, v in os.environ.items() if k.startswith("MYSQL_")})
    return values


def _quote(identifier: str) -> str:
    if not identifier.replace("_", "").isalnum():
        raise SystemExit(f"اسم غير آمن: {identifier}")
    return f"`{identifier}`"


def _create_user(cursor, user: str, password: str) -> None:
    for host in HOSTS:
        cursor.execute("CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (user, host, password))
        # إن وُجد الحساب سابقًا نضمن أن كلمة مروره تطابق .env الحالي.
        cursor.execute("ALTER USER %s@%s IDENTIFIED BY %s", (user, host, password))


def _grant(cursor, privileges: str, target: str, user: str) -> None:
    for host in HOSTS:
        cursor.execute(f"GRANT {privileges} ON {target} TO %s@%s", (user, host))


def _revoke_all(cursor, user: str) -> None:
    for host in HOSTS:
        cursor.execute("REVOKE ALL PRIVILEGES, GRANT OPTION FROM %s@%s", (user, host))


def _account(env: dict[str, str], prefix: str) -> tuple[str, str, str]:
    """(القاعدة، الحساب، كلمة المرور) لخدمة. الاسمان ثابتان (<الخدمة>_db و svc_<الخدمة>) ما لم يُغيَّرا في .env."""
    name = env.get(f"{prefix}_DB_NAME") or f"{prefix.lower()}_db"
    user = env.get(f"{prefix}_DB_USER") or f"svc_{prefix.lower()}"
    if user == "root":
        sys.exit(f"{prefix}_DB_USER لا يجوز أن يكون root (BR-028).")
    password = env.get(f"{prefix}_DB_PASSWORD") or ""
    if not password:
        sys.exit(f"{prefix}_DB_PASSWORD فارغ في .env. نفّذ: python scripts/setup.py")
    return name, user, password


def _selected_services(only: str | None) -> list[tuple[str, int]]:
    if not only:
        return SERVICES
    wanted = {name.strip().upper() for name in only.split(",") if name.strip()}
    unknown = wanted - {prefix for prefix, _ in SERVICES}
    if unknown:
        sys.exit(f"خدمات غير معروفة: {', '.join(sorted(unknown))}")
    return [entry for entry in SERVICES if entry[0] in wanted]


def _connect(env: dict[str, str], args: argparse.Namespace):
    """اتصال بحساب root (للتجهيز فقط). يرجع (الاتصال، اسم الحساب)، أو None مع سبب مطبوع."""
    admin_user = env.get("MYSQL_ADMIN_USER", "root")
    admin_password = env.get("MYSQL_ADMIN_PASSWORD")
    if not admin_password:
        # فارغ أو غائب: نسأل (Enter وحده = بلا كلمة مرور). بلا طرفية (تشغيل آلي) لا يوجد
        # من يجيب، فنحاول بلا كلمة مرور بدل الانهيار.
        admin_password = getpass.getpass(f"كلمة مرور MySQL للحساب الإداري {admin_user}: ") if sys.stdin.isatty() else ""

    if args.reset and not args.yes:
        answer = input("سيُحذف كل شيء في القواعد الست. اكتب RESET للمتابعة: ")
        if answer.strip() != "RESET":
            print("أُلغي.")
            return None

    host = env.get("MYSQL_ADMIN_HOST", "127.0.0.1")
    port = int(env.get("MYSQL_ADMIN_PORT", "3306"))
    try:
        connection = pymysql.connect(
            host=host, port=port, user=admin_user, password=admin_password, charset="utf8mb4", autocommit=True
        )
    except pymysql.err.OperationalError as exc:
        if exc.args and exc.args[0] == 1045:
            print(f"رُفض الدخول لـ {admin_user}: كلمة المرور خاطئة.")
        else:
            print(f"تعذّر الاتصال بـ MySQL على {host}:{port}. هل خدمة MySQL تعمل؟")
            print(f"  التفاصيل: {exc}")
        return None
    return connection, admin_user


def _drop_legacy(cursor) -> None:
    """قواعد وحسابات خدمات لم تعد في المشروع (من تثبيت أقدم على الجهاز نفسه)."""
    cursor.execute(
        f"SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME IN ({','.join(['%s'] * len(LEGACY_DATABASES))})",
        LEGACY_DATABASES,
    )
    dropped = [row[0] for row in cursor.fetchall()]
    for db in dropped:
        cursor.execute(f"DROP DATABASE IF EXISTS {_quote(db)}")
    for user in LEGACY_USERS:
        for host in HOSTS:
            cursor.execute("DROP USER IF EXISTS %s@%s", (user, host))
    if dropped:
        print(f"  حُذفت قواعد نسخة سابقة: {'، '.join(dropped)}")


def _create_databases(cursor, env: dict[str, str], selected, reset: bool) -> None:
    print("\n[1] القواعد والحسابات")
    if reset:
        _drop_legacy(cursor)
    for prefix, _ in selected:
        db, user, password = _account(env, prefix)
        if reset:
            cursor.execute(f"DROP DATABASE IF EXISTS {_quote(db)}")
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS {_quote(db)} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        _create_user(cursor, user, password)
        print(f"  {db:<18} ← {user}")


def _schema_differences(existing: dict[str, list[str]], wanted: dict[str, tuple[str, list[str]]]) -> list[str]:
    """ما في القاعدة يجب أن يكون من المخطط حرفيًا: جدول غريب أو أعمدة مختلفة = قاعدة من نسخة أخرى."""
    differences = [f"جدول ليس من المخطط: {table}" for table in sorted(set(existing) - set(wanted))]
    for table in sorted(set(existing) & set(wanted)):
        have, want = existing[table], wanted[table][1]
        if have == want:
            continue
        extra, missing = sorted(set(have) - set(want)), sorted(set(want) - set(have))
        parts = [f"أعمدة زائدة {extra}" if extra else "", f"أعمدة ناقصة {missing}" if missing else ""]
        differences.append(f"{table}: " + ("؛ ".join(filter(None, parts)) or "ترتيب الأعمدة مختلف"))
    return differences


def _report_drift(db: str, differences: list[str], admin_user: str) -> None:
    detail = ROOT / "var" / "log" / f"schema_drift_{db}.txt"
    detail.parent.mkdir(parents=True, exist_ok=True)
    detail.write_text("\n".join(differences) + "\n", encoding="utf-8")
    print(f"  {db}: جداولها لا تطابق هذه النسخة من المشروع")
    print(
        "\n"
        f"  القاعدة {db} موجودة مسبقًا بجداول من نسخة أخرى من المشروع ({differences[0]}).\n"
        "  إن لم تكن بياناتها مهمة، أعد إنشاء القواعد الست من الصفر (يمسح كل ما فيها):\n\n"
        "      python scripts/setup.py --reset\n\n"
        "  للاحتفاظ بنسخة منها أولًا:\n"
        f"      mysqldump -u {admin_user} -p --databases {db} > {db}_backup.sql\n\n"
        f"  الفروق كاملة في: {detail}"
    )


def _create_tables(cursor, env: dict[str, str], selected, admin_user: str) -> bool:
    """الجداول الناقصة من ملف المخطط؛ والموجودة تُقارن به ولا تُمس."""
    print(f"\n[2] الجداول (من {SCHEMA_FILE.relative_to(ROOT).as_posix()})")
    schema = _load_schema()
    for prefix, _ in selected:
        db = _account(env, prefix)[0]
        wanted = schema.get(f"{prefix.lower()}_db", {})
        if not wanted:
            print(f"  {db}: لا قسم له في ملف المخطط")
            return False
        existing = _columns(cursor, db)
        upgrades = [u for u in UPGRADES if u[0] == prefix and u[1] in existing and u[2] not in existing[u[1]]]
        for _, _, _, statement, label in upgrades:
            cursor.execute(f"USE {_quote(db)}")
            cursor.execute(statement)
            print(f"  {db:<18} {label}")
        if upgrades:
            existing = _columns(cursor, db)

        differences = _schema_differences(existing, wanted)
        if differences:
            _report_drift(db, differences, admin_user)
            return False

        missing_tables = [table for table in wanted if table not in existing]
        if missing_tables:
            cursor.execute(f"USE {_quote(db)}")
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")  # الترتيب في الملف: الأب قبل الابن، وهذا احتياط
            try:
                for table in missing_tables:
                    cursor.execute(wanted[table][0])
            finally:
                cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        created = f"أُنشئ {_tables_ar(len(missing_tables))}" if missing_tables else "موجودة ومطابقة للمخطط"
        print(f"  {db:<18} {created}")
    return True


def _columns(cursor, db: str) -> dict[str, list[str]]:
    cursor.execute(
        "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s "
        "ORDER BY TABLE_NAME, ORDINAL_POSITION",
        (db,),
    )
    existing: dict[str, list[str]] = {}
    for table, column in cursor.fetchall():
        existing.setdefault(table, []).append(column)
    return existing


def _tables_of(cursor, db: str) -> list[str]:
    cursor.execute(
        "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'",
        (db,),
    )
    return sorted(row[0] for row in cursor.fetchall())


def _grant_privileges(cursor, env: dict[str, str], selected) -> None:
    print("\n[3] صلاحيات التشغيل")
    for prefix, _ in selected:
        db, user, _ = _account(env, prefix)
        _revoke_all(cursor, user)
        tables = _tables_of(cursor, db)
        append_only = APPEND_ONLY_TABLES.get(prefix, set())
        for table in tables:
            privileges = "SELECT, INSERT" if table in append_only else "SELECT, INSERT, UPDATE, DELETE"
            _grant(cursor, privileges, f"{_quote(db)}.{_quote(table)}", user)
        note = f"؛ إضافة فقط: {', '.join(sorted(append_only))}" if append_only else ""
        print(f"  {user:<18} DML على {_tables_ar(len(tables))}{note}")


def _privilege_problems(cursor, db: str, user: str, append_only: set[str]) -> list[str]:
    """الصلاحيات كما مُنحت فعلًا، لا كما نظن: لا صلاحية عامة ولا على قاعدة كاملة، ولا جدول
    خارج قاعدة الخدمة، والجداول التاريخية SELECT و INSERT فقط."""
    problems: list[str] = []
    for host in HOSTS:
        grantee = f"'{user}'@'{host}'"
        cursor.execute("SELECT PRIVILEGE_TYPE FROM information_schema.USER_PRIVILEGES WHERE GRANTEE = %s", (grantee,))
        problems += [f"عامة: {row[0]}" for row in cursor.fetchall() if row[0] != "USAGE"]
        cursor.execute("SELECT TABLE_SCHEMA, PRIVILEGE_TYPE FROM information_schema.SCHEMA_PRIVILEGES WHERE GRANTEE = %s", (grantee,))
        problems += [f"قاعدة كاملة: {row[0]} {row[1]}" for row in cursor.fetchall()]
        cursor.execute(
            "SELECT TABLE_SCHEMA, TABLE_NAME, PRIVILEGE_TYPE FROM information_schema.TABLE_PRIVILEGES WHERE GRANTEE = %s",
            (grantee,),
        )
        granted: dict[str, set[str]] = {}
        for schema, table, privilege in cursor.fetchall():
            if schema != db:
                problems.append(f"خارج قاعدته: {schema}.{table}")
            granted.setdefault(table, set()).add(privilege)
        for table in _tables_of(cursor, db):
            expected = {"SELECT", "INSERT"} if table in append_only else {"SELECT", "INSERT", "UPDATE", "DELETE"}
            if granted.get(table, set()) != expected:
                problems.append(f"{table}: {sorted(granted.get(table, set()))} بدل {sorted(expected)}")
    return sorted(set(problems))


def _verify(cursor, env: dict[str, str], selected) -> bool:
    """عدد الجداول، صلاحيات كل حساب، وصفر مفتاح أجنبي يعبر قاعدتين."""
    print("\n[4] التحقق")
    failures = total = 0
    for prefix, expected in selected:
        db = _account(env, prefix)[0]
        count = len(_tables_of(cursor, db))
        total += count
        failures += count != expected
        print(f"  {'✓' if count == expected else '✗'} {db:<18} {count} / {expected}")

    for prefix, _ in selected:
        db, user, _ = _account(env, prefix)
        append_only = APPEND_ONLY_TABLES.get(prefix, set())
        problems = _privilege_problems(cursor, db, user, append_only)
        failures += bool(problems)
        note = f"، والتاريخية إضافة فقط ({len(append_only)})" if append_only else ""
        print(f"  {'✓' if not problems else '✗'} {user:<18} DML على جداول {db} وحدها، بلا DDL{note}")
        for problem in problems:
            print(f"      ✗ {problem}")

    names = [_account(env, prefix)[0] for prefix, _ in selected]
    cursor.execute(
        "SELECT TABLE_SCHEMA, TABLE_NAME, CONSTRAINT_NAME, REFERENCED_TABLE_SCHEMA "
        "FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE REFERENCED_TABLE_SCHEMA IS NOT NULL AND REFERENCED_TABLE_SCHEMA <> TABLE_SCHEMA "
        f"AND TABLE_SCHEMA IN ({','.join(['%s'] * len(names))})",
        names,
    )
    cross = cursor.fetchall()

    expected_total = sum(expected for _, expected in selected)
    print(f"\n  الإجمالي: {total} / {expected_total}")
    print(f"  cross-database foreign keys: {len(cross)}")
    for row in cross:
        print(f"    ✗ {row[0]}.{row[1]}.{row[2]} → {row[3]}")
    return not failures and total == expected_total and not cross


def setup_databases(args: argparse.Namespace) -> int:
    selected = _selected_services(args.only)
    env = _env()
    placeholders = sorted(key for key, value in env.items() if value == "CHANGE_ME")
    if placeholders:
        # .env منسوخ من القالب يدويًا: كانت الحسابات كلها ستُنشأ بكلمة المرور CHANGE_ME.
        sys.exit(
            "قيم ما زالت CHANGE_ME في .env: " + ", ".join(placeholders)
            + "\nشغّل: python scripts/setup.py (يولّد الأسرار ويحفظ ما سواها)."
        )
    connected = _connect(env, args)
    if connected is None:
        return 1
    connection, admin_user = connected

    with connection, connection.cursor() as cursor:
        cursor.execute("SELECT VERSION()")
        print(f"MySQL {cursor.fetchone()[0]}")
        _create_databases(cursor, env, selected, args.reset)
        if not _create_tables(cursor, env, selected, admin_user):
            return 1
        _grant_privileges(cursor, env, selected)
        if not _verify(cursor, env, selected):
            print("\nالتهيئة فيها ما يحتاج نظرًا.")
            return 1

    if args.reset:
        # بيانات العرض كانت في القواعد المحذوفة. علامة «زُرعت» تجعل seed.py يتخطى الزرع،
        # فتبقى المنصة بلا حسابات والمستخدم يظن أنها موجودة.
        (ROOT / "var" / "demo" / "seed.done").unlink(missing_ok=True)
        print("\nالقواعد الآن فارغة. بعد تشغيل الخدمات (python scripts/dev.py up) أعد:")
        print("  python scripts/seed.py")
    if selected is SERVICES:
        print(f"\nالقواعد الست جاهزة: {_tables_ar(sum(e for _, e in SERVICES))}، صفر FK يعبر قاعدتين، وحسابات تشغيل بلا DDL.")
    else:
        print(f"\nجاهز: {len(selected)} من القواعد الست، وعدد جداولها {sum(e for _, e in selected)}، صفر FK يعبر قاعدتين.")
    return 0


# ================================================================ أدمن حقيقي


def _admin_password(variable: str | None) -> str:
    """من متغير بيئة (للسكربتات، مثل seed.py)، وإلا يُسأل عنها مرتين."""
    if variable:
        password = os.getenv(variable) or ""
        if not password:
            raise SystemExit(f"Environment variable {variable} is empty.")
        return password
    password = getpass.getpass("Admin password: ")
    if password != getpass.getpass("Confirm admin password: "):
        raise SystemExit("Passwords do not match.")
    return password


def create_admin(args: argparse.Namespace) -> int:
    """حساب أدمن حقيقي (التسجيل الذاتي للأدمن ممنوع، BR-002). محليًا فقط، APP_ENV=local."""
    # كود auth-service نفسه (التحقق من البريد، Argon2id، الـ outbox) لا نسخة منه.
    sys.path.insert(0, str(ROOT / "services" / "auth-service"))
    sys.path.insert(0, str(ROOT / "packages" / "platform"))
    from app.config import get_settings
    from app.contracts import EMAIL_PATTERN, MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, PHONE_PATTERN
    from app.db import transaction
    from app.models import OutboxEvent, User
    from app.repositories import OutboxRepository, UserRepository
    from app.security import hash_password

    settings = get_settings()
    if settings.app_env != "local":
        raise SystemExit("Admin bootstrap is restricted to APP_ENV=local. Use a controlled production provisioning process outside this script.")

    email = args.admin.strip().casefold() if args.admin else None
    phone = args.admin_phone.strip() if args.admin_phone else None

    if not email and not phone:
        raise SystemExit("Provide --email or --phone.")
    if email and not EMAIL_PATTERN.fullmatch(email):
        raise SystemExit("Admin email format is invalid.")
    if phone and not PHONE_PATTERN.fullmatch(phone):
        raise SystemExit("Admin phone must use E.164 format.")

    password = _admin_password(args.password_env)
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise SystemExit(
            f"Admin password length must be between {MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters."
        )

    public_id = str(uuid4())
    correlation_id = str(uuid4())
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with transaction() as session:
        repository = UserRepository(session)
        if email and repository.get_by_email(email):
            raise SystemExit("An account with this email already exists.")
        if phone and repository.get_by_phone(phone):
            raise SystemExit("An account with this phone already exists.")

        user = User(
            public_id=public_id,
            email=email,
            phone=phone,
            password_hash=hash_password(password),
            role="ADMIN",
            status="ACTIVE",
        )
        repository.add(user)
        OutboxRepository(session).add(
            OutboxEvent(
                event_id=str(uuid4()),
                aggregate_type="USER",
                aggregate_id=public_id,
                event_type="AdminProvisioned",
                version=1,
                correlation_id=correlation_id,
                causation_id=None,
                payload={
                    "user_public_id": public_id,
                    "role": "ADMIN",
                    "status": "ACTIVE",
                    "provisioning_mode": "LOCAL_OPERATOR",
                },
                status="PENDING",
                attempts=0,
                occurred_at=now,
            )
        )
        session.flush()

    print(f"Admin account created: {public_id}")
    return 0

# ================================================================ الأمر

_ENV_OPTIONS = ("--set", "--port-base", "--db-password")


def _join_values(argv: list[str]) -> list[str]:
    """«--db-password -abc» ← «--db-password=-abc»: argparse يظن القيمة التي تبدأ بـ - خيارًا جديدًا."""
    joined: list[str] = []
    index = 0
    while index < len(argv):
        if argv[index] in _ENV_OPTIONS and index + 1 < len(argv):
            joined.append(f"{argv[index]}={argv[index + 1]}")
            index += 2
        else:
            joined.append(argv[index])
            index += 1
    return joined


class _EnvValue(argparse.Action):
    """يحفظ قيم .env بترتيب كتابتها، فيغلب الأخير. القيمة الفارغة تمر ليرفضها _overrides بوضوح."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, [*getattr(namespace, self.dest), option_string, values])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="احذف القواعد الست وأعد إنشاءها (يمسح كل البيانات).")
    parser.add_argument("--yes", action="store_true", help="لا تطلب تأكيد --reset.")
    parser.add_argument("--only", help="قواعد خدمات محددة مفصولة بفاصلة، مثل: auth,patient")
    parser.add_argument("--set", action=_EnvValue, dest="env_values", default=[], metavar="KEY=VALUE", help="قيمة في .env (يتكرر).")
    parser.add_argument("--port-base", action=_EnvValue, dest="env_values", metavar="N", help="منافذ الخدمات الست من N إلى N+8، كل خدمة على رقمها.")
    parser.add_argument("--db-password", action=_EnvValue, dest="env_values", metavar="VALUE", help="كلمة مرور واحدة لحسابات القواعد الست.")
    parser.add_argument("--env-only", action="store_true", help=".env وحده، بلا مفاتيح ولا MySQL.")
    parser.add_argument("--admin", metavar="EMAIL", help="أنشئ حساب أدمن بهذا البريد (ولا شيء غيره).")
    parser.add_argument("--admin-phone", metavar="PHONE", help="أو بهذا الهاتف (+963…).")
    parser.add_argument("--password-env", metavar="VAR", help="كلمة مرور الأدمن من متغير بيئة بدل السؤال (للسكربتات).")
    args = parser.parse_args(_join_values(sys.argv[1:]))

    if args.admin or args.admin_phone:
        return create_admin(args)

    print("[الإعدادات] .env")
    code = write_env(_overrides(args.env_values))
    if code or args.env_only:
        return code
    print("\n[مفتاحا الدخول]")
    ensure_jwt_keys()
    print("\n[القواعد]")
    return setup_databases(args)


if __name__ == "__main__":
    sys.exit(main())
