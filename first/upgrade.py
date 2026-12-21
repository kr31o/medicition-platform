import os
import re
import sys
from hashlib import file_digest
from pathlib import Path
from shutil import copy2

import pymysql
from cryptography.hazmat.primitives import serialization
from dotenv import dotenv_values
from setup import HOSTS, PENDING_ENV, ROOT, TABLES, connect_admin, read_schema, schema_columns, setup_databases


def copy_file(source, destination):
    if destination.exists():
        if source.read_bytes() != destination.read_bytes():
            sys.exit(f"يوجد ملف مختلف في {destination}. فكّ النسخة الجديدة بمجلد مستقل.")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".copying")
    copy2(source, temporary)
    temporary.replace(destination)


def verify_attachments(cursor, name, uploads):
    if name == "orders":
        cursor.execute("SELECT 'prescriptions', storage_key, sha256 FROM order_prescriptions")
    elif name == "pharmacy":
        cursor.execute("SELECT CONCAT('pharmacy/', p.public_id), d.storage_key, d.sha256 "
                       "FROM pharmacy_documents d JOIN pharmacies p ON p.id=d.pharmacy_id")
    else:
        return
    for folder, filename, digest in cursor:
        path = (uploads / folder / filename).resolve()
        if uploads not in path.parents or not path.is_file():
            sys.exit(f"ملف مرفق مفقود في النسخة السابقة. تحقق من {filename}")
        with path.open("rb") as file:
            if file_digest(file, "sha256").hexdigest() != digest:
                sys.exit(f"نسخة المرفق لا تطابق بياناته في القاعدة. راجع {filename}")


def previous_settings(path):
    config = {}
    for key, value in dotenv_values(path).items():
        if value is not None:
            name = "ORDERS_" + key[6:] if key.startswith("ORDER_") else key
            if name.startswith(("APP_", "AUTH_", "PHARMACY_", "MEDICATION_", "ORDERS_", "HEALTH_",
                                "NOTIFICATION_", "INVENTORY_", "JWT_", "MAP_TILES_",
                                "LOGIN_", "REGISTER_", "REFRESH_")) or name in {
                "WEB_PORT", "ROUTING_URL", "DEMO_ADMIN_LOGIN", "MAX_REQUEST_BYTES", "TRUSTED_PROXY_HOPS",
                "INTERNAL_API_TOKEN", "RATE_LIMIT_PEPPER",
            }:
                config[name] = value
    for name in TABLES:
        prefix = name.upper()
        old = "order" if name == "orders" else name
        config.setdefault(f"{prefix}_DB_USER", f"svc_{old}")
        config.setdefault(f"{prefix}_DB_NAME", f"{old}_db")
        if not config.get(f"{prefix}_DB_PASSWORD"):
            sys.exit(f"لا تتوفر إعدادات قاعدة {name}.")
    return config


def verify_databases(config, uploads):
    from medplat.config import database_settings

    sources = {}
    port = int(config.get("AUTH_DB_PORT", 3306))
    for name in TABLES:
        account = database_settings(name.upper())
        if account.host not in HOSTS or account.port != port:
            sys.exit("يجب أن تكون قواعد البيانات على خادم MySQL محلي واحد.")
        if not re.fullmatch(r"[a-zA-Z0-9_]+", account.name):
            sys.exit("تحقق من اسم قاعدة البيانات.")
        sources[name] = account.name
        try:
            with pymysql.connect(host=account.host, port=port, user=account.user,
                                 password=account.password, database=account.name,
                                 connect_timeout=5) as db, db.cursor() as cursor:
                for table, sql in read_schema(name).items():
                    cursor.execute(f"SELECT * FROM `{table}` LIMIT 0")
                    if schema_columns(sql) != [item[0] for item in cursor.description]:
                        sys.exit(f"يختلف جدول {table} عن المخطط المدعوم.")
                verify_attachments(cursor, name, uploads)
        except pymysql.Error as exc:
            sys.exit(f"تحقق من تشغيل MySQL وإعدادات قاعدة {name}. {exc}")
    return sources, port


def copy_table(cursor, source, target, table):
    old = f"`{source}`.`{table}`"
    new = f"`{target}`.`{table}`"
    cursor.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                   "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND GENERATION_EXPRESSION='' "
                   "ORDER BY ORDINAL_POSITION", (source, table))
    columns = [f"`{field}`" for field, in cursor if field != "replaced_by_id"]
    fields = ", ".join(columns)
    cursor.execute(f"INSERT INTO {new} ({fields}) SELECT {fields} FROM {old}")
    if table == "refresh_sessions":
        cursor.execute(f"UPDATE {new} n JOIN {old} o ON n.id=o.id SET n.replaced_by_id=o.replaced_by_id")
    cursor.execute(f"SELECT (SELECT COUNT(*) FROM {new}) = (SELECT COUNT(*) FROM {old})")
    if not cursor.fetchone()[0]:
        sys.exit(f"لم يكتمل نقل جدول {table}.")


def transfer_databases(db, sources):
    from medplat.config import database_settings

    with db.cursor() as cursor:
        db.begin()
        try:
            for name, source in sources.items():
                target = database_settings(name.upper()).name
                if target in sources.values():
                    sys.exit("يجب أن تكون قواعد الوجهة مستقلة عن القواعد السابقة.")
                for table in read_schema(name):
                    copy_table(cursor, source, target, table)
            db.commit()
        except BaseException:
            db.rollback()
            raise


def find_uploads(previous: Path) -> Path:
    locations = [previous / "uploads", previous / "var/uploads"]
    folders = [folder for folder in locations if folder.is_dir()]
    if len(folders) != 1:
        sys.exit("تحقق من وجود مجلد مرفقات واحد في النسخة السابقة، uploads أو var/uploads.")
    uploads = folders[0].resolve()
    if not uploads.is_relative_to(previous) or ROOT.is_relative_to(uploads):
        sys.exit("تحقق من مسار المرفقات وافصل مجلدي النسختين.")
    return uploads


def reuse_installation(previous: Path):
    env = previous / ".env"
    keys = previous / "backend/auth/keys"
    if previous == ROOT or ROOT.is_relative_to(previous) or previous.is_relative_to(ROOT) or PENDING_ENV.exists():
        sys.exit("فكّ النسخة الجديدة بمجلد مستقل ثم أعط المثبّت مسار النسخة السابقة.")
    if not env.is_file() or not keys.is_dir():
        sys.exit("اختر المجلد السابق الذي يحتوي على .env وbackend/auth/keys.")
    uploads = find_uploads(previous)
    config = previous_settings(env)
    if config.get("APP_ENV") != "local":
        sys.exit("هذا الخيار خاص بالنسخة المحلية.")
    if any(config.get(k) for k in ("PHARMACY_UPLOAD_DIR", "ORDERS_PRESCRIPTION_DIR",
                                    "JWT_PRIVATE_KEY_PATH", "JWT_PUBLIC_KEY_PATH")):
        sys.exit("تستعمل النسخة مسارات تخزين مخصصة. راجع مسارات المفاتيح والمرفقات قبل النقل.")
    os.environ.update(config)
    from backend.runtime import check_available_ports
    check_available_ports()
    private = serialization.load_pem_private_key((keys / "private_key.pem").read_bytes(), password=None)
    public = serialization.load_pem_public_key((keys / "public_key.pem").read_bytes())
    if private.public_key().public_numbers() != public.public_numbers():
        sys.exit("مفتاحا النسخة السابقة غير متطابقين.")
    sources, port = verify_databases(config, uploads)
    for path in uploads.rglob("*"):
        if path.is_file() and not path.is_symlink():
            copy_file(path, ROOT / "uploads" / path.relative_to(uploads))
    for filename in ("private_key.pem", "public_key.pem"):
        copy_file(keys / filename, ROOT / "backend/auth/keys" / filename)
    staged = PENDING_ENV.with_name(".transfer.env")
    if staged.exists():
        sys.exit("توجد عملية نقل غير مكتملة. استخدم مجلدًا جديدًا للنقل.")
    try:
        with connect_admin(port) as db:
            if db.port != port:
                sys.exit("يجب استخدام خادم MySQL نفسه عند النقل.")
            setup_databases(db, staged, config)
            transfer_databases(db, sources)
    except pymysql.Error as error:
        sys.exit(f"تعذّر نسخ البيانات. تأكد من صلاحيات MySQL. {error}")
    staged.replace(ROOT / ".env")
