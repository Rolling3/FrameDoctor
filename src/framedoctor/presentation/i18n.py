"""The settings window's text in Arabic and English.

Every string the window shows is here, once per language, so a screen never
mixes languages by accident. Values read from files and game names are not
translated.
"""

from __future__ import annotations

import sys

AR, EN = "ar", "en"
LANGUAGES = (AR, EN)
LANGUAGE_NAMES = {AR: "العربية", EN: "English"}
LANG_ARABIC = 0x01  # primary language id of Arabic in a Windows LANGID

TEXT: dict[str, dict[str, str]] = {
    # comparison statuses
    "status.matches": {AR: "مضبوط", EN: "OK"},
    "status.kept": {AR: "مضبوط (قيمتك أخف)", EN: "OK (your lighter value)"},
    "status.differs": {AR: "سيتغيّر", EN: "Will change"},
    "status.missing": {AR: "غير موجود في الملف", EN: "Not in the file"},
    "status.file_not_found": {AR: "الملف غير موجود", EN: "File not found"},
    "status.unexpected_value": {AR: "قيمة غير معروفة", EN: "Unknown value"},
    "status.not_menu": {AR: "لا يُغيَّر (ليس من قائمة اللعبة)", EN: "Not changed (not a menu value)"},
    "current.default": {AR: "{value} (ليس في الملف)", EN: "{value} (not in the file)"},
    # verify statuses
    "verify.kept": {AR: "باقٍ", EN: "kept"},
    "verify.reverted": {AR: "رجع للقيمة القديمة", EN: "back to the old value"},
    "verify.changed": {AR: "تغيّر لقيمة أخرى", EN: "changed to another value"},
    "verify.missing": {AR: "غير موجود", EN: "not found"},
    # summary and blockers
    "summary.count": {AR: "{count} تغيير مقترح.", EN: "{count} proposed change(s)."},
    "summary.none": {
        AR: "كل الإعدادات المقترحة مضبوطة؛ لا يوجد ما يُطبَّق.",
        EN: "Every proposed setting already matches; nothing to apply.",
    },
    "summary.nothing_writable": {
        AR: "لا يوجد تغيير يستطيع FrameDoctor كتابته؛ انظر الجدول لمعرفة السبب.",
        EN: "No change FrameDoctor can write; see the table for why.",
    },
    "summary.nothing_files": {
        AR: "لا يوجد تغيير مقترح يستطيع FrameDoctor كتابته؛ يمكنك تغيير أي قيمة بيدك من «كل الإعدادات».",
        EN: "No proposed change FrameDoctor can write; you can change any value by hand in All settings.",
    },
    "nothing_to_apply": {AR: "لا يوجد ما يُطبَّق.", EN: "Nothing to apply."},
    "blocker.running": {
        AR: "أغلق {names} أولًا: لا يُكتب أي إعداد واللعبة أو مشغّلها يعمل.",
        EN: "Close {names} first: no setting is written while the game or its launcher runs.",
    },
    # confirmation and results
    "confirm.header": {AR: "{game}: سيتغيّر ما يلي (الوضع: {mode})", EN: "{game}: these settings will change ({mode})"},
    "confirm.added": {AR: "{value} (ليس في الملف)", EN: "{value} (not in the file)"},
    "confirm.log": {
        AR: "تُسجَّل القيمة القديمة والجديدة لكل تغيير في سجل التغييرات لتتحقق منها لاحقًا، ولا تُحفظ نسخ من الإعدادات. "
            "لإرجاع قيمة، غيّرها من قائمة اللعبة.",
        EN: "The old and new value of each change go into the change log so you can verify them later; no copies of "
            "the settings are kept. To undo a value, change it back in the game's menu.",
    },
    "confirm.then_play": {AR: "بعد التطبيق تُشغَّل اللعبة من Steam.", EN: "After applying, the game starts through Steam."},
    "confirm.rules": {
        AR: "تُكتب فقط قيم تنتجها قائمة اللعبة نفسها، واللعبة ومشغّلها مغلقان.",
        EN: "Only values the game's own menu writes are written, with the game and its launcher closed.",
    },
    "confirm.anti_cheat": {AR: "الحماية من الغش: {value}", EN: "Anti-cheat: {value}"},
    "confirm.anti_cheat_unknown": {
        AR: "الحماية من الغش: لم يتحقق FrameDoctor من قواعد هذه اللعبة تجاه ملف إعداداتها.",
        EN: "Anti-cheat: FrameDoctor has not checked this game's rules about its settings file.",
    },
    "confirm.question": {AR: "هل تريد التطبيق؟", EN: "Apply now?"},
    "applied.header": {AR: "تم التطبيق:", EN: "Applied:"},
    "applied.line": {AR: "• {file}", EN: "• {file}"},
    "applied.next": {
        AR: "شغّل اللعبة وتأكد من الإعداد في قائمتها، ثم أغلقها واضغط «تحقق».",
        EN: "Start the game, check the settings in its menu, close it, then press Verify.",
    },
    "verified.kept": {AR: "التغييرات باقية بعد تشغيل اللعبة:", EN: "The changes survived the game's start:"},
    "verified.not_kept": {AR: "بعض القيم لم تبقَ كما طُبّقت:", EN: "Some values did not stay as applied:"},
    "verified.rewritten": {
        AR: "أعادت اللعبة حفظ إعداداتها بعد التطبيق (طبيعي).",
        EN: "The game saved its settings again after the change (normal).",
    },
    "verified.not_in_file": {AR: "غير موجود", EN: "not found"},
    # error titles
    "error.nothing_recorded": {AR: "لا يوجد تغيير مسجّل", EN: "No recorded change"},
    "error.game_running": {AR: "اللعبة أو مشغّلها يعمل", EN: "The game or its launcher is running"},
    "error.stale": {AR: "تغيّرت الإعدادات منذ الفحص", EN: "The settings changed since the scan"},
    "error.blocked": {AR: "الكتابة ممنوعة", EN: "Writing is blocked"},
    "error.verification": {AR: "فشل التحقق من الكتابة", EN: "The write could not be verified"},
    "error.tweak": {AR: "قيمة غير مسموحة", EN: "Value not allowed"},
    "error.framedoctor": {AR: "تعذّر التنفيذ", EN: "Could not finish"},
    "error.busy": {AR: "نافذة أخرى تعمل الآن", EN: "Another window is busy"},
    "error.os": {AR: "خطأ في القراءة أو الكتابة", EN: "Read or write error"},
    "error.subprocess": {AR: "خطأ في برنامج مساعد", EN: "Helper program error"},
    "error.unexpected": {AR: "خطأ غير متوقع", EN: "Unexpected error"},
    # modes
    "mode.performance": {AR: "أعلى أداء (FPS)", EN: "Performance (max FPS)"},
    "mode.balanced": {AR: "متوازن", EN: "Balanced"},
    "mode.quality": {AR: "جودة الصورة", EN: "Quality"},
    # machine and games
    "machine.line": {AR: "جهازك: {parts}", EN: "This PC: {parts}"},
    "machine.unknown_gpu": {AR: "كرت الشاشة غير معروف", EN: "GPU not identified"},
    "game.installed": {AR: "{name} — مثبتة", EN: "{name} (installed)"},
    "game.not_installed": {AR: "{name} — غير مثبتة", EN: "{name} (not installed)"},
    # Arabic only after the name: a Latin word inside the Arabic part would land at the wrong end of the line.
    "game.unreal": {AR: "{name} — إعدادات المحرك", EN: "{name} (Unreal settings)"},
    "game.checks": {AR: "{name} — فحص فقط", EN: "{name} (checks only)"},
    # window
    "window.hint": {AR: "اختر إعدادًا لترى لماذا يُوصى بقيمته.", EN: "Select a setting to see why its value is recommended."},
    "window.game": {AR: "اللعبة:", EN: "Game:"},
    "window.mode": {AR: "الوضع:", EN: "Mode:"},
    "window.scan": {AR: "إعادة الفحص", EN: "Scan again"},
    "window.apply": {AR: "تطبيق التغييرات", EN: "Apply changes"},
    "window.data": {AR: "بيانات البرنامج في: {path}", EN: "FrameDoctor data: {path}"},
    "window.verify": {AR: "تحقق بعد تشغيل اللعبة", EN: "Verify after playing"},
    "window.add_game": {AR: "إضافة لعبة…", EN: "Add a game…"},
    "window.refresh_list": {AR: "تحديث القائمة", EN: "Refresh list"},
    "window.search_pc": {AR: "البحث في الجهاز", EN: "Search this PC"},
    "window.stop_search": {AR: "إيقاف البحث", EN: "Stop search"},
    "busy.refresh": {AR: "جارٍ تحديث القائمة…", EN: "Refreshing the list…"},
    "busy.search": {AR: "جارٍ البحث في الجهاز…", EN: "Searching this PC…"},
    "busy.add": {AR: "جارٍ إضافة الألعاب…", EN: "Adding games…"},
    "search.title": {AR: "البحث في الجهاز", EN: "Search this PC"},
    "search.none": {
        AR: "لم يُعثر على ألعاب ليست في القائمة ({folders} مجلد).",
        EN: "No games that are not in the list were found ({folders} folders).",
    },
    "search.partial": {
        AR: "توقف البحث قبل أن يكتمل؛ يمكن البحث مرة أخرى.",
        EN: "The search stopped before it finished; you can search again.",
    },
    "search.added": {AR: "أُضيفت {count} لعبة إلى القائمة.", EN: "{count} game(s) added to the list."},
    "review.title": {AR: "ألعاب وُجدت في الجهاز", EN: "Games found on this PC"},
    "review.intro": {
        AR: "اضغط على لعبة لتغيير اختيارها، ثم «إضافة المحدد». لا يُشغَّل شيء.",
        EN: "Click a game to change its tick, then Add selected. Nothing is started.",
    },
    "review.add": {AR: "إضافة المحدد", EN: "Add selected"},
    "review.cancel": {AR: "إلغاء", EN: "Cancel"},
    "column.add": {AR: "إضافة", EN: "Add"},
    "column.engine": {AR: "المحرك", EN: "Engine"},
    "column.folder": {AR: "المجلد", EN: "Folder"},
    "column.game": {AR: "اللعبة", EN: "Game"},
    "window.remove_game": {AR: "إزالة من القائمة", EN: "Remove from list"},
    "add.title": {AR: "اختر ملف تشغيل اللعبة (.exe)", EN: "Choose the game's executable (.exe)"},
    "add.kind": {AR: "ملفات التشغيل", EN: "Programs"},
    "title.remove": {AR: "إزالة اللعبة من القائمة", EN: "Remove the game from the list"},
    "remove.question": {
        AR: "إزالة {game} من القائمة؟ لا يُحذف أي ملف.",
        EN: "Remove {game} from the list? No file is deleted.",
    },
    "error.not_a_game": {AR: "ملف غير مناسب", EN: "Not a game file"},
    "error.game_list": {AR: "قائمة الألعاب", EN: "Game list"},
    "column.status": {AR: "الحالة", EN: "Status"},
    "column.recommended": {AR: "الموصى به", EN: "Recommended"},
    "column.current": {AR: "الحالي", EN: "Current"},
    "column.label": {AR: "الإعداد (كما في قائمة اللعبة)", EN: "Setting (as in the game's menu)"},
    "busy.scan": {AR: "جارٍ الفحص…", EN: "Scanning…"},
    "busy.apply": {AR: "جارٍ التطبيق…", EN: "Applying…"},
    "busy.verify": {AR: "جارٍ التحقق…", EN: "Verifying…"},
    "wait.title": {AR: "انتظر", EN: "Please wait"},
    "wait.text": {AR: "عملية جارية الآن. أغلق النافذة بعد أن تنتهي.",
                  EN: "An operation is running. Close the window after it finishes."},
    "title.confirm": {AR: "تأكيد التطبيق", EN: "Confirm"},
    "title.applied": {AR: "تم التطبيق", EN: "Applied"},
    "title.verified": {AR: "نتيجة التحقق", EN: "Verify result"},
    "changes.lost": {
        AR: "رجعت {count} من التغييرات التي طبّقها FrameDoctor على {game} إلى قيمها القديمة (يحدث غالبًا بعد تحديث "
            "للعبة). اضغط «تطبيق التغييرات» لإعادتها.",
        EN: "{game} put {count} of FrameDoctor's changes back to their old values (this usually happens after a game "
            "update). Press Apply changes to set them again.",
    },
    # measuring performance
    "window.measure": {AR: "قياس الأداء", EN: "Measure performance"},
    "window.stop_measure": {AR: "إيقاف القياس", EN: "Stop measuring"},
    "error.capture": {AR: "تعذّر القياس", EN: "Could not measure"},
    "error.permission": {AR: "لا يوجد إذن للقياس", EN: "No permission to measure"},
    "error.not_running": {AR: "اللعبة لا تعمل", EN: "The game is not running"},
    "error.no_frames": {AR: "لم يُسجَّل أي إطار", EN: "No frames were recorded"},
    "error.tool": {AR: "أداة القياس", EN: "Measuring tool"},
    "measure.title": {AR: "قياس الأداء", EN: "Measure performance"},
    "measure.no_exe": {
        AR: "لا يُعرف ملف تشغيل {game}، فلا يمكن قياسها.",
        EN: "FrameDoctor does not know the executable of {game}, so it cannot measure it.",
    },
    "measure.not_running": {
        AR: "شغّل {game} أولًا وادخل اللعب، ثم ارجع هنا واضغط «قياس الأداء».",
        EN: "Start {game} and get into the game first, then come back and press Measure performance.",
    },
    "measure.permission": {
        AR: "القياس يحتاج إذن تسجيل الأداء في Windows، وإعطاؤه تغيير أمني تقرره أنت. إن أردت، شغّل هذا الأمر في "
            "PowerShell كمسؤول ثم سجّل خروجك وادخل من جديد:\n{command}",
        EN: "Measuring needs Windows' performance logging permission, and granting it is a security change for you "
            "to decide. If you want it, run this command in PowerShell as administrator, then sign out and back "
            "in:\n{command}",
    },
    "measure.install": {
        AR: "القياس يحتاج أداة PresentMon {version} من Intel. هل تريد تحميلها الآن من صفحتها الرسمية على GitHub؟ "
            "تُفحص بصمتها وتوقيعها قبل استخدامها.",
        EN: "Measuring needs Intel's PresentMon {version}. Download it now from its official GitHub release? Its "
            "hash and signature are checked before it is used.",
    },
    "measure.ready": {
        AR: "يبدأ القياس بعد {seconds} ثوانٍ ويستمر {duration} ثانية. ارجع إلى اللعبة والعب كالمعتاد، ويُفضَّل في "
            "نفس المكان كل مرة لتكون المقارنة عادلة.\n\nأبدأ؟",
        EN: "Measuring starts in {seconds} seconds and lasts {duration} seconds. Go back to the game and play as "
            "usual, ideally in the same place each time so the comparison is fair.\n\nStart?",
    },
    "busy.measure_wait": {AR: "يبدأ القياس بعد {seconds} ث…", EN: "Measuring starts in {seconds} s…"},
    "busy.measure": {AR: "جارٍ القياس… بقي {seconds} ث", EN: "Measuring… {seconds} s left"},
    "busy.install": {AR: "جارٍ تحميل PresentMon…", EN: "Downloading PresentMon…"},
    "measure.result": {
        AR: "{game}: متوسط {avg} FPS، و1% low {low} FPS خلال {seconds} ث.",
        EN: "{game}: {avg} FPS average and {low} FPS 1% low over {seconds} s.",
    },
    "measure.before_change": {
        AR: "قبل آخر تطبيق للتغييرات ({date}): متوسط {avg} FPS، و1% low {low} FPS.",
        EN: "Before the last applied change ({date}): {avg} FPS average, {low} FPS 1% low.",
    },
    "measure.previous": {
        AR: "القياس السابق ({date}): متوسط {avg} FPS، و1% low {low} FPS.",
        EN: "Previous measurement ({date}): {avg} FPS average, {low} FPS 1% low.",
    },
    "measure.change": {AR: "الفرق: المتوسط {avg}، و1% low {low}.", EN: "Difference: average {avg}, 1% low {low}."},
    "measure.same": {
        AR: "لا فرق واضح بين القياسين (أقل من 2%).",
        EN: "No clear difference between the two measurements (under 2%).",
    },
    "measure.first": {
        AR: "هذا أول قياس لهذه اللعبة. قِس مرة أخرى بعد تطبيق التغييرات لترى الفرق.",
        EN: "This is the first measurement of this game. Measure again after applying changes to see the difference.",
    },
    "measure.short": {
        AR: "انتهى القياس مبكرًا (هل أُغلقت اللعبة؟)، فالأرقام تغطي {seconds} ث فقط.",
        EN: "The measurement ended early (was the game closed?), so the numbers cover only {seconds} s.",
    },
    "measure.fair": {
        AR: "القياس الواحد قد يختلف من مرة لأخرى بضع نسب مئوية؛ إن كان الفرق صغيرًا فكرر القياس.",
        EN: "One measurement can vary by a few percent from run to run; if the difference is small, measure again.",
    },
    "measure.stopped": {AR: "أُوقف القياس ولم يُحفظ شيء.", EN: "Measuring was stopped; nothing was kept."},
    "notes.more": {AR: "• وتنبيهات أخرى (العدد: {count})؛ شغّل «{command}» لتراها كلها.",
                   EN: "• and {count} more warnings; run \"{command}\" to see them all."},
    # a button on a note opens the matching Windows settings page
    "notes.open": {AR: "افتح الإعداد", EN: "Open setting"},
    # background apps
    "window.background": {AR: "البرامج في الخلفية", EN: "Background apps"},
    "busy.background": {AR: "جارٍ فحص البرامج في الخلفية…", EN: "Checking background apps…"},
    "background.title": {AR: "البرامج في الخلفية", EN: "Background apps"},
    "background.intro": {
        AR: "هذه البرامج تعمل الآن وتأخذ من المعالج أو الذاكرة. أغلق ما لا تحتاجه قبل اللعب؛ FrameDoctor لا يغلق "
            "أي برنامج.",
        EN: "These programs are running now and use CPU or memory. Close the ones you don't need before playing; "
            "FrameDoctor closes nothing.",
    },
    "background.line": {
        AR: "• {name}{instances}: معالج {cpu}%، ذاكرة {memory}",
        EN: "• {name}{instances}: CPU {cpu}%, memory {memory}",
    },
    "background.instances": {AR: " (العدد: {count})", EN: " (×{count})"},
    "background.none": {
        AR: "لا يوجد برنامج ثقيل يعمل في الخلفية الآن.",
        EN: "No heavy program is running in the background right now.",
    },
    # apply and play (Steam games)
    "window.apply_play": {AR: "طبّق والعب", EN: "Apply and play"},
    "applied.playing": {AR: "تُشغَّل اللعبة الآن من Steam.", EN: "The game is starting through Steam."},
    "error.launch": {AR: "تعذّر تشغيل اللعبة", EN: "Could not start the game"},
    # clear cache
    "window.clear_cache": {AR: "مسح الكاش", EN: "Clear cache"},
    "busy.cache": {AR: "جارٍ فحص ملفات البرنامج…", EN: "Checking FrameDoctor's files…"},
    "busy.clearing": {AR: "جارٍ المسح…", EN: "Clearing…"},
    "cache.title": {AR: "مسح الكاش", EN: "Clear cache"},
    "cache.question": {
        AR: "سيُحذف من ملفات FrameDoctor:\n{lines}\nالمجموع: {total}\n\nلا يُمس سجل التغييرات ولا قائمة الألعاب "
            "المضافة ولا إعداداتك، وتبقى أرقام القياسات للمقارنة. هل تريد المسح؟",
        EN: "This removes from FrameDoctor's files:\n{lines}\nTotal: {total}\n\nThe change log, the list of added "
            "games and your settings are not touched, and measurement numbers stay for comparisons. Clear now?",
    },
    "cache.scans": {AR: "• نتائج الفحص المحفوظة: {count} ({size})", EN: "• Saved scan results: {count} ({size})"},
    "cache.sessions": {AR: "• تسجيلات القياس الكاملة: {count} ({size})",
                       EN: "• Full measurement recordings: {count} ({size})"},
    "cache.temp": {AR: "• ملفات مؤقتة متبقية: {count} ({size})", EN: "• Leftover temporary files: {count} ({size})"},
    "cache.empty": {AR: "لا يوجد ما يُمسح.", EN: "Nothing to clear."},
    "cache.done": {AR: "حُذف {size}.", EN: "{size} cleared."},
    "cache.partial": {AR: "تعذّر حذف بعض العناصر (العدد: {count})؛ قد تكون مستخدمة الآن.",
                      EN: "{count} item(s) could not be removed (they may be in use)."},
    # games without a profile: settings from their own files
    "game.files": {AR: "{name} — إعدادات من ملفاتها", EN: "{name} (settings from its files)"},
    # A Latin word right after the name would sit on its other side in an Arabic line.
    "game.registry": {AR: "{name} — إعدادات من سجل النظام", EN: "{name} (settings from the registry)"},
    "summary.no_files": {
        AR: "لا توجد إعدادات يغيّرها FrameDoctor لهذه اللعبة الآن؛ فحوص النظام فقط.",
        EN: "FrameDoctor has no settings it can change for this game now; system checks only.",
    },
    # Notes about reading a game's settings (application.scan.ReadNote codes).
    "note.no_local_app_data": {AR: "لم نجد مجلد Local AppData.", EN: "Local AppData folder not found."},
    "note.other_platforms": {
        AR: "توجد {count} نسخ أخرى من GameUserSettings.ini لمنصات أخرى؛ نستخدم التي كتبتها اللعبة آخر مرة.",
        EN: "{count} more GameUserSettings.ini for other platforms; the one the game wrote last is used.",
    },
    "note.no_executable": {AR: "لم نجد ملف تشغيل اللعبة في مجلدها.", EN: "No game executable was found in its folder."},
    "summary.files_missing": {
        AR: "لم نجد ملف الإعدادات أو لم نستطع قراءته؛ انظر الملاحظات.",
        EN: "The settings file was not found or could not be read; see the notes.",
    },
    "summary.some_missing": {
        AR: "لا تغييرات مقترحة في الملفات التي قُرئت؛ بعض ملفات الإعدادات غير موجودة.",
        EN: "No proposed changes in the files that were read; some settings files were not found.",
    },
    "summary.no_suggestions": {
        AR: "لم نتعرّف على أي إعداد للعبة باسمه؛ فعّل «كل الإعدادات» لتغيير أي قيمة بيدك.",
        EN: "No setting of the game was recognised by name; turn on All settings to change any value by hand.",
    },
    "summary.none_files": {
        AR: "كل الإعدادات المقترحة مضبوطة؛ يمكنك تغيير أي قيمة بيدك من «كل الإعدادات».",
        EN: "Every proposed setting already matches; you can change any value by hand in All settings.",
    },
    "summary.read_only_files": {
        AR: "إعدادات هذه اللعبة للقراءة فقط؛ فعّل «كل الإعدادات» لرؤيتها.",
        EN: "This game's settings are read only; turn on All settings to see them.",
    },
    "status.can_change": {AR: "يمكن تغييره", EN: "Can change"},
    "status.read_only": {AR: "للقراءة فقط", EN: "Read only"},
    "value.hidden": {AR: "(مخفي)", EN: "(hidden)"},
    "value.text": {AR: "(نص)", EN: "(text)"},
    "window.show_all": {AR: "كل الإعدادات", EN: "All settings"},
    "window.filter": {AR: "بحث:", EN: "Filter:"},
    "window.edit_value": {AR: "تغيير القيمة", EN: "Change value"},
    "rows.more": {
        AR: "تظهر أول {shown} (العدد الكلي {count})؛ اكتب في خانة البحث لتضييق القائمة.",
        EN: "Showing the first {shown} of {count}; type in the filter to narrow the list.",
    },
    "row.file": {AR: "المكان: {file}", EN: "Location: {file}"},
    "edit.can": {
        AR: "انقر مرتين على الإعداد أو اضغط «تغيير القيمة» لتغييره.",
        EN: "Double-click the setting or press Change value to change it.",
    },
    "edit.why.install_folder": {
        AR: "هذا الملف في مجلد تثبيت اللعبة، و FrameDoctor لا يكتب فيه.",
        EN: "This file is in the game's install folder, which FrameDoctor never writes.",
    },
    "edit.why.account_folder": {
        AR: "هذا الملف في مجلد خاص بحساب أو لاعب، ولا نعرف أي نسخة تقرؤها اللعبة.",
        EN: "This file is in a folder per account or player; which copy the game reads is not known.",
    },
    "edit.why.ambiguous": {
        AR: "يوجد ملف بالاسم نفسه في مجلد آخر، ولا نعرف أيهما تقرؤه اللعبة.",
        EN: "A file of the same name is in another folder; which one the game reads is not known.",
    },
    "edit.why.foreign_key": {
        AR: "اسم مفتاح السجل ليس اسم هذه اللعبة ولا اسم مجلدها أو برنامجها، فقد يكون لبرنامج آخر؛ يُعرض فقط.",
        EN: "The registry key is not named after this game, its folder or its program, so it may belong to another "
            "program; it is shown only.",
    },
    "edit.why.ambiguous_key": {
        AR: "لعبة أخرى في القائمة تستخدم مفتاح السجل نفسه (أو لهذه اللعبة أكثر من مفتاح)، ولا نعرف أيها تقرؤه اللعبة.",
        EN: "Another listed game uses the same registry key (or this game has more than one), so which one it reads "
            "is not known.",
    },
    "edit.why.anti_cheat": {
        AR: "في اللعبة نظام حماية من الغش لم نتحقق من قواعده تجاه إعداداتها، لذلك لا نكتب فيها.",
        EN: "The game has an anti-cheat whose rules about its settings were not checked, so they are never written.",
    },
    "edit.why.no_process": {
        AR: "لم نعرف برنامج اللعبة نفسه، فلا يمكن التأكد من أنها مغلقة؛ لذلك لا نكتب في ملفاتها.",
        EN: "The game's own program is not known, so it cannot be checked to be closed; its files are never written.",
    },
    "edit.why.anti_cheat_hand": {
        AR: "في اللعبة نظام حماية من الغش: نغيّر فقط القيم التي تكتبها قائمة اللعبة، ولا نكتب قيمة يدوية أو مقترحة من الاسم.",
        EN: "The game has an anti-cheat: only the values its menu writes are changed, never one typed by hand or "
            "suggested by its name.",
    },
    "edit.why.never_written": {AR: "FrameDoctor لا يكتب في هذا الملف.", EN: "FrameDoctor never writes this file."},
    "edit.why.has_profile": {
        AR: "لهذه اللعبة ملف تعريف خاص يحدد ما يُكتب؛ تتغير فقط القيم المقترحة.",
        EN: "This game has its own profile, which decides what is written; only its proposed values change.",
    },
    "edit.why.repeated": {
        AR: "الاسم مكرر في الملف، ولا نعرف أي سطر تقرؤه اللعبة.",
        EN: "The name appears more than once in the file; which line the game reads is not known.",
    },
    "edit.why.hidden": {
        AR: "تبدو القيمة رقم حساب أو جهاز أو سرًّا، فلا تُعرض ولا تُغيَّر.",
        EN: "The value looks like an account, a device or a secret, so it is not shown or changed.",
    },
    "edit.why.not_plain": {
        AR: "القيمة ليست صح/خطأ ولا رقمًا بسيطًا، فلا تُغيَّر يدويًا.",
        EN: "The value is not true/false or a plain number, so it is not changed by hand.",
    },
    "edit.why.need_true_false": {AR: "اكتب true أو false.", EN: "Type true or false."},
    "edit.why.need_number": {
        AR: "اكتب رقمًا مثل 0 أو 1 أو 0.5 بالأرقام الإنجليزية.",
        EN: "Type a number such as 0, 1 or 0.5.",
    },
    "edit.why.need_whole_number": {
        AR: "هذا الإعداد رقم صحيح؛ اكتب رقمًا بلا فاصلة عشرية مثل 0 أو 1 أو 2.",
        EN: "This setting is a whole number; type one without a decimal point, such as 0, 1 or 2.",
    },
    "edit.why.need_not_negative": {
        AR: "هذا الإعداد ليس سالبًا؛ اكتب رقمًا بلا إشارة سالب.",
        EN: "This setting is not negative; type a number without a minus sign.",
    },
    "edit.why.need_smaller": {
        AR: "الرقم كبير جدًا على إعداد لعبة؛ اكتب رقمًا من 8 خانات أو أقل قبل الفاصلة.",
        EN: "That number is too large for a game setting; type one with at most 8 digits before the point.",
    },
    "edit.why.need_fewer_digits": {
        AR: "تحفظ اللعبة هذا الرقم بنحو 7 أرقام فقط؛ اكتب رقمًا بأرقام أقل.",
        EN: "The game keeps about 7 digits of this number; type one with fewer digits.",
    },
    "edit.why.same": {AR: "هذه هي القيمة الحالية.", EN: "That is the current value."},
    "edit.kind.bool": {AR: "true أو false", EN: "true or false"},
    "edit.kind.number": {AR: "رقم", EN: "a number"},
    "edit.prompt": {
        AR: "{name}\nالقيمة الحالية: {current}\nالقيمة الجديدة ({kind}):",
        EN: "{name}\nCurrent value: {current}\nNew value ({kind}):",
    },
    "title.edit": {AR: "تغيير إعداد", EN: "Change a setting"},
    "title.cannot_edit": {AR: "لا يمكن تغييره", EN: "Cannot be changed"},
    "confirm.rules_found": {
        AR: "تتغير فقط إعدادات موجودة أصلًا، والقيم صح/خطأ أو أرقام، واللعبة ومشغّلها مغلقان. "
            "لم نتحقق من معنى القيم عند اللعبة.",
        EN: "Only settings that already exist change, the values are true/false or numbers, and the game and its "
            "launcher are closed. What the game makes of the values was not checked.",
    },
    "confirm.by_hand": {AR: "(يدوي)", EN: "(by hand)"},
    "confirm.undo_hand": {
        AR: "لإرجاع قيمة غيّرتها يدويًا، غيّرها هنا إلى قيمتها القديمة.",
        EN: "To undo a value set by hand, change it back here to its old value.",
    },
}


def tr(key: str, lang: str = AR, **values: object) -> str:
    text = TEXT[key][lang if lang in LANGUAGES else AR]
    return text.format(**values) if values else text


def default_language() -> str:
    """Arabic when Windows was installed in Arabic, shows its text in Arabic, or formats for an
    Arabic locale; otherwise English. The window's language menu changes it at any time."""
    if sys.platform != "win32":
        return EN
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        ids = (kernel32.GetUserDefaultUILanguage(), kernel32.GetUserDefaultLCID(),
               kernel32.GetSystemDefaultUILanguage())
    except (AttributeError, OSError):
        return EN
    return AR if any(int(i) & 0x3FF == LANG_ARABIC for i in ids) else EN
