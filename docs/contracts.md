# العقود بين أجزاء المشروع

ثُبِّت هذا العقد في 5 كانون الأول 2026. لا يتغير إلا بعد موافقة الفريق كله في المجموعة.

## 1. MQTT (بين ESP32 والبوابة)

الوسيط (broker) هو Mosquitto على Raspberry Pi، على المنفذ 1883. الأقسام هي `1` و`2`.

| الموضوع (topic) | الاتجاه | متى | المحتوى (JSON) |
|---|---|---|---|
| `flockguard/<section>/readings` | من ESP32 إلى البوابة | كل 60 ثانية | `{"temp":24.1,"rh":62,"co2":1800,"nh3":9.5,"tank_l":14.2,"ok":true}` |
| `flockguard/<section>/cmd` | من البوابة إلى ESP32 | عند الطلب | `{"id":"<uuid>","device":"fan","value":60}` |
| `flockguard/<section>/ack` | من ESP32 إلى البوابة | خلال 5 ثوانٍ من الأمر | `{"id":"<uuid>","status":"done","state":{"fan":60,"curtain":20,"heater":0,"mist":0,"alarm":0}}` |

القراءات:

| الحقل | الوحدة | ملاحظات |
|---|---|---|
| `temp` | °م | على ارتفاع الطيور (SCD41) |
| `rh` | % | الرطوبة النسبية (SCD41) |
| `co2` | ppm | SCD41 |
| `nh3` | ppm | MQ-137؛ نعامله كاتجاه (ارتفاع أو انخفاض) حتى تتم معايرته |
| `tank_l` | لتر | كمية الماء **الحالية** في الخزان، من حساس مستوى الخزان؛ `null` إذا لم يكن للقسم خزان. البوابة تحسب الاستهلاك هكذا: البداية + الإضافات (التعبئة) − النهاية |
| `ok` | قيمة منطقية (bool) | `false` إذا كان أي حساس مفقوداً أو قراءته مستحيلة أو متجمدة |

الأجهزة في `cmd`:

| `device` | `value` | ملاحظات |
|---|---|---|
| `fan` | 0–100 | نسبة السرعة % (PWM) |
| `curtain` | 0–100 | نسبة الفتح % (محرك سيرفو) |
| `heater` | 0 أو 1 | مصباح في المجسّم |
| `mist` | ثوانٍ | دورة واحدة، ثم يتوقف |
| `alarm` | 0 أو 1 | صفارة (buzzer) |

**الرفض.** يرد ESP32 بـ `{"id":…,"status":"refused","reason":"…"}` على أي أمر يخالف حدوده الثابتة، مثل الرذاذ عندما تكون الرطوبة 80 % أو أكثر.

**وضع الطوارئ (fallback).** إذا مرت 3 دقائق بلا أي أمر أو بلا اتصال MQTT، يشغّل ESP32 وحده قواعد ترموستات بسيطة ويحافظ على أمان العنبر.

## 2. واجهة HTTP للبوابة

التوثيق التفاعلي على `http://<pi>:8000/docs`.

| الطلب | الاستخدام |
|---|---|
| `GET /readings` | آخر قراءة لكل قسم؛ إذا سكتت عقدة أكثر من 3 دقائق تحمل قراءتها `ok: 0` و`stale_min` |
| `GET /readings/{section}?hours=24` | السجل التاريخي للرسوم البيانية |
| `GET /guidance` | الأهداف والحدود حسب عمر الفوج، ومعها `tank_capacity_l` و`tank_low_fraction` (من `FG_TANK_CAPACITY_L` و`FG_TANK_LOW_FRACTION`) |
| `GET /water?section=1` | الماء منذ منتصف الليل بالتوقيت المحلي: `today_l`، `refills_today`، `yesterday_same_hours_l`، `drop_fraction`، `expected_l` (حسب Aviagen: low/mid/high)، `vs_expected_low`، `alert`، `alert_reasons` (+ `alert_reasons_ar`)، و`note` (+ `note_ar`) عندما لا يُحكم على الماء، و`tank_l`، `tank_capacity_l`، `tank_fraction`، `tank_low`. بدون `section`: كائن واحد لكل قسم |
| `POST /goals` `{"goal":"…"}` | إرسال هدف إلى الوكيل |
| `GET /approvals?status=pending` | طلبات الموافقة؛ كل طلب يحمل `action` الخاص به (`section`، `device`، `value`، `reason`، `expected_effect`، `category`، `status`) |
| `POST /approvals/{id}` `{"approve":true}` | موافقة أو رفض (409 إذا انتهت المهلة أو سبق القرار). في الرد `code` (`approved`، `rejected`، `blocked` = وافق المالك لكن القواعد أُعيد فحصها الآن فرفضت، `already`، `expired`، `unknown`) و`message` بالعربية؛ و`detail` في رد 409 بالعربية أيضاً. على العملاء الاعتماد على `code` لا على النص |
| `GET /actions` | الإجراءات مع الفئة A/B/C والحالة؛ أوامر الأجهزة تحمل أيضاً `cmd_id` و`ack_status` (`done`/`refused`/`no_ack`) و`acked_at` و`ack_ms` (أُضيفت في 11 كانون الأول، حقول إضافية فقط) |
| `GET /events?hours=24&kind=report` | سجل الأحداث والتقارير اليومية |
| `GET /report` | بناء التقرير اليومي الآن (نص + بيانات)؛ والتقرير نفسه يُرسل إلى Telegram في الساعة `FG_REPORT_HOUR` |
| `GET /db` | صحة قاعدة البيانات: `schema_version`، `journal_mode`، `size_bytes`، عدد الصفوف، `last_backup`، و`device_state` (آخر وضع معروف لكل جهاز). انظر `docs/database.md` |

**الكتابة تحتاج رمزاً (token).** إذا ضُبط `FG_API_TOKEN` على البوابة، يحتاج `POST /goals` و`POST /approvals/{id}` إلى الترويسة `X-FG-Token: <token>`، وإلا يرجعان 401. القراءة تبقى مفتوحة. الرمز يوجد فقط في ملفات `.env`، ولا يوضع في git أبداً.

## 3. توزيع منافذ ESP32

انظر تصميم اللوحة في [`pcb/`](../pcb). يكتبه مسؤول العتاد، ويؤكده مسؤول البرمجيات الثابتة (firmware) قبل أي لحام.
