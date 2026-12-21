بنية النسخة المحلية
==================

ينسّق [run.py](../run.py) مع [runtime.py](../backend/runtime.py) تشغيل الخدمات الست وعمليات الخلفية. تتحقق المنصة من جاهزية الخدمات عبر `/ready` ومن جاهزية بوابة الويب عبر `/config.json`. راجع [التشغيل والمنافذ](RUNNING.md).

يربط [gateway.py](../backend/gateway.py) صفحات [الواجهة](../frontend) بملفاتها، ويوجّه طلبات [API](../api) إلى الخدمات. لكل خدمة حساب مستقل في MySQL وملف SQL يحمل اسمها. يدير [المثبّت](../first/install.py) التجهيز الأول أو النقل من نسخة محلية سابقة.

| الخدمة | المسؤولية | القاعدة |
|---|---|---|
| [auth](../backend/auth) | تسجيل الدخول والحسابات وملفات المرضى | [auth](../database/auth.sql) |
| [pharmacy](../backend/pharmacy) | الصيدليات والمخزون | [pharmacy](../database/pharmacy.sql) |
| [medication](../backend/medication) | دليل الأدوية ومخزون الإدارة | [medication](../database/medication.sql) |
| [orders](../backend/orders) | الطلبات والوصفات والمحادثات | [orders](../database/orders.sql) |
| [health](../backend/health) | سجلات الأدوية والجرعات وموافقة المريض على الجدول | [health](../database/health.sql) |
| [notification](../backend/notification) | الإشعارات | [notification](../database/notification.sql) |
