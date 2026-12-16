# بوابة FlockGuard

تعمل البوابة على Raspberry Pi. هي الجزء الذي يتولاه قائد الفريق في نموذج المرحلة الثانية: الخادم، والوكيل الذكي وأدواته، ومحرك القواعد بفئاته A/B/C، والموافقات، وسجل الأحداث.

```
ESP32 nodes ──MQTT──► bus ──► SQLite ──► monitor loop (every 60 s) ──► agent (DeepSeek, tool calling)
                       ▲                                                     │ propose_action
                       └──────────── commands ◄── rules engine A/B/C ◄───────┘
                                                      │ C
                                               Telegram approval ──► owner
```

## بداية سريعة (بلا أي عتاد)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # أضف FG_LLM_API_KEY ليعمل الوكيل
.venv/bin/python -m flockguard   # الواجهة على http://localhost:8000/docs
```

الإعداد `FG_BUS=sim` يشغّل عنبراً محاكى من قسمين. اضبط `FG_BUS=mqtt` عندما تصبح عقد ESP32 جاهزة.

الاختبارات (342 اختباراً). على جهاز فيه ROS يجب حذف `PYTHONPATH` الخاص بـ ROS أولاً:

```bash
env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q
```

## الربط بين المقترح والكود

| المقترح | الكود |
|---|---|
| الجدول 5، خطوات سير العمل 1–8 | `agent.py` (هدف ← خطة يضعها الوكيل بنفسه)، و`app.py` `monitor_once` (مراقبة دورية، ومتابعة بعد 15 دقيقة) |
| الجدول 6، الأدوات | `tools.py`: `get_readings` (ESP32 Sensor API)، `propose_action` (Actuator Control)، `get_history` و`get_recent_actions` (Database API)، `get_guidance` (قاعدة المعرفة)، `get_weather_forecast` (Open-Meteo)، `send_alert` (Telegram)، `write_report` (Reporting)، و`get_flock_log` (سجل الفوج: النفوق وما يدخله الناس) |
| الجدول 7، الفئات A/B/C | `safety.py` `classify()`؛ النموذج اللغوي لا يستطيع تغيير الفئة |
| نقطة الموافقة البشرية | `actions.py`: مهلة 30 دقيقة، إجراء واحد لكل موافقة، ومن محادثة المالك فقط (`notify.py`) |
| حدود الوكيل | `safety.py` (لا أوامر على بيانات معطوبة أو قديمة، ولا رذاذ عند رطوبة 70% أو أكثر)، و`actions.py` (خطوات آمنة فقط عندما تنتهي مهلة موافقة في حالة حرجة، أو عندما لا يستطيع الوكيل العمل في حالة حرجة)، وتعليمات النظام في `agent.py` (لا تشخيص) |

## سيناريوهات الاختبار

`python -m flockguard.scenario list | run <name> [--mqtt <pi>]`: انظر `scenarios/README.md`.

## MQTT بلا عتاد (Issue #5)

الملف `tools/fake_node.py` يتكلم بعقد MQTT كأنه عقدة ESP32: قراءات كل فترة، ورد تأكيد (ack) خلال 5 ثوانٍ، وحدود ESP32 الثابتة (لا رذاذ عند رطوبة 80 % أو أكثر ولا لأكثر من 300 ثانية، والستارة بين 5 و100 %). وهو أيضاً مرجع لمن يكتب البرمجيات الثابتة (firmware).

```bash
FG_BUS=mqtt .venv/bin/python -m flockguard &                       # البوابة
.venv/bin/python tools/fake_node.py --host <broker> --section 1 --section 2 --period 5
curl http://localhost:8000/readings                                # تصل القراءات
```
أضف `--user flockguard --password <FG_MQTT_PASSWORD>` إذا كان للوسيط كلمة سر (وهذا هو الحال بعد `install.sh`).

## Raspberry Pi (Issue #4)

```bash
git clone https://github.com/Flock-Guard/flockguard-agent && cd flockguard-agent/gateway
sudo -E ./deploy/install.sh
```
السكربت يثبّت Mosquitto مع الدخول بكلمة سر، وبيئة Python، وخدمة systemd باسم `flockguard-gateway` (تبدأ مع التشغيل وتعيد التشغيل عند الفشل). ويضبط `FG_BUS=mqtt`، ويضع كلمة سر MQTT في `.env`. لا يغيّر إعدادات الشبكة؛ خطوات العنوان الثابت (static IP) تُطبع في النهاية. السجلات: `journalctl -u flockguard-gateway -f`.

## عقد MQTT لبرمجيات ESP32 الثابتة (مسؤول البرمجيات الثابتة)

| الموضوع (topic) | الاتجاه | المحتوى |
|---|---|---|
| `flockguard/<section>/readings` | من ESP32 إلى البوابة، كل 60 ثانية | `{"temp":24.1,"rh":62,"co2":1800,"nh3":9.5,"tank_l":14.2,"ok":true}` |
| `flockguard/<section>/cmd` | من البوابة إلى ESP32 | `{"id":"<uuid>","device":"fan","value":60}` |
| `flockguard/<section>/ack` | من ESP32 إلى البوابة، خلال 5 ثوانٍ | `{"id":"<uuid>","status":"done"\|"refused","state":{...},"reason":"..."}` |

يجب أن يرفض ESP32 أي أمر يخالف حدوده الثابتة، وأن يحافظ على أمان العنبر عندما تكون البوابة غير متصلة. المرجع الكامل هو [`docs/contracts.md`](../docs/contracts.md).

## المجسّم الحقيقي (`profiles/mockup.env`)

المجسّم الحقيقي يختلف عن المحاكي، فله إعداداته الخاصة:

```bash
cp profiles/mockup.env .env    # ثم أضف الأسرار
```

| الإعداد | في المجسّم | الأثر |
|---|---|---|
| `FG_SHARED_AIR=1` | مساحة واحدة مفتوحة بلا جدار فاصل | الوكيل يعالج مشكلة العنبر كله مرة واحدة |
| `FG_FAN_ROLE=mixing` | مراوح تقليب معلّقة فقط | الوكيل يفتح الستائر أولاً للحرارة والأمونيا وCO2 |
| `FG_HEATER_LEVELS=1` | المدفأة مصباح | التدفئة تشغيل أو إطفاء فقط (0 أو 1) |
| `FG_HEATER_SECTIONS=1` | مدفأة واحدة موصولة بعقدة القسم 1 | محرك القواعد يرفض أوامر التدفئة للقسم 2 ويذكر السبب |
| `FG_TANK_SECTIONS=1:1,2` | خزان واحد، وحساس المستوى على القسم 1 | الماء المتوقع لطيور القسمين يُحسب على القسم 1؛ والقسم 2 (`tank_l: null`) لا يطلق إنذار ماء أبداً |
| `FG_TANK_CAPACITY_L=1.5`، `FG_BIRDS_PER_SECTION=2` | خزان 1.5 لتر يفرغه منظّم تنقيط طبي (IV) بنحو 48 مل/ساعة | المتوقع نحو 1.0–1.13 لتر/يوم في اليوم 28؛ أغلق المنظّم إلى النصف لعرض انخفاض الماء (الاختبار 14) |
| (تلقائي) نطاق ضجيج الخزان | 1 % من الخزان (0.015 لتر)، وخطوة التعبئة 20 % (0.3 لتر)؛ خزان 20 لتراً يبقى على 0.2 / 0.5 لتر | يُحكم على الماء بعد أن يصل المتوقع إلى نحو 0.3 لتر (بعد نحو 7 ساعات من بداية اليوم)، فلا يبدو تقريب الحساس كأنه انخفاض |
| `FG_WEATHER=fixed`، `FG_FIXED_WEATHER=20,5,0` | «الخارج» في المجسّم هو الغرفة | قواعد الستائر تقارن بالغرفة لا بتوقعات طقس حلب؛ غيّر الحرارة لعرض ليلة باردة أو موجة حر |
| `FG_FLOCK_START` | عمر الفوج نحو 4 أسابيع يوم العرض | الهدف نحو 20 °م، ويمكن بلوغه بمصباح واحد 10 واط |

القيم الافتراضية في `config.py` تبقى قيم المحاكي، فلا يتغير `sim/` ولا اختباراته. يحصل الوكيل على حقائق العنبر هذه في رسالته الأولى وفي `get_guidance`.

## قبل العرض

- [x] نسخ جدول حرارة Aviagen 2025 الدقيق إلى `reference.py` وضبط `VERIFIED = True`.
- [ ] إضافة مفتاح DeepSeek API، ثم اختبار الأهداف الثلاثة من الجدول 5 في المقترح.
- [ ] إنشاء بوت Telegram (عبر BotFather)، وضبط `FG_TELEGRAM_TOKEN` و`FG_OWNER_CHAT_ID`.
- [ ] تشغيل Mosquitto على Pi، والتحويل إلى `FG_BUS=mqtt`، ثم الاختبار مع عقد مسؤول البرمجيات الثابتة.
