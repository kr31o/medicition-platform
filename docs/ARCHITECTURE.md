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

يُحفظ الشرح التالي لتوثيق النسخة السابقة. تعود المسارات والأوامر والقرارات الواردة فيه إلى تلك النسخة.

# معمارية النسخة السابقة

هذه الوثيقة تشرح **كيف** بُني النظام ولماذا. القرارات بتفاصيلها وبدائلها في
`DECISION_LOG.md`، والجداول في `db/medplat_schema.sql`، والمسارات في رأس `routes.py` لكل خدمة.

## 1. الصورة الكلية

```mermaid
flowchart LR
    UI["الواجهة<br/>HTML + CSS + JS (RTL)"] -->|"/api/v1/*<br/>Bearer JWT"| GW["scripts/web.py<br/>الصفحات + توجيه بالمسار"]
    GW --> AUTH["auth :5001<br/>الحسابات + ملف المريض"]
    GW --> PH["pharmacy :5003<br/>الصيدليات + المخزون"]
    GW --> MED[medication :5004]
    GW --> ORD[order :5006]
    GW --> HLT[health :5007]
    GW --> NOT[notification :5009]

    ORD -. "internal HTTP" .-> AUTH & PH & MED
    PH -. "حساب صاحب الصيدلية" .-> AUTH
    PH -. "الأسماء والبدائل" .-> MED
    MED -. "اسم صاحب الطلب" .-> AUTH & PH
    NOT -. "اسم الدواء" .-> MED
    PH -. "مطابقة الخصومات" .-> ORD

    AUTH & PH & MED & ORD & HLT == "outbox ← POST /internal/v1/events" ==> NOT
    ORD == "outbox ← POST /internal/v1/events" ==> HLT
```

- **6 خدمات، 6 قواعد** (سجل التدقيق حُذف بقرار صاحب المشروع، DECISION_LOG «د»؛ وملف المريض دُمج في auth،
  والمخزون في pharmacy، وملخص الالتزام حُذف، «ز»). كل خدمة تملك قاعدتها وحدها (`svc_<name>` بصلاحيات
  DML فقط)، ولا مفتاح أجنبي يعبر قاعدتين (BR-008). المراجع بين الخدمات
  UUID عامة (`CHAR(36)`)، والأرقام الداخلية لا تخرج من الخدمة أبدًا.
- **عمليتان لكل خدمة من ملف واحد:** `main.py api` يخدم الـ API (وفي health و notification يستقبل الأحداث
  أيضًا)، و`main.py worker` يوصّل أحداث الـ outbox ويشغّل المهام الدورية. انهيار أحدهما لا يوقف الآخر.
  notification بلا عامل: لا تنشر أحداثًا ولا مهام دورية لها.
- **الحزمة المشتركة `medplat`** تحمل ما يجب أن يكون واحدًا في كل الخدمات:
  التحقق من JWT، تحقق المدخلات، شكل الخطأ، request id، outbox/inbox وتوصيل الأحداث،
  ضبط الإعدادات، والصياغة العربية. لا منطق أعمال فيها.

## 2. الاتصال المتزامن (HTTP داخلي)

يُستعمل فقط حين يحتاج المستدعي الجواب **الآن** ليقرر:

| من | إلى | لماذا |
|---|---|---|
| order | auth | هل للمريض ملف؟ (اسمه لطابور الصيدلية) |
| order | pharmacy | هل الصيدلية معتمدة؟ ومن مالكها؟ والسعر الحالي من المخزون (quote)، ثم الخصم والتراجع عند الصرف |
| order | medication | لقطة اسم الدواء وشكله وحجم علبته |
| pharmacy | medication | أسماء أدوية المخزون، الدواء موجود ونشط؟ البحث بالاسم؛ وبدائل دواء بنفس التركيبة، أو بدائل ما يطابق نص بحث المريض [قرار المستخدم] |
| pharmacy | order | المطابقة: هل التزم طلبٌ بهذا الخصم؟ (دفعات حتى 500) |
| pharmacy | auth | بريد صاحب الصيدلية وهاتفه لصفحة الأدمن |
| medication | auth، pharmacy | اسم صاحب طلب للإدارة لحظة إرساله [قرار المستخدم] |
| notification | medication | اسم الدواء لنص الإشعار (أفضل جهد: بدونه يُرسل الإشعار بلا الاسم) |
| order و medication | pharmacy | تحديد الـ tenant من الـ token (مخزَّن 15 ثانية). pharmacy نفسها تقرؤه من قاعدتها مباشرة |

ما كان استدعاءً بين خدمتين وصار داخل خدمة واحدة بعد الدمج [قرار المستخدم، «ز»]: توفر الدواء في الصيدليات
القريبة وما تعرضه صيدلية (pharmacy تقرأ مخزونها مباشرة بدل `/internal/v1/availability` و `/offers`)، واسم
المريض في قائمة الأدمن (auth تقرأ جدول `patients` في قاعدتها بدل سؤال patient).

المسارات `/internal/v1/...` محمية برأس `X-Internal-Token` (مقارنة
`hmac.compare_digest`) ولا تمر عبر البوابة. كل استدعاء يحمل `X-Request-ID`
الأصلي، فيُتتبع الطلب الواحد عبر الخدمات. انقطاع الخدمة المستدعاة يرجع
`503 SERVICE_UNAVAILABLE` لا 500.

## 3. الأحداث (توصيل مباشر بلا وسيط رسائل)

[قرار المستخدم، بموافقة المشرف] حُذف RabbitMQ (DECISION_LOG «ك»). الـ Outbox والـ Inbox بقيا كما هما، وصار
عامل الخدمة الناشرة يوصّل كل حدث بنفسه إلى كل خدمة مشتركة فيه عبر مسار داخلي واحد.

### 3.1 المسار

```mermaid
sequenceDiagram
    participant S as خدمة (مثلاً order)
    participant DB as قاعدتها
    participant W as worker الخدمة
    participant C as المستقبِل (مثلاً health)
    participant CDB as قاعدة المستقبِل
    S->>DB: BEGIN — تغيير الحالة + صف outbox_events — COMMIT
    W->>DB: صفوف PENDING بالترتيب (قراءة بلا قفل)
    W->>C: POST /internal/v1/events (X-Internal-Token) لكل مشترك في الحدث
    C->>CDB: BEGIN — inbox_events (event_id فريد) + الأثر — COMMIT
    C-->>W: 200 processed (أو duplicate)
    W->>DB: PUBLISHED حين يستلمه كل المشتركين
```

- **من يشترك في ماذا** مكتوب في مكان واحد: `SUBSCRIPTIONS` في `medplat/events.py` (`*` كلمة واحدة،
  `#` أي عدد). حدث بلا مشترك (مثل `UserLoggedIn`) يُعلَّم PUBLISHED فورًا.
- **Outbox (BR-022):** الحدث يُكتب في نفس transaction التغيير، فلا تغيير بلا حدثه. العامل لا يمسك
  transaction ولا قفلًا أثناء الإرسال: يقرأ الصفوف المعلقة، يرسل، ثم يعلّم ما وصل.
- **كل مشترك وحده:** توقف health لا يؤخر إشعارات notification. ما استلمته خدمة يُحفظ في ذاكرة العامل
  فلا يُرسل لها ثانية؛ وإن أُعيد بعد إعادة تشغيل العامل فالـ Inbox عندها يتجاهله.
- **خدمة متوقفة لا تُفقد حدثًا:** لا رد أو `503` (قاعدتها غير متاحة) = يبقى الحدث PENDING **بلا عدّ
  محاولة**، ويُعاد في الدورة التالية (كل ثانية) حتى تعود الخدمة، ويُكتب في سجل العامل سطر واحد عند
  التوقف («unreachable») وآخر عند العودة. مثبت بإيقاف notification ثم health فعليًا أثناء الصرف والتسجيل.
  الـ API نفسها لا تحتاج المستقبِلين لتعمل.
- **Inbox (BR-023):** المستهلك يسجل `event_id` بقيد فريد في نفس transaction
  الأثر. التسليم المكرر يصطدم بالقيد فيُتجاهل. وحيث يمكن لنسختين مختلفتي
  المعرّف أن تحملا نفس الحقيقة، قيد فريد على مفتاح العمل نفسه (مثلاً
  `order_item_ref` في سجل الحصول) يغلق الثغرة.
- **معرّفات حتمية:** أحداث المهام الدورية (`DoseDue`)
  معرّفها uuid5 من الجرعة، فتشغيل المهمة مرتين لا يرسل تذكيرين.
- **بدل الرسائل الميتة:** حدث يرفضه المستقبِل (رد غير 2xx وغير 503، أي عيب في الحدث أو في معالجته)
  تُحسب عليه محاولة بانتظار يتضاعف حتى دقيقة، وبعد 10 محاولات يصير FAILED ومعه سبب الرفض في
  `last_error`، فلا يدور بلا نهاية ولا يوقف ما بعده.

### 3.2 من يستمع لماذا

| المستقبِل | الأحداث | الأثر |
|---|---|---|
| health | `order.OrderDispensed`، `order.OrderItemDosePlanned` | الدواء يدخل سجل المريض بكميته بالوحدات (UC-HLT-01)، ومعه جدول مقترح إن كتب الصيدلي طريقة الاستعمال؛ أو جدول مقترح جديد لطريقة كُتبت بعد الصرف [قرار المستخدم] |
| notification | `auth.UserRegistered`، `auth.UserSuspended`، `auth.UserReactivated`، `order.*`، `pharmacy.PharmacyStatusChanged`، `pharmacy.InventoryLowStock`، `health.DoseDue`، `health.MedicationRunningLow`، `health.DoseScheduleProposed`، `medication.MedicationRequestAnswered` | إشعار عربي للمستفيد |

الأحداث المنشورة: auth (`UserRegistered`, `UserLoggedIn`, `UserLoggedOut`,
`RefreshTokenReuseDetected`, `UserSuspended`, `UserReactivated`, `PatientProfileCreated/Updated`)، pharmacy
(`PharmacyRegistered`, `PharmacyProfileUpdated`, `PharmacyStatusChanged`,
`PharmacyDocumentUploaded/Deleted`, `PharmacistAdded/Updated`، ومن المخزون `InventoryItemCreated/Updated`,
`StockAdjusted`, `StockDeducted`, `StockDeductionReversed`, `InventoryLowStock`)، medication (`MedicationCreated/Updated`,
`MedicationRequestCreated`, `MedicationRequestAnswered`)، order (حدث لكل حالة من
`OrderCreated` إلى `OrderDispensed`، و[قرار المستخدم] `OrderQuoted` و `OrderQuoteApproved` للوصفة،
و `OrderItemDosePlanned` و `MessageSent`)، health (`PatientMedicationAdded`, `PatientMedicationReplenished`,
`DosageScheduleCreated/StatusChanged`, `DoseScheduleProposed`, `DoseRecorded`, `DoseDue`,
`MedicationRunningLow`).

## 4. الطلب وبروتوكول الصرف (سجل القرارات «ب»)

### 4.1 آلة الحالات (§11.1 مبسّطة، قرار «د»)

```mermaid
stateDiagram-v2
    [*] --> PENDING: المريض ينشئ (Idempotency-Key)
    [*] --> IN_REVIEW: المريض يرسل صورة وصفة
    IN_REVIEW --> QUOTED: الصيدلي يختار الأدوية من مخزونه ويعلّم الناقص
    QUOTED --> PENDING: المريض يوافق على العرض
    PENDING --> DISPENSED: الصيدلية «تقبل وتصرف» + خصم المخزون
    IN_REVIEW --> REJECTED: الصيدلية ترفض (سبب إلزامي)
    QUOTED --> REJECTED
    PENDING --> REJECTED
    IN_REVIEW --> CANCELLED: المريض يلغي (رفض العرض إلغاء)
    QUOTED --> CANCELLED
    PENDING --> CANCELLED
    DISPENSED --> [*]
```

القبول هو الصرف: لا `APPROVED` ولا `PREPARING` ولا `READY`. الخصم يبقى لحظة `DISPENSED` (BR-012).
طلب الوصفة [قرار المستخدم، «د»] (`kind = PRESCRIPTION`) يبدأ بلا أصناف؛ قيد CHECK يمنع `IN_REVIEW` و `QUOTED`
لغيره. العرض لا يخصم ولا يحجز، والكمية تُفحص مرة عند العرض ومرة عند الصرف.

كل انتقال على صف الطلب مقفولًا (`SELECT … FOR UPDATE`) مع تحقق من حالته الحالية
(الصرف وحده بـ UPDATE شرطي، انظر 4.2)، ويكتب
صفًا في `order_status_history` (لا UPDATE ولا DELETE عليه لحساب الخدمة) وحدثًا
في الـ outbox، في transaction واحدة. قيد CHECK في القاعدة يمنع `DISPENSED` بلا
مرجع خصم حتى لو كُتب SQL مباشرة.

### 4.2 الصرف عبر قاعدتين

المواصفة (§11.2) ترسم الخصم والصرف في transaction واحدة، وهذا مستحيل لأن
المخزون (في pharmacy) والطلب (في order) في قاعدتين. البديل ثلاث مراحل بتعويض:

```mermaid
sequenceDiagram
    participant P as الصيدلية
    participant O as order
    participant I as pharmacy (المخزون)
    P->>O: POST /dispense
    O->>O: 1) الحجز: UPDATE شرطي بساعة MySQL<br/>(PENDING ولا محاولة حية) → attempt_ref
    O->>I: 2) الخصم الذري (Idempotency-Key = attempt_ref)<br/>quantity >= requested لكل سطر أو لا شيء
    alt نقص مخزون
        I-->>O: 409 INSUFFICIENT_STOCK
        O->>O: تحرير المحاولة — الطلب يبقى PENDING
    else نجح
        I-->>O: 201
        O->>O: 3) الالتزام: UPDATE شرطي<br/>(محاولتنا ما زالت الحية وعمرها < 120 ث) → DISPENSED
        alt فشل الالتزام
            O->>O: هل التزم فعلًا؟ (قد يكون COMMIT وصل ثم انقطع الرد)
            O->>I: إن لم يلتزم: التراجع عن الخصم
        end
    end
    Note over I: مهمة المطابقة كل 5 دقائق: خصم عمره 10 د – 24 س<br/>بلا طلب ملتزم ولا محاولة حية → يُعاد تلقائيًا
```

الضمانات المثبتة باختبارات فعلية عبر HTTP:

- صرفان متزامنان لنفس الطلب → واحد ينجح، والمخزون خُصم مرة واحدة.
- pharmacy متوقفة أثناء الصرف → 503، الطلب يبقى PENDING، ولا خصم.
- خصم يتيم (كأن order انهارت بعد الخصم) → المطابقة تعيده، ولا تمس خصم طلب
  مصروف.

وفي المخزون: 10 خصومات متزامنة على 5 علب → 5 تنجح، والكمية 0 لا سالبة.

## 5. الأمن

| الطبقة | التنفيذ |
|---|---|
| كلمات المرور | Argon2id؛ لا تُخزَّن ولا تُسجَّل نصًا |
| الجلسة | access JWT بـ RS256 لمدة 15 دقيقة (iss/aud/exp/nbf/jti)؛ كل خدمة تتحقق منه محليًا بالمفتاح العام. refresh token معتم يُخزَّن SHA-256 فقط، يدوَّر مع كل استعمال، وإعادة استعمال قديم تلغي العائلة كلها |
| حدود المحاولات | الدخول والتسجيل وتجديد الجلسة: حد لكل IP ولكل معرّف في نوافذ زمنية، في MySQL (`auth_rate_limits`) بعبارة ذرية واحدة؛ المفتاح HMAC بـ `RATE_LIMIT_PEPPER` فلا يُخزَّن بريد ولا IP كنص |
| منع التعداد | الدخول بكلمة مرور خاطئة وبمعرّف غير موجود يرد الخطأ نفسه بالكلفة نفسها (§10.5) |
| الأدوار | `@require_auth(role)` على كل مسار؛ مسح آلي طرق كل مسار في كل خدمة بلا token وبدور خاطئ |
| الـ tenant | من الـ token (pharmacy من قاعدتها، والبقية بسؤالها)، لا من جسم الطلب؛ حقل `pharmacy_id` من العميل مرفوض صراحة |
| المدخلات | عقد صارم: حقل مجهول → 422، كل الأخطاء معًا، نصوص NFC بلا surrogates، أرقام منتهية فقط، بريد ASCII، حد حجم 64KB (5MB لرفع الوثائق مع فحص المحتوى لا الامتداد) |
| القاعدة | لا root وقت التشغيل؛ `svc_*` بصلاحيات DML على جداولها فقط، والسجلات التاريخية الأربعة (حالة الصيدلية، حركات المخزون، حالة الطلب، سجل حصول المريض) SELECT/INSERT فقط |
| الخصوصية | موقع المريض لا يُخزَّن ولا يظهر في سجل الوصول؛ الأدمن يرى من المريض بيانات حسابه فقط؛ الأخطاء لا تكشف قيم SQL. خدمة الطريق الخارجية ترى إحداثيات المريض والصيدلية من المتصفح مباشرة (§6) |
| الاستجابات | `Cache-Control: no-store` لكل `/api/` و `/internal/` (بيانات شخصية وصحية)، ومنها المصادقة وملف المريض وصور الوصفات؛ `nosniff` للتنزيلات |
| الوصفة والرسائل [قرار المستخدم] | صورة الوصفة على القرص باسم UUID ونوعها من محتواها، يفتحها صاحبها والصيدلية المرسلة إليها فقط (لا الأدمن). المحادثة لطرفيها فقط، والرسائل إضافة فقط (`svc_order` بلا UPDATE ولا DELETE عليها)، وحد 20 رسالة في الدقيقة |
| عنوان العميل | حدود كل IP تقرأ `X-Forwarded-For` من `TRUSTED_PROXY_HOPS` وسيطًا فقط (البوابة) |
| إيقاف الحساب | الأدمن يوقف حساب مريض بسبب مكتوب: الحالة `SUSPENDED` وإلغاء كل جلساته في transaction واحدة، والدخول بعدها 403 `ACCOUNT_SUSPENDED` مع السبب (بعد كلمة مرور صحيحة فقط). رمز الوصول الذي بيده يبقى حتى ينتهي (15 دقيقة) لأن الخدمات تتحقق منه محليًا |

## 6. الواجهة

- **بلا إطار عمل ولا بناء:** HTML و CSS و JavaScript فقط. صفحة HTML لكل شاشة في `frontend/html/`
  (شكلها الثابت)، وملف JavaScript بالاسم نفسه في `frontend/js/` (البيانات والضغطات)، والمشترك في
  `frontend/js/shared/`. ملفات ES modules يحمّلها المتصفح كما هي (`<script type="module">`).
- **البوابة `scripts/web.py`:** مكتبة Python القياسية. تحوّل الرابط إلى صفحة (`/patient/orders` ←
  `html/patient/orders.html`، وصفحة واحدة لكل نوع تفاصيل تقرأ المعرّف من الرابط)، تقدّم `css/` و `js/`
  و `fonts/` و `vendor/`، توجّه `/api/v1/...` للخدمة المالكة مع `X-Forwarded-For`، و `/config.json`
  بقيم من `.env` (العملة، خدمة الطريق، ومصدر بلاط الخريطة). المسار غير المعروف صفحة 404، وروابط الصفحات
  التي دُمجت (`MOVED`) تحويل 302 إلى مكانها الجديد بمعاملاتها.
- **24 صفحة [قرار المستخدم، «ك»]:** صفحة لما يُفعل لا لما يُعرض فقط. الجرعات في رئيسية المريض، والصيدليات
  تبويب في البحث (`directory.js`)، وتفاصيل الدواء لوحة في «أدويتي» (`medication-detail.js`، والرابط
  `/patient/medications/<id>` يحفظ الاختيار بـ `history.pushState`)، وطلبات الإدارة في ملف المريض، ورئيسية
  الصيدلية هي «الطلبات» وتنبيهاتها فوقها، والصيادلة في «ملف الصيدلية». لا بطاقات أرقام ولا أزرار مكررة لما
  في القائمة.
- **الإطار والدور:** كل صفحة تستدعي `startPage(الدور)` من `layout.js`: يتأكد من الجلسة (وإلا صفحة الدخول،
  ثم العودة للصفحة نفسها) ومن الدور (وإلا رئيسية دوره)، ثم يبني القائمة والشريط العلوي والجرس. الصفحة
  مخفية حتى ينتهي ذلك.
- **الجلسة:** رمزا الدخول والتجديد في localStorage، فتشترك فيها الصفحات والتبويبات. التجديد مرة واحدة
  بين التبويبات (Web Locks)، والخروج من تبويب يحذف الرمزين فتنتقل البقية لصفحة الدخول (حدث `storage`).
- **الأمان في الصفحة:** كل HTML يُبنى بـ ``html`…` `` (`dom.js`) الذي يهرّب كل قيمة، فنص كتبه مستخدم
  (اسم، ملاحظة، سبب) لا يصير HTML.
- **الطلب:** مفتاح Idempotency ثابت لكل نافذة طلب، فإعادة الضغط أو إعادة الإرسال لا تنشئ طلبين.
- **التصميم [قرار المستخدم: «أخضر الصيدلية»]:** ثلاثة ملفات CSS، والألوان والزوايا والحركات متغيرات في
  `css/base.css`: أخضر الصيدليات الغامق (`--green-600` = `#0e5c47`) لونًا أساسيًا، وذهبي (`--amber-500`) للتنبيهات
  وما ينتظر و«الأقرب»، وأزرار بزوايا 12px، وبطاقات بإطار رفيع وظل خفيف. الجداول بطاقات على الجوال، ولوحة
  «أدويتي» عمودان حين تتسع هي (container query)، والحركات تتوقف مع `prefers-reduced-motion`. الخطوط ومكتبة
  الخريطة ملفات داخل المشروع.
- **دوام الصيدلية [قرار المستخدم، «ك»]:** أربعة أعمدة في `pharmacies` (`opens_at`، `closes_at`، `open_24h`،
  `closed_days` بتًا لكل يوم ISO) مع قيدين CHECK. `app/hours.py` يحسب `open_now` (مفتوحة؟ ومتى تتغير: الوقت وبعد
  كم يوم) بتوقيت `PHARMACY_TIMEZONE`، والدوام العابر لمنتصف الليل يُحسب لليوم الذي بدأ فيه. يصل في كل عرض عام
  للصيدلية (البحث القريب، الدليل، صفحتها)، والواجهة تكتبه (`js/shared/hours.js`). للعرض فقط: الطلب من صيدلية
  مغلقة مسموح. «الأقرب» في نتائج البحث أول صيدلية مفتوحة الآن بعد الترتيب بالمسافة.
- **العربية:** الصفحة كلها `dir="rtl"` والتخطيط بخصائص CSS المنطقية (`inline-start/end`)، وتمييز العدد
  العربي (علبة، علبتان، 3 علب، 11 علبة) في الواجهة والإشعارات. الخريطة والأرقام اللاتينية داخل `dir="ltr"`.
- **الصيدليات للمريض [إضافة]:** دليل كل الصيدليات المعتمدة مرتبة بالبعد عن نقطة المريض
  (`GET /api/v1/pharmacies`)، وصفحة الصيدلية بموقعها وبُعدها وأدويتها
  (`GET /api/v1/pharmacies/<id>/medications`): pharmacy تتحقق أن الصيدلية معتمدة وتقرأ من مخزونها
  (`stock.offers`) الظاهر للمرضى **المتوفر الآن فقط** بسعره دون الكمية ← medication الأسماء.
- **البدائل بنفس التركيبة [قرار المستخدم، «هـ»]:** `medications.composition_key` بصمة المواد وكمياتها والشكل
  ونوع التحرر (`services/medication-service/app/composition.py`)، تُحسب عند كل حفظ. البحث:
  `GET /api/v1/pharmacies/nearby/alternatives` ← medication (`/internal/v1/medications/alternatives`) البدائل ←
  مخزون كل الصيدليات ← أقرب 3 صيدليات متوفرة لكل بديل، مع العدد الكلي المتوفر.
  صفحة الصيدلية: مع كل بحث بالاسم تضيف pharmacy للنتيجة `alternatives` (بدائل ما يطابق النص، المتوفرة في
  هذه الصيدلية وليست في النتيجة نفسها، `stock.offers` بـ `medication_refs`). تعذّرها لا يُفشل النتيجة.
  **البدائل في القوائم:** `GET /api/v1/medications?with_alternatives=true` يضع مع كل نتيجة `alternatives`
  (`catalog.alternatives_of` بطلب واحد للصفحة كلها)، و `GET /api/v1/inventory?q=…&with_alternatives=true` يضع في
  `meta.alternatives` بدائل ما يطابق النص الموجودة في مخزون الصيدلية نفسها (`[{medication, items}]`، عبر
  medication `/internal/v1/medications/alternatives`). الواجهة ترسمها سطورًا «بديل لـ …» تحت الدواء (`alternativeOf` في `shared/medication.js`)؛ وفي
  البحث و«إضافة أدوية» يرتّبها `withAlternatives`: أول 4 لكل دواء ثم «عرض كل بدائل …».
- **طلبات للإدارة [قرار المستخدم، «و»]:** جدول `medication_requests` في medication_db
  (`/api/v1/medication-requests` للمريض والصيدلية، و `/api/v1/admin/medication-requests` للأدمن). الرد
  `MedicationRequestAnswered` ← notification ← إشعار يفتح صفحة «طلبات للإدارة» عند صاحبه.
- **الوصفة بالصورة [قرار المستخدم، «د»]:** `POST /api/v1/orders/prescriptions` (multipart) ← order تحفظ الصورة
  في `var/uploads/prescriptions` وطلبًا بحالة `IN_REVIEW` (`prescriptions.py`). الصيدلي يقرأ الصورة ويبني العرض في
  الصفحة بالبحث في مخزونه (`GET /api/v1/inventory`)، ثم `POST /api/v1/pharmacy/orders/<id>/quote` ← order تأخذ اللقطات
  والأسعار كما في إنشاء الطلب. المريض `POST /api/v1/orders/<id>/approve`، ثم الصرف المعتاد (4.2). لا قراءة آلية للصورة.
- **طريقة الاستعمال والجدول المقترح [قرار المستخدم، «د»]:** الصيدلي يكتبها على صنف الطلب
  (`PUT /api/v1/pharmacy/orders/<id>/items/<item>/dose-plan`، عمود `order_items.dose_plan`، `dose_plans.py`). تصل health
  مع `OrderDispensed`، أو بـ `OrderItemDosePlanned` إن كُتبت بعد الصرف، فتنشئ جدولًا بحالة `PROPOSED` (`schedules.propose`):
  لا تذكير ولا جرعات حتى يفعّله المريض (`PATCH /api/v1/health/schedules/<id>` بـ `ACTIVE`، و `replace_open` لإنهاء جدوله
  المفتوح) أو يتجاهله (`DISMISSED`).
- **الرسائل [قرار المستخدم، «ب»]:** `conversations` و `messages` في order_db (`conversations.py`، `/api/v1/conversations`).
  الواجهة (`js/shared/chat.js`) تطلب الجديد كل 5 ثوانٍ (`?after=`)، وتعلّم المحادثة مقروءة عند فتحها، وعدد غير المقروء بجانب
  «الرسائل» في القائمة. `MessageSent` ← notification ← إشعار واحد غير مقروء لكل محادثة يُحدَّث بآخر رسالة.
- **مسافة الطريق [خارجي، قرار «هـ»]:** المتصفح يسأل خدمة OSRM مباشرة (`js/shared/routing.js`): أقصر طريق
  لصفحة الصيدلية (يُرسم على الخريطة)، ومصفوفة مسافات للدليل ونتائج البحث يُعاد بها ترتيب الصفحة. الخادم لا
  يشارك: يختار الخادم أقرب 50 صيدلية يتوفر فيها الدواء بالخط المستقيم (`ST_Distance_Sphere`) بلا حد للمسافة.
  إن لم ترد الخدمة عُرض الخط المستقيم معلَّمًا.
- **إدارة الأدمن [إضافة، قرار «و»]:** «الصيدليات» بكل حالاتها مع حساب صاحبها (pharmacy تسأل auth
  داخليًا)، و«المرضى» (`/api/v1/auth/admin/patients` في auth، والاسم من جدول `patients` في القاعدة نفسها) مع الإيقاف
  بسبب وإعادة التفعيل. [قرار المستخدم، «ك»] لا صفحة طلبات للأدمن ولا لوحة أرقام: حُذفت مساراتها
  `/api/v1/admin/orders` من order، والطلبات بين المريض والصيدلية وحدهما.
- **تصنيفات الأدوية [إضافة]:** قائمة ثابتة من 14 تصنيفًا في `medications.category` (CHECK). المخزون لا
  يخزّن التصنيف: يسأل الكتالوج عن معرّفات أدوية التصنيف ثم يصفّي بها.
- **موقع المريض [قرار «هـ»]:** يحدده المتصفح تلقائيًا (`js/shared/location.js`)، وإن فشل يضغط المريض على
  الخريطة. لا مسافات قبل أن يُعرف الموقع. لا يُرسل للحفظ في الخادم (BR-006)، ويبقى لهذا التبويب فقط
  (sessionStorage) ويُمحى بإغلاقه أو بالخروج.
- **موقع الصيدلية بلا Google:** الصيدلي يختار مدينته من قائمة المدن السورية (`js/shared/places.js`) ثم يضع
  **نقطة صيدليته الخاصة** (إلزامية): بالضغط على الخريطة وسحب الدبوس، أو من GPS الجهاز، أو بلصق الإحداثيات أو
  رابط الموقع. خريطة لم تُحمَّل صورها لا تستقبل الضغط، ويبقى اللصق طريقًا يعمل بلا إنترنت.
- **الأخطاء:** كل خطأ من الخادم يُعرض بالعربية حسب `error.code` (`text.js`)، وأخطاء الحقول تحت الحقل
  نفسه. انقطاع الشبكة خطأ موحد `NETWORK_ERROR`، وخدمة متوقفة يردها `web.py` بـ `SERVICE_UNAVAILABLE`.

## 7. المهام الدورية

| الخدمة | المهمة | الفترة |
|---|---|---|
| كل خدمة ناشرة | توصيل الـ outbox إلى المشتركين | كل ثانية حين لا جديد |
| health | تذكير الجرعات المستحقة (`DoseDue`) | دورية |
| health | تعليم الجرعات الفائتة بعد 60 دقيقة سماح | دورية |
| pharmacy | مطابقة الخصومات اليتيمة | كل 5 دقائق |

كل مهمة idempotent: تشغيلها مرتين، أو عاملان معًا بالخطأ، لا يضاعف أثرها.
