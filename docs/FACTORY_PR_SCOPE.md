# تنظيم مراجعة طلبات السحب

نفّذ `python -m ai_factory.pr_scope snapshot.json` على نسخة محلية من بيانات GitHub. استخدم مستودعًا واحدًا ونسخة main محددة، وشجرة كاملة دون اقتطاع. اجلب كل صفحات الملفات لكل طلب، وتأكد من ثبات الرأس والفرع الأساسي قبل التحليل وبعده. لا تنقل نصوص التغييرات أو الأسرار.

مثال اصطناعي لتنسيق البيانات

```json
{"main":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","blobs":{"demo.py":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},"pulls":[{"number":1,"head":"cccccccccccccccccccccccccccccccccccccccc","base":"main","changed_files":1,"files":[{"filename":"demo.py","status":"modified","sha":"dddddddddddddddddddddddddddddddddddddddd"}]}]}
```

استخدم رقم الطلب ورأسه واسم فرع الأساس وعدد الملفات من GitHub. احتفظ بـ previous_filename عند إعادة التسمية. ترجع الأداة 2 عند نقص عدد الملفات أو تكرار السجلات.

تُفصل الطلبات المبنية على فروع أخرى لمراجعة التبعيات. تطابق المحتوى لا يثبت الدمج أو تطابق أذونات الملفات. تجمع review_waves الطلبات للمراجعة حسب عدم اشتراكها في المسارات، ولا تستنتج استقلالها الوظيفي. افحص overlaps والتبعيات وقرارات المالك قبل أي تعديل. النتائج تخص العينة الموردة فقط، ولا تفوض تشغيلًا أو دمجًا أو إغلاقًا.
