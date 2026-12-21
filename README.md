إدارة الأدوية والصيدليات
========================

مشروع تخرّج يربط المريض بالصيدلية. يبحث المريض عن دواء وبدائله، ويقارن الأسعار، ويرسل طلبًا أو وصفة. تدير الصيدلية المخزون وتصرف الطلبات، ويشرف المدير على دليل الأدوية واعتماد الصيدليات. عند الصرف يُضاف الدواء إلى سجل المريض، وينتظر جدول الجرعات المقترح موافقته قبل التفعيل.

[التثبيت والتشغيل ونقل البيانات](docs/RUNNING.md) · [توزيع العمل وإدارة الإصدارات](docs/SCM.md)

التشغيل المحلي
--------------

تحتاج إلى Python 3.11 أو 3.12 وخادم MySQL 8.0.16 أو أحدث. بعد [تجهيز النسخة للمرة الأولى](docs/RUNNING.md)، شغّل المنصة من مجلد المشروع في PowerShell.

```powershell
.\.venv\Scripts\python.exe run.py
```

تظهر الخدمات الست ومنافذها، ثم رابط الموقع. افتح الرابط الأخير واترك النافذة مفتوحة. للإيقاف اضغط `Ctrl+C`.

تتبّع وظيفة في الكود
--------------------

تتوزع [الواجهات](frontend) و[طلبات API](api) حسب دور المستخدم. تعمل [الخدمات](backend) باستخدام Flask وSQLAlchemy، ولكل خدمة [قاعدة MySQL مستقلة](database).

لتتبّع تعديل حدّ التنبيه في مخزون الصيدلية، افتح الملفات بالترتيب.

1. [صفحة المخزون](frontend/pharmacy/inventory/inventory.html) و[معالجة التعديل](frontend/pharmacy/inventory/item-settings.js).
2. [طلب التحديث](api/pharmacy/inventory.js) عبر `inventory.update`.
3. [مسار الطلب](backend/pharmacy/app/pharmacy_inventory.py) و[تنفيذ التعديل](backend/pharmacy/app/stock.py).
4. [نموذج البيانات](backend/pharmacy/app/models.py) و[جدول المخزون](database/pharmacy.sql) في الحقل `pharmacy_inventory.low_stock_threshold`.

يفحص [Source validation](.github/workflows/source-validation.yml) صياغة ملفات Python وJavaScript فقط. يتطلب التحقق من سلوك التطبيق تشغيله واختبار وظائفه.
