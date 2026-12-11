#!/usr/bin/env python3
"""بيانات العرض بأمر واحد [إضافة]: كتالوج الأدوية، ثم الحسابات والصيدليات والطلبات التجريبية.

    python scripts/seed.py                 # الاثنان (يحتاج الخدمات تعمل: python scripts/dev.py up)
    python scripts/seed.py --catalog-only  # الكتالوج وحده (لا يحتاج الخدمات)

آمن للتكرار: ما أُنشئ مسبقًا يُتخطى.

1. **الكتالوج:** 1521 دواءً من منتجات معامل الأدوية السورية بكل التصنيفات، من الملف
   db/medications.csv (مصادرها وحدودها فوق load_catalog أدناه)، تُكتب بحساب medication-service نفسه.
2. **بيانات العرض:** عبر الـ API نفسها لا بالكتابة في القواعد: أدمن، 3 صيدليات معتمدة في دمشق
   وجرمانا بمخزونها، صيدلية في حمص بانتظار الاعتماد، مريضان، طلبات في مراحل مختلفة، وأدوية مصروفة
   بجداول جرعات، وطلبات للإدارة (دواء ناقص ودواء جديد، مفتوحة ومُجاب عنها)، ووصفات بالصورة (واحدة
   تنتظر الصيدلية وواحدة تنتظر موافقة المريض)، وجدول جرعات اقترحه الصيدلي، ورسائل بين المريض والصيدلية.
   كلمة المرور الموحّدة تُطبع في النهاية وتُحفظ في var/demo/credentials.json.
   بريد الأدمن وكلمة المرور يُختاران من .env (DEMO_ADMIN_EMAIL و DEMO_PASSWORD)، وإلا القيم العامة.

دوال «عميل HTTP» هنا (Api، login…) تستعملها أيضًا فحوص المتصفح. للتطوير المحلي فقط.
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
import uuid
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pymysql
import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "packages" / "platform"))

from dev import SERVICES  # noqa: E402


# ================================================================ عميل HTTP (يستعمله الزرع وفحوص المتصفح)

ENV = {**dotenv_values(ROOT / ".env"), **os.environ}


def service_url(name: str) -> str:
    """عنوان الخدمة من منفذها في .env، كما تشتقه الخدمات نفسها."""
    return (ENV.get(f"{name.upper()}_SERVICE_URL") or f"http://127.0.0.1:{dict(SERVICES)[name]}").rstrip("/")


class Api:
    def __init__(self, service: str, token: str | None = None) -> None:
        self.base = service_url(service)
        self.token = token
        self.session = requests.Session()

    def as_user(self, user: "User | None") -> "Api":
        clone = Api.__new__(Api)
        clone.base, clone.session = self.base, self.session
        clone.token = user.access_token if user else None
        return clone

    def request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        headers = dict(kwargs.pop("headers", None) or {})
        if self.token:
            headers.setdefault("Authorization", f"Bearer {self.token}")
        return self.session.request(method, self.base + path, headers=headers, timeout=20, **kwargs)

    def get(self, path: str, **kw: Any) -> requests.Response:
        return self.request("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw: Any) -> requests.Response:
        if body is not None:
            kw["json"] = body
        return self.request("POST", path, **kw)

    def put(self, path: str, body: Any = None, **kw: Any) -> requests.Response:
        if body is not None:
            kw["json"] = body
        return self.request("PUT", path, **kw)

    def patch(self, path: str, body: Any = None, **kw: Any) -> requests.Response:
        if body is not None:
            kw["json"] = body
        return self.request("PATCH", path, **kw)

    def delete(self, path: str, **kw: Any) -> requests.Response:
        return self.request("DELETE", path, **kw)


@dataclass
class User:
    identifier: str
    password: str
    role: str
    user_ref: str
    access_token: str
    refresh_token: str


def reset_local_rate_limits() -> None:
    if (ENV.get("APP_ENV") or "local") != "local":
        raise SystemExit("reset_local_rate_limits يعمل فقط مع APP_ENV=local.")
    connection = pymysql.connect(
        host=ENV.get("AUTH_DB_HOST", "127.0.0.1"),
        port=int(ENV.get("AUTH_DB_PORT", "3306")),
        user=ENV.get("AUTH_DB_USER") or "svc_auth",
        password=ENV["AUTH_DB_PASSWORD"],
        database=ENV.get("AUTH_DB_NAME") or "auth_db",
        autocommit=True,
    )
    with connection, connection.cursor() as cursor:
        # كل طلبات الاختبار من 127.0.0.1، فحدود الـ IP تتراكم بين التشغيلات؛
        # حدود المعرّف (بريد، token) لا تُمس لأن كل تشغيل بمستخدمين جدد.
        cursor.execute("DELETE FROM auth_rate_limits WHERE scope LIKE '%%-ip'")


def login(identifier: str, password: str, role: str) -> User:
    auth = Api("auth")
    response = auth.post("/api/v1/auth/login", {"identifier": identifier, "password": password})
    if response.status_code != 200:
        raise RuntimeError(f"فشل الدخول لـ {identifier}: {response.status_code} {response.text}")
    tokens = response.json()["data"]
    payload = tokens["access_token"].split(".")[1]
    import base64

    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return User(
        identifier=identifier,
        password=password,
        role=role,
        user_ref=claims["sub"],
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
    )


def prepare() -> None:
    """قبل أي سكربت: تفريغ حدود الـ IP المحلية."""
    reset_local_rate_limits()


def review_token(admin: User, pharmacy_id: str) -> str:
    """بصمة ما يراه الأدمن في التفاصيل — الاعتماد يتطلبها (لا اعتماد لملف تغيّر بعد المراجعة)."""
    detail = Api("pharmacy").as_user(admin).get(f"/api/v1/admin/pharmacies/{pharmacy_id}")
    if detail.status_code != 200:
        raise RuntimeError(f"تعذر فتح تفاصيل الصيدلية: {detail.status_code} {detail.text}")
    return detail.json()["data"]["review_token"]


def approve_pharmacy(admin: User, pharmacy_id: str) -> requests.Response:
    return Api("pharmacy").as_user(admin).post(
        f"/api/v1/admin/pharmacies/{pharmacy_id}/approve", {"review_token": review_token(admin, pharmacy_id)}
    )


def find_medication(user: User, query: str) -> dict[str, Any]:
    """دواء بالاسم التجاري، والمطابق تمامًا أولًا. «Paramol 500 mg» تحدد العيار حين يكون للاسم أكثر من عيار."""

    def search(text: str) -> list[dict[str, Any]]:
        response = Api("medication").as_user(user).get("/api/v1/medications", params={"q": text, "limit": 100})
        return response.json().get("data", [])

    items = search(query) or (search(query.rsplit(" ", 2)[0]) if " " in query else [])
    wanted = query.casefold()
    exact = [m for m in items if f"{m['brand_name']} {m['strength']}".casefold() == wanted]
    exact = exact or [m for m in items if m["brand_name"].casefold() == wanted]
    if not (exact or items):
        raise RuntimeError(f"الدواء '{query}' غير موجود. شغّل: python scripts/seed.py")
    return (exact or items)[0]


def place_order(patient: User, pharmacy_id: str, items: list[tuple[str, int]]) -> dict[str, Any]:
    response = Api("order").as_user(patient).post(
        "/api/v1/orders",
        {"pharmacy_id": pharmacy_id, "items": [{"medication_id": m, "quantity": q} for m, q in items]},
        headers={"Idempotency-Key": uuid.uuid4().hex},
    )
    if response.status_code != 201:
        raise RuntimeError(f"فشل إنشاء الطلب: {response.status_code} {response.text}")
    return response.json()["data"]


def advance_order(owner: User, order_id: str, *actions: str) -> dict[str, Any]:
    api = Api("order").as_user(owner)
    data: dict[str, Any] = {}
    for action in actions:
        response = api.post(f"/api/v1/pharmacy/orders/{order_id}/{action}")
        if response.status_code != 200:
            raise RuntimeError(f"فشل {action}: {response.status_code} {response.text}")
        data = response.json()["data"]
    return data


def stock_item(owner: User, medication_id: str, quantity: int, price: str = "2.00") -> dict[str, Any]:
    response = Api("pharmacy").as_user(owner).post(
        "/api/v1/inventory", {"medication_id": medication_id, "quantity": quantity, "unit_price": price}
    )
    if response.status_code != 201:
        raise RuntimeError(f"فشل إضافة المخزون: {response.status_code} {response.text}")
    return response.json()["data"]


# ================================================================ الكتالوج

# [إضافة] كتالوج العرض: 1521 دواءً من منتجات معامل الأدوية السورية، بكل التصنيفات.
#
# آمن للتكرار: الدواء الموجود (نفس الاسم والتركيز والشكل) يُتخطى. كل إضافة تُكتب مع
# حدثها في الـ outbox كما لو أضافها الأدمن.
#
# الكتالوج في db/medications.csv: سطر لكل دواء، وأعمدته أعمدة جدول medications نفسها.
# يُفتح في Excel؛ pack_size_estimated = «نعم» حين لا تذكر صفحة الشركة حجم العلبة فقُدّر.
#
# [خارجي] مصدر البيانات: صفحات المنتجات المنشورة في مواقع 13 شركة سورية، قُرئت في
# 2026-10-06 (208 أدوية) و 2026-10-21 (400 من يونيفارما وابن الهيثم وهيومن فارما وأوبري)
# و 2026-10-24/25 (913 من ابن الهيثم والسعد وكيمي وأوبري وبركات):
# alfarespharma.com، avenzor.net، bahripharm.com، barakat-pharma.com، dominapharm.com، elsaad.com، human-pharma.com، ibn-alhaytham.com، ibnhayyanpharma.com، kimi-pharma.com، medico-labs.com، oubari.com، unipharma-sy.com.
# لكل دواء: الاسم التجاري والتركيب والتركيز والشكل وحجم العلبة كما في صفحة الشركة، ورابط صفحته
# في db/medications_sources.csv (للمراجعة؛ لا يُحمَّل في القاعدة).
# أسماء المواد موحّدة في الكتالوج كله (Metformin = Metformin Hydrochloride…) حتى يجد كل دواء
# بدائله بنفس التركيبة (services/medication-service/app/composition.py).
#
# حدود هذه البيانات — هي بيانات عرض لمشروع تخرج، لا مرجع صيدلاني:
# - الاسم التجاري بلا لاحقة تكرر التركيز («Lipekim 10» مكتوب «Lipekim» وتركيزه «10 mg»).
# - حجم العلبة تقديري في 18 دواءً (العمود pack_size_estimated).
# - حين تذكر الصفحة عدة عبوات اختيرت واحدة منها. توفر الدواء في السوق اليوم لم يُتحقق منه.
# - لا مستحضرات بلا كميات مكتوبة في صفحتها، ولا مكمّلات عشبية بتركيب غير محدد.
# - لا أدوية مخدّرة أو خاضعة للرقابة. الأوصاف تذكر الفئة الدوائية فقط، لا دواعي استعمال
#   ولا جرعات: المنصة ليست مرجعًا طبيًا (§13.3، §17).
# - يجب أن يراجعها صيدلي قبل أي استعمال خارج العرض.
CATALOG_FILE = ROOT / "db" / "medications.csv"


def load_catalog() -> list[dict[str, str]]:
    with CATALOG_FILE.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def seed_catalog() -> int:
    """يكتب الكتالوج بحساب medication-service نفسه، ومع كل دواء حدثه في الـ outbox كما لو أضافه الأدمن."""
    sys.path.insert(0, str(ROOT / "services" / "medication-service"))
    from sqlalchemy import select

    from app.models import Medication, OutboxEvent, database
    from medplat.events import record_event
    from medplat.security import actor_of

    added = skipped = 0
    with database.transaction() as session:
        for row in load_catalog():
            brand, strength, form = row["brand_name"], row["strength"], row["dosage_form"]
            exists = session.scalar(
                select(Medication.id).where(
                    Medication.brand_name == brand,
                    Medication.strength == strength,
                    Medication.dosage_form == form,
                )
            )
            if exists:
                skipped += 1
                continue
            medication = Medication(
                brand_name=brand,
                generic_name=row["generic_name"],
                strength=strength,
                dosage_form=form,
                category=row["category"],
                manufacturer=row["manufacturer"] or None,
                pack_size=Decimal(row["pack_size"]),
                pack_unit=row["pack_unit"],
                description=row["description"] or None,
            )
            session.add(medication)
            session.flush()
            record_event(
                session,
                OutboxEvent,
                event_type="MedicationCreated",
                aggregate_type="MEDICATION",
                aggregate_id=medication.public_id,
                payload={
                    "medication_ref": medication.public_id,
                    "brand_name": brand,
                    "generic_name": row["generic_name"],
                    "strength": strength,
                    "dosage_form": form,
                    "actor": actor_of(None),
                },
            )
            added += 1
    print(f"الكتالوج: أُضيف {added}، وموجود مسبقًا {skipped}.")
    return 0


# ================================================================ بيانات العرض


# كلمة مرور كل الحسابات التجريبية، وبريد الأدمن. القيمتان من .env إن وُجدتا (لا تُكتبان هنا ولا في
# القالب: هما اختيار صاحب الجهاز)، وإلا القيم العامة أدناه. مثال:
#   python scripts/setup.py --env-only --set DEMO_ADMIN_EMAIL=you@example.com --set DEMO_PASSWORD=...
PASSWORD = ENV.get("DEMO_PASSWORD") or "Demo-Pass-2026"
ADMIN_EMAIL = (ENV.get("DEMO_ADMIN_EMAIL") or "admin@demo.local").strip().lower()
TZ = "Asia/Amman"
STORE = ROOT / "var" / "demo" / "credentials.json"
# يُكتب في النهاية فقط: تشغيل انقطع في المنتصف يُكمَل في التشغيل التالي.
DONE = ROOT / "var" / "demo" / "seed.done"

# (البريد، الاسم، المدينة، العنوان، خط العرض، خط الطول، الهاتف، المخزون)
# المدن من قائمة الواجهة (frontend/js/shared/places.js). لكل صيدلية نقطتها الخاصة داخل
# مدينتها (تقريبية، للعرض) لا مركز المدينة — كما تطلب الواجهة من كل صيدلي.
# المخزون: (الدواء، عدد العلب، سعر العلبة بالليرة السورية). أسعار عرض تقريبية بالليرة
# الجديدة (بعد حذف الصفرين)؛ عدّلها هنا أو من صفحة «المخزون».
CURRENCY = "SYP"
PHARMACIES = [
    ("alshifa@gmail.com", "صيدلية الشفاء", "دمشق", "المزة، أوتوستراد المزة", 33.5030, 36.2440, "+963944555001",
     [("Unadol", 40, "75"), ("Ibuprofen Human", 25, "90"), ("Ocal 1000", 12, "450"), ("Glyciphage", 30, "150"), ("Bisolol", 18, "280"), ("Respi-cort", 6, "350")]),
    ("alnoor@gmail.com", "صيدلية النور", "دمشق", "شارع بغداد، قرب ساحة التحرير", 33.5205, 36.3010, "+963944555002",
     [("Unadol", 15, "70"), ("Lipekim", 20, "700"), ("Protom", 10, "520"), ("Lostamin", 22, "180"), ("Ibuprofen Human", 4, "85"),
      ("Ultramol Adults", 20, "65")]),
    ("alhayat@gmail.com", "صيدلية الحياة", "جرمانا", "الشارع العام، قرب ساحة السيوف", 33.4841, 36.3489, "+963944555003",
     [("Unadol", 8, "80"), ("Glyciphage", 14, "145"), ("Azitrolyd", 16, "220"), ("Oxyvin", 9, "160"), ("Stati Health", 12, "650")]),
]
# فوق الأصناف المسمّاة: هذا العدد من أدوية كل تصنيف في الكتالوج (بترتيب الاسم)، حتى تعرض
# الصيدلية أدوية من التصنيفات الأربعة عشر. الكمية والسعر يُشتقان من الاسم فيثبتان بين تشغيل وآخر.
EXTRA_PER_CATEGORY = {"alshifa@gmail.com": 3, "alnoor@gmail.com": 2}
PENDING = ("alrahma@gmail.com", "صيدلية الرحمة", "حمص", "شارع الدبلان", 34.7302, 36.7151, "+963944555004")
# [قرار المستخدم] الدوام: الشفاء 24 ساعة، والبقية وقت واحد لكل الأيام والجمعة (5) عطلة.
HOURS = {
    "alshifa@gmail.com": {"open_24h": True, "closed_days": []},
    "alnoor@gmail.com": {"open_24h": False, "opens_at": "08:30", "closes_at": "23:00", "closed_days": [5]},
    "alhayat@gmail.com": {"open_24h": False, "opens_at": "09:00", "closes_at": "21:00", "closed_days": [5]},
    "alrahma@gmail.com": {"open_24h": False, "opens_at": "09:00", "closes_at": "22:00", "closed_days": [5]},
}


def location_of(city: str, address: str, lat: float, lng: float, phone: str) -> dict:
    return {"phone": phone, "city": city, "address_line": address, "latitude": f"{lat:.6f}", "longitude": f"{lng:.6f}"}


def _ok(response, what: str, *expected: int):
    """كل خطوة تتحقق من نتيجتها: فشل صامت كان يترك بيانات عرض ناقصة بلا أي إنذار."""
    if response.status_code not in (expected or (200, 201)):
        raise SystemExit(f"{what} فشل: {response.status_code} {response.text[:300]}")
    return response.json().get("data") if response.content else None


def register(email: str, role: str) -> User:
    """ينشئ الحساب (مفعّلًا فورًا) ويدخل به؛ إن كان موجودًا من تشغيل سابق يدخل به فقط."""
    r = Api("auth").post("/api/v1/auth/register", {"account_type": role, "email": email, "password": PASSWORD})
    if r.status_code not in (201, 409):
        raise SystemExit(f"تسجيل {email} فشل: {r.status_code} {r.text}")
    return login(email, PASSWORD, role)


def ensure_admin() -> User:
    try:
        return login(ADMIN_EMAIL, PASSWORD, "ADMIN")
    except RuntimeError:
        result = subprocess.run(
            [sys.executable, "scripts/setup.py", "--admin", ADMIN_EMAIL, "--password-env", "DEMO_PASSWORD"],
            cwd=ROOT,
            env={**os.environ, "DEMO_PASSWORD": PASSWORD, "PYTHONPATH": str(ROOT / "packages" / "platform")},
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise SystemExit(f"إنشاء الأدمن فشل: {result.stderr}")
        return login(ADMIN_EMAIL, PASSWORD, "ADMIN")


def local_hhmm(delta_minutes: int) -> tuple[str, str]:
    moment = datetime.now(timezone.utc).astimezone(ZoneInfo(TZ)) + timedelta(minutes=delta_minutes)
    return moment.strftime("%H:%M"), moment.date().isoformat()


def ensure_pharmacy(owner: User, admin: User | None, profile: dict, *, pharmacist: str | None = None) -> str:
    """ملف الصيدلية + الرخصة (+ الاعتماد والصيدلي إن طُلبا)، كل خطوة فقط إن لم تتم."""
    api = Api("pharmacy").as_user(owner)
    me = api.get("/api/v1/pharmacies/me")
    pharmacy = _ok(api.post("/api/v1/pharmacies/me", profile), f"ملف {profile['name']}", 201) if me.status_code == 404 else _ok(me, "قراءة الملف")
    if pharmacy.get("opening_hours") is None:
        # صيدلية من نسخة قبل الدوام: نكتب دوامها التجريبي.
        _ok(api.patch("/api/v1/pharmacies/me", json={k: profile[k] for k in ("open_24h", "opens_at", "closes_at", "closed_days") if k in profile}), "الدوام")
    documents = _ok(api.get("/api/v1/pharmacies/me/documents"), "قراءة الوثائق")
    if not any(d["document_type"] == "PHARMACY_LICENSE" for d in documents):
        _ok(api.post("/api/v1/pharmacies/me/documents", data={"document_type": "PHARMACY_LICENSE"},
                     files={"file": ("رخصة.pdf", b"%PDF-1.4\n% demo license\n%%EOF\n")}), "رفع الرخصة", 201)
    if admin is not None and pharmacy["status"] == "PENDING_APPROVAL":
        _ok(approve_pharmacy(admin, pharmacy["id"]), f"اعتماد {profile['name']}")
    if pharmacist and not _ok(api.get("/api/v1/pharmacies/me/pharmacists"), "قراءة الصيادلة"):
        # رقم مزاولة المهنة يولّده النظام، كما يولّد رقم ترخيص الصيدلية.
        _ok(api.post("/api/v1/pharmacies/me/pharmacists", {"full_name": pharmacist}), "إضافة صيدلي", 201)
    return pharmacy["id"]


def stock_categories(owner: User, admin: User, email: str, offered: set[str]) -> None:
    """يضيف إلى مخزون صيدلية عرض أدوية من كل تصنيف في الكتالوج (EXTRA_PER_CATEGORY)."""
    per_category = EXTRA_PER_CATEGORY.get(email, 0)
    if not per_category:
        return
    catalog = Api("medication").as_user(admin)
    for entry in _ok(catalog.get("/api/v1/medications/categories"), "قراءة التصنيفات"):
        if not entry["medications"]:
            continue
        listed = _ok(catalog.get("/api/v1/medications", params={"category": entry["category"], "limit": per_category + 8}), "قراءة الكتالوج")
        fresh = [m for m in listed if m["id"] not in offered][:per_category]
        for medication in fresh:
            seed = zlib.crc32(f"{email}:{medication['brand_name']}:{medication['strength']}".encode())
            stock_item(owner, medication["id"], 6 + seed % 30, str(60 + (seed // 31) % 85 * 10))
            offered.add(medication["id"])


def currency_ready() -> bool:
    """أسعار العرض بالليرة السورية؛ لا تُكتب فوق منصة ما زالت إعداداتها بعملة أخرى."""
    current = (ENV.get("INVENTORY_CURRENCY") or CURRENCY).strip().upper()
    if current == CURRENCY:
        return True
    print(f"تنبيه: عملة المنصة في .env ما زالت {current}. لتحويلها إلى الليرة السورية:\n"
          f"    python scripts/setup.py --env-only --set INVENTORY_CURRENCY={CURRENCY}\n"
          "    python scripts/dev.py restart\n"
          "ثم أعد: python scripts/seed.py  (يكتب أسعار العرض بالليرة)")
    return False


def ensure_profile(patient: User, body: dict) -> None:
    api = Api("auth").as_user(patient)
    if api.get("/api/v1/patients/me").status_code == 404:
        _ok(api.post("/api/v1/patients/me", body), f"ملف {body['full_name']}", 201)


def has_orders(patient: User) -> bool:
    response = Api("order").as_user(patient).get("/api/v1/orders", params={"limit": 1})
    return bool(_ok(response, "قراءة الطلبات"))


def upgrade_demo_hours() -> None:
    """صيدليات عرض من نسخة قبل الدوام (seed.done موجود): يُكتب دوامها التجريبي وحده، ولا يُمس غيره."""
    written = []
    for email, name, *_ in [*PHARMACIES, PENDING]:
        try:
            api = Api("pharmacy").as_user(login(email, PASSWORD, "PHARMACY"))
        except RuntimeError:
            continue  # الحساب حُذف أو تغيّرت كلمة مروره: ليس لنا أن نلمسه
        me = api.get("/api/v1/pharmacies/me")
        if me.status_code == 200 and _ok(me, "قراءة الملف").get("opening_hours") is None:
            _ok(api.patch("/api/v1/pharmacies/me", json=HOURS[email]), f"دوام {name}")
            written.append(name)
    if written:
        print("• كُتب دوام صيدليات العرض: " + "، ".join(written))


def seed_demo() -> int:
    prepare()
    if DONE.exists():
        print("البيانات التجريبية موجودة مسبقًا (احذف var/demo/seed.done لإعادة التحقق منها).")
        upgrade_demo_hours()
        return print_credentials()
    if not currency_ready():
        return 1
    admin = ensure_admin()

    print("• الصيدليات")
    owners = []
    for email, name, city, address, lat, lng, phone, stock in PHARMACIES:
        owner = register(email, "PHARMACY")
        place = location_of(city, address, lat, lng, phone)
        pharmacy_id = ensure_pharmacy(owner, admin, {"name": name, **place, **HOURS[email]}, pharmacist="د. هبة المصري")
        offered = {i["medication_id"] for i in _ok(Api("pharmacy").as_user(owner).get("/api/v1/inventory", params={"limit": 100}), "قراءة المخزون")}
        for brand, qty, price in stock:
            medication_id = find_medication(admin, brand)["id"]
            if medication_id not in offered:
                stock_item(owner, medication_id, qty, price)
                offered.add(medication_id)
        stock_categories(owner, admin, email, offered)
        owners.append((owner, pharmacy_id))

    email, name, city, address, lat, lng, phone = PENDING
    pending = register(email, "PHARMACY")
    place = location_of(city, address, lat, lng, phone)
    ensure_pharmacy(pending, None, {"name": name, **place, **HOURS[email]})

    print("• المرضى والطلبات")
    ahmad = register("ahmad@gmail.com", "PATIENT")
    ensure_profile(ahmad, {"full_name": "أحمد علي محمد", "gender": "MALE", "date_of_birth": "1988-04-12"})
    sara = register("sara@gmail.com", "PATIENT")
    ensure_profile(sara, {"full_name": "سارة محمود الخطيب", "gender": "FEMALE"})

    (shifa, shifa_id), (noor, noor_id), _ = owners
    med = {b: find_medication(admin, b)["id"] for b in ("Unadol", "Ibuprofen Human", "Glyciphage", "Bisolol", "Lipekim", "Lostamin", "Ocal 1000")}

    if not has_orders(ahmad):
        dispensed = place_order(ahmad, shifa_id, [(med["Glyciphage"], 2), (med["Bisolol"], 1)])
        advance_order(shifa, dispensed["id"], "dispense")   # قبول الصيدلية = صرف
        place_order(ahmad, noor_id, [(med["Lipekim"], 1)])
        place_order(ahmad, shifa_id, [(med["Unadol"], 2)])
    if not has_orders(sara):
        place_order(sara, shifa_id, [(med["Ibuprofen Human"], 1), (med["Unadol"], 1)])
        place_order(sara, shifa_id, [(med["Ocal 1000"], 1)])
        rejected = place_order(sara, noor_id, [(med["Lostamin"], 2)])
        _ok(Api("order").as_user(noor).post(f"/api/v1/pharmacy/orders/{rejected['id']}/reject",
                                           {"reason": "الكمية المطلوبة غير متوفرة حاليًا"}), "رفض طلب")

    print("• الجرعات")
    health = Api("health").as_user(ahmad)
    meds = {}
    for _ in range(60):
        meds = {m["brand_name"]: m for m in _ok(health.get("/api/v1/health/medications"), "قراءة الأدوية")}
        if len(meds) >= 2:
            break
        time.sleep(0.5)
    if not {"Glyciphage", "Bisolol"} <= set(meds):
        raise SystemExit(
            "لم تصل أدوية الصرف إلى السجل الصحي خلال 30 ثانية.\n"
            "الأرجح أن عامل order أو خدمة health متوقفة. نفّذ:\n"
            "    python scripts/dev.py status\n"
            "وراجع var/log/order-worker.log و var/log/health-api.log\n"
            "ثم أعد: python scripts/seed.py  (يكمل من حيث توقف ولا يكرر شيئًا)"
        )
    today = datetime.now(timezone.utc).astimezone(ZoneInfo(TZ)).date()
    glucophage = meds["Glyciphage"]
    if not glucophage.get("open_schedule_id"):
        # جرعة بعد ربع ساعة تُسجَّل الآن مأخوذة (ضمن نافذة التسجيل المبكر)، وجرعتان
        # قادمتان تصلان كتذكير أثناء العرض. جرعات ما قبل إنشاء الجدول لا تُسجَّل (سجل القرارات «ب»).
        taken_time, taken_date = local_hhmm(15)
        times = sorted({taken_time, local_hhmm(35)[0], local_hhmm(240)[0]})
        schedule = _ok(health.post(f"/api/v1/health/medications/{glucophage['id']}/schedules", {
            "start_date": today.isoformat(), "timezone": TZ, "days_of_week": [1, 2, 3, 4, 5, 6, 7],
            "times": [{"time": t, "dose_amount": "1"} for t in times], "instructions": "مع الطعام",
        }), "جدول Glyciphage", 201)
        by_time = {t["time"]: t["id"] for t in schedule["times"]}
        _ok(health.post("/api/v1/health/doses", {"dose_time_id": by_time[taken_time], "scheduled_date": taken_date, "status": "TAKEN"}),
            "تسجيل جرعة", 201)
        _ok(health.patch(f"/api/v1/health/medications/{glucophage['id']}", {"min_quantity": "20"}), "الحد الأدنى")
    if not meds["Bisolol"].get("open_schedule_id"):
        _ok(health.post(f"/api/v1/health/medications/{meds['Bisolol']['id']}/schedules", {
            "start_date": today.isoformat(), "timezone": TZ, "days_of_week": [1, 2, 3, 4, 5, 6, 7],
            "times": [{"time": "09:00", "dose_amount": "1"}],
        }), "جدول Bisolol", 201)

    print("• طلبات للإدارة")
    requests_api = Api("medication")
    if not _ok(requests_api.as_user(ahmad).get("/api/v1/medication-requests"), "قراءة الطلبات"):
        # [قرار المستخدم] دواء ناقص من مريض (مفتوح)، ودواء جديد من صيدلية (مفتوح)، وطلب عولج وطلب رُفض.
        # النظام يتحقق قبل القبول: الناقص هنا غير متوفر في أي صيدلية، والجديد ليس في قائمة الأدوية.
        _ok(requests_api.as_user(ahmad).post("/api/v1/medication-requests", {
            "request_type": "SHORTAGE", "medication_id": find_medication(admin, "Hayamol 500 mg")["id"],
            "note": "بحثت عنه في صيدليات المزة ولم أجده"}), "طلب دواء ناقص", 201)
        _ok(requests_api.as_user(noor).post("/api/v1/medication-requests", {
            "request_type": "NEW_MEDICATION", "medication_name": "Augmentin 1 g", "details": "Amoxicillin + Clavulanic Acid، أقراص",
            "note": "يطلبه المرضى كثيرًا"}), "طلب دواء جديد", 201)
        resolved = _ok(requests_api.as_user(sara).post("/api/v1/medication-requests", {
            "request_type": "SHORTAGE", "medication_id": find_medication(admin, "Unadol Extra")["id"]}), "طلب دواء ناقص", 201)
        _ok(requests_api.as_user(admin).post(f"/api/v1/admin/medication-requests/{resolved['id']}/resolve",
                                             {"reply": "تواصلنا مع الشركة المصنّعة، ويصل الصيدليات خلال أسبوع."}), "معالجة طلب")
        rejected = _ok(requests_api.as_user(shifa).post("/api/v1/medication-requests", {
            "request_type": "NEW_MEDICATION", "medication_name": "Tylenol 500"}), "طلب دواء جديد", 201)
        _ok(requests_api.as_user(admin).post(f"/api/v1/admin/medication-requests/{rejected['id']}/reject",
                                             {"reply": "غير مسجل في سوريا. بديله بنفس المادة (Paracetamol) في المخزون، مثل Unadol."}), "رفض طلب")

    seed_prescriptions_and_messages(admin, ahmad, sara, shifa, shifa_id, noor, noor_id)

    DONE.parent.mkdir(parents=True, exist_ok=True)
    DONE.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
    return print_credentials()


# [قرار المستخدم] صورة الوصفة التجريبية: مكتوب عليها أنها للعرض فقط، بلا عيادة أو طبيب حقيقي.
DEMO_PRESCRIPTION = ROOT / "db" / "demo" / "prescription.jpg"


def send_prescription(patient: User, pharmacy_id: str, note: str | None = None) -> dict[str, Any]:
    """طلب بصورة وصفة (multipart): يصل الصيدلية «بانتظار مراجعة الوصفة»."""
    with open(DEMO_PRESCRIPTION, "rb") as handle:
        response = Api("order").as_user(patient).post(
            "/api/v1/orders/prescriptions",
            data={"pharmacy_id": pharmacy_id, **({"note": note} if note else {})},
            files={"file": ("prescription.jpg", handle, "image/jpeg")},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    return _ok(response, "إرسال وصفة", 201)


def say(user: User, conversation_id: str, body: str) -> None:
    _ok(Api("order").as_user(user).post(f"/api/v1/conversations/{conversation_id}/messages", {"body": body}), "رسالة", 201)


def seed_prescriptions_and_messages(admin: User, ahmad: User, sara: User, shifa: User, shifa_id: str,
                                    noor: User, noor_id: str) -> None:
    """[قرار المستخدم] المرحلة الثالثة: وصفة تنتظر الصيدلية، ووصفة تنتظر موافقة المريض، وجدول جرعات
    اقترحه الصيدلي مع الصرف (في «أدويتي» عند أحمد)، ومحادثتان فيهما رسائل غير مقروءة."""
    print("• الوصفات والرسائل")
    orders = Api("order")
    mine = _ok(orders.as_user(ahmad).get("/api/v1/orders", params={"limit": 100}), "قراءة الطلبات")
    if any(o.get("kind") == "PRESCRIPTION" for o in mine):
        return
    ibuprofen = find_medication(admin, "Ibuprofen Human")["id"]
    unadol = find_medication(admin, "Unadol")["id"]
    plan_twice = {"days_of_week": [1, 2, 3, 4, 5, 6, 7], "times": [{"time": "08:00", "dose_amount": "1"},
                  {"time": "20:00", "dose_amount": "1"}], "duration_days": 5, "instructions": "بعد الأكل"}
    plan_thrice = {"days_of_week": [1, 2, 3, 4, 5, 6, 7], "times": [{"time": "08:00", "dose_amount": "1"},
                   {"time": "14:00", "dose_amount": "1"}, {"time": "20:00", "dose_amount": "1"}],
                   "duration_days": 5, "instructions": "بعد الأكل"}

    # 1) طلب عادي كتب له الصيدلي مواعيد الجرعات ثم صرفه: جدول يعمل في «أدويتي» عند أحمد.
    order = place_order(ahmad, shifa_id, [(ibuprofen, 1)])
    _ok(orders.as_user(shifa).put(f"/api/v1/pharmacy/orders/{order['id']}/items/{order['items'][0]['id']}/dose-plan",
                                  plan_twice), "طريقة الاستعمال")
    advance_order(shifa, order["id"], "dispense")

    # 2) وصفة من أحمد إلى النور: تنتظر أن يقرأها الصيدلي ويختار أدويتها.
    send_prescription(ahmad, noor_id, "وصفة طبيب العائلة. أحتاجها اليوم إن أمكن.")

    # 3) وصفة من سارة إلى الشفاء: الصيدلي اختار ما عنده وعلّم الناقص، والعرض ينتظر موافقتها.
    rx = send_prescription(sara, shifa_id)
    quoted = _ok(orders.as_user(shifa).post(f"/api/v1/pharmacy/orders/{rx['id']}/quote", {
        "items": [{"medication_id": unadol, "quantity": 1}], "missing": ["Lostamin 10 mg", "Augmentin 1 g"]}),
        "عرض الوصفة")
    _ok(orders.as_user(shifa).put(f"/api/v1/pharmacy/orders/{rx['id']}/items/{quoted['items'][0]['id']}/dose-plan",
                                  plan_thrice), "طريقة الاستعمال")

    # 4) الرسائل: محادثة عامة بين أحمد والنور، ومحادثة على وصفة سارة.
    general = _ok(orders.as_user(ahmad).post("/api/v1/conversations", {"pharmacy_id": noor_id}), "محادثة", 200, 201)
    say(ahmad, general["id"], "مرحبًا، هل يتوفر عندكم Augmentin 1 g؟")
    say(noor, general["id"], "للأسف غير متوفر حاليًا، وطلبنا من الإدارة إضافته. وصلتنا صورة وصفتك، ونجهّز لك الباقي.")
    thread = _ok(orders.as_user(shifa).post(f"/api/v1/conversations/for-order/{rx['id']}"), "محادثة طلب", 200, 201)
    say(shifa, thread["id"], "جهّزنا Unadol من وصفتك. Lostamin و Augmentin غير متوفرين عندنا الآن.")

    # الجدول يصل «أدويتي» عبر حدث يوصله عامل order: ننتظره قليلًا حتى يكون العرض كاملًا.
    health = Api("health").as_user(ahmad)
    for _ in range(60):
        meds = _ok(health.get("/api/v1/health/medications"), "قراءة الأدوية")
        if any(m["brand_name"] == "Ibuprofen Human" and m.get("open_schedule_id") for m in meds):
            break
        time.sleep(0.5)
    else:
        print("  تنبيه: جدول الجرعات لم يصل «أدويتي» بعد؛ سيصل حين يوصل عامل order الحدث.")


def print_credentials() -> int:
    accounts = {
        "ADMIN": ADMIN_EMAIL,
        "PATIENT (أحمد علي محمد)": "ahmad@gmail.com",
        "PATIENT (سارة محمود الخطيب)": "sara@gmail.com",
        "PHARMACY (الشفاء)": "alshifa@gmail.com",
        "PHARMACY (النور)": "alnoor@gmail.com",
        "PHARMACY (الحياة)": "alhayat@gmail.com",
        "PHARMACY (الرحمة، بانتظار الاعتماد)": "alrahma@gmail.com",
    }
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps({"password": PASSWORD, "accounts": accounts}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nالحسابات التجريبية (كلمة المرور لكلها: %s)" % PASSWORD)
    for role, email in accounts.items():
        print(f"  {role:<36} {email}")
    return 0

# ================================================================ الأمر

def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--catalog-only", action="store_true", help="الكتالوج وحده، بلا بيانات العرض.")
    args = parser.parse_args()
    from sqlalchemy.exc import OperationalError, ProgrammingError

    print("[الكتالوج]")
    try:
        code = seed_catalog()
    except (OperationalError, ProgrammingError) as exc:
        mysql = getattr(exc.orig, "args", [None])[0]
        if mysql in (1054, 1146):
            # عمود أو جدول ناقص: القاعدة من نسخة أقدم من المشروع، والمخطط ثابت بلا migrations.
            raise SystemExit(
                "قاعدة الكتالوج من نسخة أقدم من المشروع (ينقصها عمود أو جدول).\n"
                "أعد إنشاء القواعد (يمسح بياناتها) ثم أعد هذا الأمر:\n"
                "    python scripts/dev.py down\n"
                "    python scripts/setup.py --reset\n"
                "    python scripts/dev.py up"
            ) from None
        raise SystemExit(
            f"تعذّر الوصول إلى قاعدة الكتالوج (MySQL {mysql}).\n"
            "تأكد أن خدمة MySQL تعمل، وأن التجهيز نُفّذ: python scripts/setup.py"
        ) from None
    if code or args.catalog_only:
        return code
    print("\n[بيانات العرض]")
    return seed_demo()


if __name__ == "__main__":
    sys.exit(main())
