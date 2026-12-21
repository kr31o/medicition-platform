import getpass
import os
import re
import secrets
import sys
from pathlib import Path
from uuid import uuid4

import pymysql
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from dotenv import dotenv_values, load_dotenv

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PENDING_ENV = HERE / ".pending.env"
sys.path.insert(0, str(ROOT / "backend" / "shared"))

ADMIN_EMAIL = "kreem@gmail.com"
ADMIN_PASSWORD = "22222222"
TABLES = {"auth": 5, "pharmacy": 7, "medication": 5, "orders": 8, "health": 8, "notification": 2}
HISTORY = {
    "pharmacy": {"pharmacy_status_history", "stock_movements"},
    "medication": {"stock_movements"},
    "orders": {"order_status_history", "messages"},
    "health": {"patient_medication_acquisitions"},
}
HOSTS = ("localhost", "127.0.0.1")


def connect_admin(default_port=3306):
    user = os.getenv("MYSQL_ADMIN_USER", "root")
    host = os.getenv("MYSQL_ADMIN_HOST", "127.0.0.1")
    if host not in HOSTS:
        sys.exit("يتطلب المثبّت خادم MySQL محليًا.")
    port = int(os.getenv("MYSQL_ADMIN_PORT", default_port))
    password = os.getenv("MYSQL_ADMIN_PASSWORD")
    if password is None:
        password = getpass.getpass(f"كلمة مرور MySQL للحساب {user}: ") if sys.stdin.isatty() else ""
    return pymysql.connect(host=host, port=port, user=user, password=password,
                           charset="utf8mb4", autocommit=True, connect_timeout=10)


def available_prefix(existing, names):
    prefix = ""
    while any(prefix + name in existing for name in names):
        prefix = f"mp{secrets.token_hex(3)}_"
    return prefix


def write_env(cursor, port, path, previous=None):
    if path.exists():
        return
    config = dotenv_values(HERE / ".env.example")
    if previous:
        for key, value in previous.items():
            if "_DB_" not in key and key != "LOG_LEVEL" and value is not None:
                config[key] = value

    cursor.execute("SELECT SCHEMA_NAME FROM information_schema.SCHEMATA")
    db_prefix = available_prefix({name.lower() for name, in cursor}, TABLES)
    cursor.execute("SELECT User FROM mysql.user")
    user_prefix = available_prefix({name.lower() for name, in cursor}, ["svc_" + name for name in TABLES])
    for name in TABLES:
        prefix = name.upper()
        config[f"{prefix}_DB_NAME"] = db_prefix + name
        config[f"{prefix}_DB_USER"] = f"{user_prefix}svc_{name}"
        config[f"{prefix}_DB_PORT"] = str(port)
        config[f"{prefix}_DB_HOST"] = "127.0.0.1"

    with open(path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
        for key, value in config.items():
            if value == "CHANGE_ME":
                value = "Aa1-" + secrets.token_urlsafe(32)
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or any(c in value for c in "\n\r"):
                sys.exit("تحقق من تنسيق الإعدادات.")
            value = value.replace("\\", "\\\\").replace("'", "\\'")
            file.write(f"{key}='{value}'\n")


def ensure_keys():
    directory = ROOT / "backend" / "auth" / "keys"
    directory.mkdir(exist_ok=True, parents=True)
    private = directory / "private_key.pem"
    public = directory / "public_key.pem"
    if private.exists():
        key = serialization.load_pem_private_key(private.read_bytes(), password=None)
    else:
        if public.exists():
            sys.exit("مفتاح الدخول الخاص مفقود. استعده من نسختك الاحتياطية.")
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with open(private, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    data = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if public.exists() and public.read_bytes().replace(b"\r\n", b"\n") != data:
        sys.exit("مفتاحا الدخول غير متطابقين. استعد النسخة الصحيحة منهما.")
    if not public.exists():
        public.write_bytes(data)


def read_schema(name):
    sql = (ROOT / "database" / f"{name}.sql").read_text(encoding="utf-8")
    tables = {}
    pattern = r"^CREATE TABLE `(\w+)` \(.*?^\) ENGINE=[^;]+;"
    for match in re.finditer(pattern, sql, re.MULTILINE | re.DOTALL):
        tables[match[1]] = match[0]
    if len(tables) != TABLES[name]:
        sys.exit(f"راجع تعريفات الجداول في database/{name}.sql")
    return tables


def schema_columns(statement):
    return re.findall(r"^  `(\w+)` ", statement, re.MULTILINE)


def prepare_database(cursor, name, account, port):
    db, user = account.name, account.user
    if not re.fullmatch(r"[a-zA-Z0-9_]+", db) or not re.fullmatch(r"[a-zA-Z0-9_]+", user):
        sys.exit(f"راجع أسماء قاعدة {name} وحسابها في .env")
    if account.host not in HOSTS or account.port != port or user.lower() == "root":
        sys.exit(f"إعداد الاتصال المحلي غير صحيح لخدمة {name}. راجع .env ومنفذ MySQL.")
    schema = read_schema(name)
    cursor.execute("SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
                   "WHERE TABLE_SCHEMA=%s ORDER BY ORDINAL_POSITION", (db,))
    existing = {}
    for table, column in cursor:
        existing.setdefault(table, []).append(column)
    for table, columns in existing.items():
        if table not in schema or columns != schema_columns(schema[table]):
            sys.exit(f"الجدول {db}.{table} لا يطابق المخطط. راجع القاعدة قبل المتابعة.")

    cursor.execute("SELECT Host FROM mysql.user WHERE User=%s", (user,))
    hosts = {host for host, in cursor}
    if hosts:
        try:
            with pymysql.connect(host=account.host, port=port, user=user, password=account.password):
                pass
        except pymysql.Error:
            sys.exit(f"تعذر التحقق من الحساب {user}. راجع إعدادات .env.")
    elif existing:
        sys.exit(f"القاعدة {db} تحتوي على جداول بلا حساب الخدمة. راجع إعدادات .env.")
    for host in HOSTS:
        if host not in hosts:
            cursor.execute("CREATE USER %s@%s IDENTIFIED BY %s", (user, host, account.password))

    cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
    cursor.execute(f"USE `{db}`")
    for table, statement in schema.items():
        if table not in existing:
            cursor.execute(statement)
        rights = "SELECT, INSERT" if table in HISTORY.get(name, ()) else "SELECT, INSERT, UPDATE, DELETE"
        for host in HOSTS:
            cursor.execute(f"GRANT {rights} ON `{db}`.`{table}` TO %s@%s", (user, host))
    cursor.execute("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s", (db,))
    count = cursor.fetchone()[0]
    if count != len(schema):
        sys.exit(f"تعذّر التحقق من جداول {db}.")


def ensure_admin():
    sys.path.insert(0, str(ROOT / "backend" / "auth"))
    from app.db import transaction
    from app.models import OutboxEvent, User
    from app.security import hash_password, verify_password
    from medplat.events import record_event
    from sqlalchemy import select

    with transaction() as session:
        admins = session.scalars(select(User).where((User.role == "ADMIN") | (User.email == ADMIN_EMAIL))).all()
        if admins:
            if (len(admins) != 1 or admins[0].role != "ADMIN" or admins[0].email != ADMIN_EMAIL
                    or not verify_password(admins[0].password_hash, ADMIN_PASSWORD)):
                sys.exit("توجد حسابات إدارة مختلفة. لم تتغيّر كلمات المرور.")
            return
        admin = User(public_id=str(uuid4()), email=ADMIN_EMAIL, role="ADMIN", status="ACTIVE",
                     password_hash=hash_password(ADMIN_PASSWORD))
        session.add(admin)
        record_event(session, OutboxEvent, event_type="AdminProvisioned", aggregate_type="USER",
                     aggregate_id=admin.public_id, correlation_id=str(uuid4()),
                     payload={"user_public_id": admin.public_id, "role": "ADMIN", "status": "ACTIVE",
                              "provisioning_mode": "LOCAL_OPERATOR"})


def prepare():
    if os.getenv("APP_ENV", "local") != "local":
        sys.exit("التثبيت التجريبي محلي فقط.")
    try:
        with connect_admin() as connection:
            setup_databases(connection, PENDING_ENV)
    except pymysql.Error as exc:
        sys.exit(f"تعذرت تهيئة MySQL. تحقق من الخادم وكلمة المرور والصلاحيات. {exc}")
    ensure_admin()


def setup_databases(connection, path, previous=None):
    with connection.cursor() as cursor:
        cursor.execute("SELECT VERSION()")
        version = cursor.fetchone()[0]
        if "mariadb" in version.lower() or tuple(map(int, re.findall(r"\d+", version)[:3])) < (8, 0, 16):
            sys.exit("يتطلب المشروع MySQL 8.0.16 أو أحدث.")
        write_env(cursor, connection.port, path, previous)
        load_dotenv(path, override=True)
        from medplat.config import database_settings, platform_settings
        if platform_settings().app_env != "local":
            sys.exit("التثبيت التجريبي محلي فقط.")
        if not previous:
            ensure_keys()
        for name in TABLES:
            prepare_database(cursor, name, database_settings(name.upper()), connection.port)
