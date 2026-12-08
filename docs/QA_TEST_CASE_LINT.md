# QA Test Case Lint

فحص حتمي لحالات الاختبار اليدوية الموجودة (CSV/TSV من Excel أو TestRail أو Zephyr أو Xray أو Qase). نفس قواعد مهارة Agensi «Test Case Lint» الإصدار 1.1.

## الواجهة

`POST /api/qa/test-case-lint` — محمي بـ `api_auth_middleware` (يرجع 401 بدون جلسة أو رمز).

```json
{ "content": "<نص CSV أو TSV>", "filename": "regression.csv", "near": 0.85 }
```

يرجع `verdict` و`summary` (العدد، pass/warn/fail، الدرجة، العدّ لكل قاعدة) و`cases` مع الملاحظات لكل حالة، و`missing_columns` و`skipped_rules` و`report_markdown`.

| الرمز | المعنى |
|---|---|
| 422 `empty_file` | الملف فارغ |
| 422 `no_columns` | لا يوجد عمود Title أو Steps أو Expected result؛ يرجع `headers_found` |
| 413 `too_many_cases` | أكثر من 3000 حالة في طلب واحد (فحص التشابه O(n²)) |

الطلب لا يحفظ شيئًا، ولا يستدعي مزود AI، ولا يتصل بالشبكة. الحد الأقصى 2,000,000 حرف.

## القواعد

TC01 حقل مطلوب فارغ · TC02 رقم مكرر · TC03 حالة مكررة حرفيًا · TC04 نتيجة متوقعة غامضة بلا قيمة ملاحظة · TC05 أكثر من 3 تحققات في نتيجة واحدة · TC06 خطوة فيها أكثر من إجراء · TC07 إدخال بلا بيانات اختبار · TC08 نص مؤقت (TBD/TODO) · TC09 حالة شبه مكررة · TC10 بدون أولوية أو نوع.

الحكم: `READY` / `FIX FIRST` / `NOT READY` / `PARTIAL CHECK` / `NO CASES`. يكون `PARTIAL CHECK` عندما لا تفشل أي حالة لكن عمود Expected result أو Steps غير موجود، فلا يُعرض الملف على أنه جاهز.

## سطر الأوامر

```
python -m app.qa.test_case_lint cases.csv --out tc-lint-report
```

## أول تشغيل على Flow (2026-11-29)

حوّلنا `docs/LAUNCH_CHECKLIST.md` إلى CSV بدون تعديل أي نص (24 بندًا: البند → Title، طريقة التحقق → Steps، القسم → Type).

- النتيجة: `PARTIAL CHECK` · 24 بندًا · لا فشل في القواعد التي عملت.
- الملاحظة الفعلية: القائمة لا تحدد **نتيجة متوقعة / معيار نجاح** لأي بند؛ تحدد طريقة التحقق فقط، فيبقى قرار ✓ أو ✗ تقديريًا. اقتراح: إضافة عمود «معيار النجاح» لكل بند (مثال: `/health/deep` يرجع `"status": "ok"`).
- هذا التشغيل كشف خللًا في الإصدار 1.0 من المهارة (كان يعطي `READY` بدرجة 100 رغم غياب عمود النتيجة المتوقعة) وأُصلح في 1.1.
