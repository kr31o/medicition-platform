import csv
import sys
import time
import zlib
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from setup import ADMIN_EMAIL, ADMIN_PASSWORD, PENDING_ENV

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data"
sys.path.insert(0, str(ROOT / "backend" / "shared"))
sys.path.insert(0, str(ROOT / "backend" / "medication"))

from medplat.config import database_settings, env_str, platform_settings

DEMO_PASSWORD = "11111111"
DAYS = [1, 2, 3, 4, 5, 6, 7]
TZ = "Asia/Amman"


def seed_catalog():
    from app.models import Medication, OutboxEvent, database
    from app.stock import record_initial
    from medplat.events import record_event
    from medplat.security import actor_of
    from sqlalchemy import select

    actor = actor_of(None)
    with database.transaction() as session, (DATA / "medications.csv").open(encoding="utf-8-sig", newline="") as file:
        known = set(session.execute(select(Medication.brand_name, Medication.strength, Medication.dosage_form)))
        new = []
        for row in csv.DictReader(file):
            identity = (row["brand_name"], row["strength"], row["dosage_form"])
            if identity in known:
                continue
            known.add(identity)
            new.append(Medication(
                brand_name=row["brand_name"], generic_name=row["generic_name"],
                strength=row["strength"], dosage_form=row["dosage_form"], category=row["category"],
                manufacturer=row["manufacturer"] or None, description=row["description"] or None,
                pack_size=Decimal(row["pack_size"]), pack_unit=row["pack_unit"],
            ))
        session.add_all(new)
        session.flush()
        for med in new:
            if med.stock_quantity:
                record_initial(session, med, med.stock_quantity, actor=actor)
            record_event(session, OutboxEvent, event_type="MedicationCreated", aggregate_type="MEDICATION",
                         aggregate_id=med.public_id, payload={
                             "medication_ref": med.public_id, "brand_name": med.brand_name, "actor": actor,
                             "generic_name": med.generic_name, "strength": med.strength, "dosage_form": med.dosage_form,
                         })

    names, categories = {}, {}
    with database.transaction() as session:
        query = select(Medication).where(Medication.is_active.is_(True))
        for med in session.scalars(query.order_by(Medication.brand_name, Medication.strength, Medication.id)):
            names.setdefault(med.brand_name, med.public_id)
            names[f"{med.brand_name} {med.strength}"] = med.public_id
            categories.setdefault(med.category, []).append((med.public_id, med.brand_name, med.strength))
    return names, categories


class Client:

    def __init__(self, email, role):
        self.email = email
        self.http = requests.Session()
        self.http.trust_env = False
        if role == "ADMIN":
            password = ADMIN_PASSWORD
        else:
            password = DEMO_PASSWORD
            self.post("auth", "auth/register", {"account_type": role, "email": email, "password": password}, skip=409)
        result = self.post("auth", "auth/login", {"identifier": email, "password": password})
        self.http.headers["Authorization"] = "Bearer " + result["access_token"]

    def request(self, method, service, path, *, skip=None, **kwargs):
        url = f"{platform_settings().service_urls[service]}/api/v1/{path}"
        response = self.http.request(method, url, timeout=40, allow_redirects=False, **kwargs)
        if response.status_code == skip:
            return None
        if response.status_code not in (200, 201):
            sys.exit(f"تعذّر إكمال بيانات العرض ({service}/{path}، {response.status_code}). {response.text[:300]}")
        return response.json()["data"]

    def get(self, service, path, **kwargs):
        return self.request("GET", service, path, **kwargs)

    def post(self, service, path, body=None, **kwargs):
        return self.request("POST", service, path, json=body, **kwargs)


PHARMACIES = [
    ("alshifa@gmail.com", "صيدلية الشفاء", "دمشق", "المزة، أوتوستراد المزة", 33.5030, 36.2440, "+963944555001",
     [("Unadol", 40, "75"), ("Ibuprofen Human", 25, "90"), ("Ocal 1000", 12, "450"), ("Glyciphage", 30, "150"), ("Bisolol", 18, "280"), ("Respi-cort", 6, "350")]),
    ("alnoor@gmail.com", "صيدلية النور", "دمشق", "شارع بغداد، قرب ساحة التحرير", 33.5205, 36.3010, "+963944555002",
     [("Unadol", 15, "70"), ("Lipekim", 20, "700"), ("Protom", 10, "520"), ("Lostamin", 22, "180"), ("Ibuprofen Human", 4, "85"),
      ("Ultramol Adults", 20, "65")]),
    ("alhayat@gmail.com", "صيدلية الحياة", "جرمانا", "الشارع العام، قرب ساحة السيوف", 33.4841, 36.3489, "+963944555003",
     [("Unadol", 8, "80"), ("Glyciphage", 14, "145"), ("Azitrolyd", 16, "220"), ("Oxyvin", 9, "160"), ("Stati Health", 12, "650")]),
]
EXTRA_PER_CATEGORY = {"alshifa@gmail.com": 3, "alnoor@gmail.com": 2}
PENDING_PHARMACY = ("alrahma@gmail.com", "صيدلية الرحمة", "حمص", "شارع الدبلان", 34.7302, 36.7151, "+963944555004")
HOURS = {
    "alshifa@gmail.com": {"open_24h": True, "closed_days": []},
    "alnoor@gmail.com": {"open_24h": False, "opens_at": "08:30", "closes_at": "23:00", "closed_days": [5]},
    "alhayat@gmail.com": {"open_24h": False, "opens_at": "09:00", "closes_at": "21:00", "closed_days": [5]},
    "alrahma@gmail.com": {"open_24h": False, "opens_at": "09:00", "closes_at": "22:00", "closed_days": [5]},
}


def pharmacy(admin, email, name, city, address, lat, lng, phone):
    owner = Client(email, "PHARMACY")
    base = "pharmacies/me"
    profile = owner.get("pharmacy", base, skip=404)
    if not profile:
        profile = owner.post("pharmacy", base, {
            "name": name, "phone": phone, "city": city, "address_line": address,
            "latitude": f"{lat:.6f}", "longitude": f"{lng:.6f}", **HOURS[email],
        })
    docs = owner.get("pharmacy", f"{base}/documents")
    if not any(d["document_type"] == "PHARMACY_LICENSE" for d in docs):
        owner.post("pharmacy", f"{base}/documents", data={"document_type": "PHARMACY_LICENSE"},
                   files={"file": ("رخصة.pdf", (DATA / "demo-license.pdf").read_bytes())})
    if admin:
        if profile["status"] == "PENDING_APPROVAL":
            path = f"admin/pharmacies/{profile['id']}"
            detail = admin.get("pharmacy", path)
            admin.post("pharmacy", f"{path}/approve", {"review_token": detail["review_token"]})
        if not owner.get("pharmacy", f"{base}/pharmacists"):
            owner.post("pharmacy", f"{base}/pharmacists", {"full_name": "د. هبة المصري"})
    return owner, profile["id"]


def add_inventory(owner, lines, names, categories):
    inventory = {names[brand]: (qty, price) for brand, qty, price in lines}
    count = EXTRA_PER_CATEGORY.get(owner.email, 0)
    for group in categories.values():
        extra = [item for item in group if item[0] not in inventory][:count]
        for ref, brand, strength in extra:
            seed = zlib.crc32(f"{owner.email}:{brand}:{strength}".encode())
            inventory[ref] = (6 + seed % 30, str(60 + (seed // 31) % 85 * 10))
    present = owner.get("pharmacy", "inventory", params={"limit": 100})
    for item in present:
        inventory.pop(item["medication_id"], None)
    if inventory:
        batch = [{"medication_id": ref, "quantity": qty, "unit_price": price}
                 for ref, (qty, price) in inventory.items()]
        owner.post("pharmacy", "inventory/bulk", {"items": batch})


def patient(email, **profile):
    user = Client(email, "PATIENT")
    if not user.get("auth", "patients/me", skip=404):
        user.post("auth", "patients/me", profile)
    return user


def place(user, key, pharmacy_id, *items):
    return user.post("orders", "orders", {
        "pharmacy_id": pharmacy_id,
        "items": [{"medication_id": ref, "quantity": qty} for ref, qty in items],
    }, headers={"Idempotency-Key": f"demo-order-{key}"})


def seed_orders(ahmad, sara, shifa, shifa_id, noor, noor_id, med):
    order = place(ahmad, "1", shifa_id, (med["Glyciphage"], 2), (med["Bisolol"], 1))
    if order["status"] == "PENDING":
        shifa.post("orders", f"pharmacy/orders/{order['id']}/dispense")
    place(ahmad, "2", noor_id, (med["Lipekim"], 1))
    place(ahmad, "3", shifa_id, (med["Unadol"], 2))
    place(sara, "4", shifa_id, (med["Ibuprofen Human"], 1), (med["Unadol"], 1))
    place(sara, "5", shifa_id, (med["Ocal 1000"], 1))
    refused = place(sara, "6", noor_id, (med["Lostamin"], 2))
    if refused["status"] == "PENDING":
        noor.post("orders", f"pharmacy/orders/{refused['id']}/reject", {"reason": "الكمية المطلوبة غير متوفرة حاليًا"})


def wait_for_records(user, *names):
    for _ in range(60):
        records = {m["brand_name"]: m for m in user.get("health", "health/medications")}
        if all(name in records for name in names):
            return records
        time.sleep(0.5)
    sys.exit("لم تصل أدوية الصرف إلى السجل الصحي. راجع عامل الطلبات وخدمة الصحة ثم أعد التشغيل.")


def times(*hours):
    return [{"time": hour, "dose_amount": "1"} for hour in hours]


def seed_patient_schedules(ahmad):
    records = wait_for_records(ahmad, "Glyciphage", "Bisolol")
    now = datetime.now(ZoneInfo(TZ))
    common = {"start_date": now.date().isoformat(), "timezone": TZ, "days_of_week": DAYS}
    first = records["Glyciphage"]
    path = f"health/medications/{first['id']}"
    if not first["open_schedule_id"]:
        doses = [now + timedelta(minutes=delay) for delay in (15, 35, 240)]
        hours = [d.strftime("%H:%M") for d in doses]
        plan = ahmad.post("health", f"{path}/schedules", {
            **common, "times": times(*sorted(hours)), "instructions": "مع الطعام",
        })
        dose = next(t for t in plan["times"] if t["time"][:5] == hours[0])
        ahmad.post("health", "health/doses", {
            "dose_time_id": dose["id"], "scheduled_date": doses[0].date().isoformat(), "status": "TAKEN",
        })
    if first["min_quantity"] is None:
        ahmad.request("PATCH", "health", path, json={"min_quantity": "20"})
    second = records["Bisolol"]
    if not second["open_schedule_id"]:
        ahmad.post("health", f"health/medications/{second['id']}/schedules", {**common, "times": times("09:00")})


def request_once(user, **data):
    for prior in user.get("medication", "medication-requests"):
        if data["request_type"] != prior["request_type"]:
            continue
        if prior["medication"] and prior["medication"]["id"] == data.get("medication_id"):
            return prior
        if prior["medication_name"] and prior["medication_name"] == data.get("medication_name"):
            return prior
    return user.post("medication", "medication-requests", data)


def seed_requests(admin, ahmad, sara, shifa, noor, med):
    request_once(ahmad, request_type="SHORTAGE", medication_id=med["Hayamol 500 mg"],
                 note="بحثت عنه في صيدليات المزة ولم أجده")
    request_once(noor, request_type="NEW_MEDICATION", medication_name="Augmentin 1 g",
                 details="Amoxicillin + Clavulanic Acid، أقراص", note="يطلبه المرضى كثيرًا")
    resolved = request_once(sara, request_type="SHORTAGE", medication_id=med["Unadol Extra"])
    if resolved["status"] == "OPEN":
        admin.post("medication", f"admin/medication-requests/{resolved['id']}/resolve",
                   {"reply": "تواصلنا مع الشركة المصنّعة، ويصل الصيدليات خلال أسبوع."})
    rejected = request_once(shifa, request_type="NEW_MEDICATION", medication_name="Tylenol 500")
    if rejected["status"] == "OPEN":
        admin.post("medication", f"admin/medication-requests/{rejected['id']}/reject",
                   {"reply": "غير مسجل في سوريا. بديله بنفس المادة (Paracetamol) في المخزون، مثل Unadol."})


def prescription(user, pharmacy_id, note=None):
    data = {"pharmacy_id": pharmacy_id}
    if note:
        data["note"] = note
    with (DATA / "prescription.jpg").open("rb") as file:
        return user.post("orders", "orders/prescriptions", data=data,
                         files={"file": ("prescription.jpg", file, "image/jpeg")},
                         headers={"Idempotency-Key": "demo-prescription"})


def propose(owner, order, *hours):
    item = order["items"][0]
    if not item["dose_plan"]:
        path = f"pharmacy/orders/{order['id']}/items/{item['id']}/dose-plan"
        owner.request("PUT", "orders", path, json={
            "days_of_week": DAYS, "times": times(*hours), "duration_days": 5, "instructions": "بعد الأكل",
        })


def say(user, conversation, body):
    path = f"conversations/{conversation['id']}"
    thread = user.get("orders", path)
    if not any(m["mine"] and m["body"] == body for m in thread["messages"]):
        user.post("orders", f"{path}/messages", {"body": body})


def seed_prescriptions(ahmad, sara, shifa, shifa_id, noor, noor_id, med):
    order = place(ahmad, "7", shifa_id, (med["Ibuprofen Human"], 1))
    if order["status"] == "PENDING":
        propose(shifa, order, "08:00", "20:00")
        shifa.post("orders", f"pharmacy/orders/{order['id']}/dispense")

    prescription(ahmad, noor_id, "وصفة طبيب العائلة. أحتاجها اليوم إن أمكن.")
    rx = prescription(sara, shifa_id)
    if rx["status"] == "IN_REVIEW":
        rx = shifa.post("orders", f"pharmacy/orders/{rx['id']}/quote", {
            "items": [{"medication_id": med["Unadol"], "quantity": 1}],
            "missing": ["Lostamin 10 mg", "Augmentin 1 g"],
        })
    if rx["status"] == "QUOTED":
        propose(shifa, rx, "08:00", "14:00", "20:00")

    general = ahmad.post("orders", "conversations", {"pharmacy_id": noor_id})
    say(ahmad, general, "مرحبًا، هل يتوفر عندكم Augmentin 1 g؟")
    say(noor, general, "للأسف غير متوفر حاليًا، وطلبنا من الإدارة إضافته. وصلتنا صورة وصفتك، ونجهّز لك الباقي.")
    thread = shifa.post("orders", f"conversations/for-order/{rx['id']}")
    say(shifa, thread, "جهّزنا Unadol من وصفتك. Lostamin و Augmentin غير متوفرين عندنا الآن.")

    record = wait_for_records(ahmad, "Ibuprofen Human")["Ibuprofen Human"]
    if not record["proposed_schedules"] or record["open_schedule_id"]:
        sys.exit("تعذّر التحقق من بقاء جدول الصيدلي بانتظار موافقة المريض.")


def main():
    if (ROOT / ".env").exists() or not PENDING_ENV.is_file():
        sys.exit("بيانات العرض جزء من التثبيت الجديد فقط.")
    settings = platform_settings()
    if settings.app_env != "local" or database_settings("MEDICATION").host not in ("127.0.0.1", "localhost"):
        sys.exit("بيانات العرض للتثبيت المحلي فقط.")
    for address in settings.service_urls.values():
        url = urlsplit(address)
        if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost") or url.username is not None:
            sys.exit("تتطلب بيانات العرض عناوين خدمات محلية.")
    if env_str("INVENTORY_CURRENCY", "SYP") != "SYP":
        sys.exit("أسعار العرض بالليرة السورية. راجع INVENTORY_CURRENCY في .env.")

    med, categories = seed_catalog()
    admin = Client(ADMIN_EMAIL, "ADMIN")
    owners = []
    for *profile, lines in PHARMACIES:
        owner, ref = pharmacy(admin, *profile)
        add_inventory(owner, lines, med, categories)
        owners.append((owner, ref))
    pharmacy(None, *PENDING_PHARMACY)
    (shifa, shifa_id), (noor, noor_id), _ = owners
    ahmad = patient("ahmad@gmail.com", full_name="أحمد علي محمد", gender="MALE", date_of_birth="1988-04-12")
    sara = patient("sara@gmail.com", full_name="سارة محمود الخطيب", gender="FEMALE")

    seed_orders(ahmad, sara, shifa, shifa_id, noor, noor_id, med)
    seed_patient_schedules(ahmad)
    seed_requests(admin, ahmad, sara, shifa, noor, med)
    seed_prescriptions(ahmad, sara, shifa, shifa_id, noor, noor_id, med)


if __name__ == "__main__":
    try:
        main()
    except requests.RequestException as exc:
        sys.exit(f"تعذّر الاتصال بإحدى الخدمات المحلية. {exc}")
