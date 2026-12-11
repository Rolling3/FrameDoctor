"""Arabic explanation and suggested fix for each verdict.

Text only states what the evidence shows; numbers come from the verdict, and
conditional wording is used wherever the evidence does not settle a point.
Suggestions leave out what is already settled on the target machine (power
plan, Game Mode, HAGS, driver-wide settings), never suggest rendering below the
display's native resolution, and never suggest closing anti-cheat, security or
Windows processes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from framedoctor.domain.background import is_protected
from framedoctor.domain.diagnosis import Cause, Caveat, Confidence, EventWindow, Verdict

CONFIDENCE_AR = {
    Confidence.HIGH: "ثقة عالية",
    Confidence.MEDIUM: "ثقة متوسطة",
    Confidence.LOW: "ثقة منخفضة",
}

TITLES_AR = {
    Cause.FRAME_CAP: "حدّ إطارات أو مزامنة (Frame cap / Sync)",
    Cause.CPU_BOUND: "المعالج هو الحد (CPU-bound)",
    Cause.GPU_BOUND: "كرت الشاشة هو الحد (GPU-bound)",
    Cause.VRAM_NEAR_FULL: "ذاكرة كرت الشاشة شبه ممتلئة (VRAM)",
    Cause.GPU_CLOCK_DROP: "انخفاض تردد كرت الشاشة",
    Cause.BACKGROUND_PROCESS: "عملية في الخلفية (Background process)",
    Cause.MEMORY_PRESSURE: "ضغط على الذاكرة (RAM / Commit / Paging)",
    Cause.UNKNOWN: "سبب غير معروف",
}

CAVEATS_AR = {
    Caveat.HAGS_INFLATES_GPU_BUSY: (
        "HAGS مفعّل، ووثائق PresentMon تذكر أن زمن انشغال كرت الشاشة قد يُقرأ أطول من الحقيقي "
        "(نحو 0.5 ms في حالة GPU-bound)."
    ),
    Caveat.HAGS_STATE_UNKNOWN: "حالة HAGS غير معروفة لهذا الالتقاط، لذلك الثقة في قراءات كرت الشاشة أقل.",
    Caveat.NOT_CROSS_CHECKED: "لم تتوفر قراءة NVML أو الحساسات للتحقق من هذا الحكم.",
    Caveat.CONTRADICTED_BY_NVML: "قراءة NVML لاستخدام كرت الشاشة لا تتفق تماماً مع هذا الحكم.",
    Caveat.CORRELATION_ONLY: "هذا تزامن في الوقت، وليس إثباتاً أن هذا هو السبب.",
    Caveat.SENSOR_COARSER_THAN_EVENT: (
        "الحدث أقصر من فترة قراءة الحساسات، فالقراءة متوسط يشمل ما قبل الحدث وما بعده."
    ),
    Caveat.INCONSISTENT_WITH_TIMING: (
        "لا يتفق مع توقيت الإطار (الجزء الذي زاد فيه الزمن)، لذلك يُعرض كسبب ثانوي فقط."
    ),
    Caveat.VRAM_INCLUDES_OTHER_APPS: "رقم VRAM يشمل كل البرامج التي تستخدم كرت الشاشة، وليس اللعبة وحدها.",
    Caveat.NO_TIMING_DATA: "ملف الالتقاط لا يحتوي على أعمدة زمن المعالج وكرت الشاشة لكل إطار.",
}


@dataclass(frozen=True, slots=True)
class ExplainedVerdict:
    title: str
    confidence: str
    explanation: str
    fix: str
    caveats: tuple[str, ...]


def _num(verdict: Verdict, key: str) -> float | None:
    value = verdict.value(key)
    return value if isinstance(value, float | int) else None


def _event_word(event: EventWindow) -> str:
    return "في هذه القفزة" if event.kind == "spike" else "في هذا الهبوط"


def is_protected_process(name: str) -> bool:
    return is_protected(name)


def _cpu(v: Verdict, e: EventWindow) -> tuple[str, str]:
    growth = _num(v, "cpu_busy_growth_ms")
    if growth is not None:
        text = (
            f"الإطار البطيء ({_num(v, 'frame_time_ms') or 0:.1f} ms) زاد فيه عمل المعالج "
            f"بمقدار {growth:.1f} ms عن الإطارات التي قبله"
        )
        gpu_growth = _num(v, "gpu_busy_growth_ms")
        text += f"، وعمل كرت الشاشة بمقدار {gpu_growth:.1f} ms فقط." if gpu_growth is not None else "."
    else:
        cpu, gpu = _num(v, "cpu_busy_ratio"), _num(v, "gpu_busy_ratio")
        text = f"{_event_word(e)} كان المعالج مشغولاً {cpu or 0:.0%} من زمن كل إطار"
        text += f"، وكرت الشاشة {gpu:.0%} فقط" if gpu is not None else ""
        text += "، أي أن الإطار ينتظر المعالج."
        core = _num(v, "max_core_pct")
        if core is not None:
            text += f" أكثر نواة انشغالاً كانت عند {core:.0f}% (الوسيط خلال الحدث)."
    fix = (
        "خفّض الإعدادات التي تُثقل المعالج: المؤثرات والانفجارات، الفيزياء والتدمير، "
        "كثافة العناصر ومدى رؤيتها، والظلال البعيدة، وأغلق البرامج الثقيلة في الخلفية. "
        "خفض دقة الرسم أو DLSS لا يرفع الإطارات هنا لأن الحد هو المعالج، "
        "و NVIDIA Reflex ميزة لتقليل التأخير (latency) وليست حلاً لحد المعالج."
    )
    return text, fix


def _gpu(v: Verdict, e: EventWindow) -> tuple[str, str]:
    growth = _num(v, "gpu_busy_growth_ms")
    if growth is not None:
        text = f"زاد عمل كرت الشاشة في الإطار البطيء بمقدار {growth:.1f} ms عن الإطارات التي قبله."
    else:
        ratio = _num(v, "gpu_busy_ratio") or 0.0
        threshold = _num(v, "gpu_bound_threshold") or 0.75
        text = (
            f"{_event_word(e)} كان كرت الشاشة مشغولاً {ratio:.0%} من زمن الإطار "
            f"(يُعتبر الكرت هو الحد من {threshold:.0%})."
        )
        util = _num(v, "nvml_gpu_util_pct")
        if util is not None:
            text += f" وقراءة NVML للاستخدام {util:.0f}%."
    fix = (
        "إن كانت اللعبة تدعم DLSS أو Render Scale فاستخدمه (Quality أو Balanced) بدل خفض الدقة تحت "
        "الدقة الأصلية للشاشة؛ وإلا فخفّض أثقل إعدادات الرسم على كرت الشاشة: جودة الظلال، "
        "Ambient Occlusion، Volumetrics، والانعكاسات."
    )
    return text, fix


def _cap(v: Verdict, e: EventWindow) -> tuple[str, str]:
    multiple, hz = _num(v, "refresh_multiple"), _num(v, "refresh_hz")
    if multiple is not None and hz is not None:
        text = (
            f"زمن الإطار يساوي تقريباً {multiple:.0f} أضعاف فترة تحديث الشاشة عند {hz:.0f} Hz، "
            "ولم يزد فيه عمل المعالج ولا كرت الشاشة بما يكفي لتفسيره. مع V-Sync بدون VRR، "
            "الإطار الذي يفوته موعد التحديث ينتظر التحديث التالي فيتضاعف زمنه."
        )
        fix = (
            "إن كان V-Sync مفعّلاً داخل اللعبة أو في إعدادات NVIDIA لهذه اللعبة، فإطفاؤه يزيل هذا الانتظار، "
            "مقابل احتمال ظهور تمزق في الصورة. القرار بين الثبات وأقل تأخير قرارك."
        )
        return text, fix
    cap = _num(v, "cap_fps")
    wait = _num(v, "cpu_wait_ratio")
    text = f"{_event_word(e)} الإطارات ثابتة عند"
    text += f" نحو {cap:.0f} FPS" if cap is not None else " قيمة واحدة"
    text += f" والمعالج ينتظر {wait:.0%} من زمن الإطار" if wait is not None else ""
    text += ": يبدو أنه حدّ إطارات، وليس ضعفاً في المعالج أو كرت الشاشة."
    fix = (
        "حدّد مصدر الحد: حد الإطارات داخل اللعبة أو في خيارات التشغيل، أو Max Frame Rate في إعدادات NVIDIA "
        "لهذه اللعبة، أو Reflex مع G-SYNC و V-Sync. الحد الذي يضعه Reflex تلقائياً لا يُرفع برقم؛ "
        "يختفي فقط بإطفاء V-Sync أو G-SYNC لهذه اللعبة إن كان هدفك 300 ثابتاً، مع احتمال ظهور تمزق."
    )
    return text, fix


def _vram(v: Verdict, e: EventWindow) -> tuple[str, str]:
    text = (
        f"استخدام ذاكرة كرت الشاشة وصل {_num(v, 'vram_used_mb') or 0:.0f} من "
        f"{_num(v, 'vram_total_mb') or 0:.0f} MB ({_num(v, 'vram_used_fraction') or 0:.0%}) وقت المشكلة. "
        "إن امتلأت فعلاً، ينقل مدير ذاكرة الفيديو في Windows بعض البيانات إلى ذاكرة الجهاز عبر PCIe، "
        "وقد تظهر قفزات. الاستخدام المرتفع وحده لا يثبت الامتلاء، فكثير من الألعاب تملأ الذاكرة كتخزين مؤقت."
    )
    fix = (
        "خفّض جودة الـ Textures أو ميزانية الـ Texture Streaming داخل اللعبة، وأغلق البرامج التي تستخدم "
        "كرت الشاشة أثناء اللعب (متصفح بتسريع العتاد، Discord، فيديو على الشاشة الثانية)."
    )
    return text, fix


def _clock(v: Verdict, e: EventWindow) -> tuple[str, str]:
    text = f"تردد كرت الشاشة نزل إلى {_num(v, 'graphics_clock_mhz') or 0:.0f} MHz"
    base = _num(v, "baseline_clock_mhz")
    text += f" مقابل {base:.0f} MHz المعتاد تحت الحمل" if base is not None else ""
    reasons = v.value("throttle_reasons")
    reported = isinstance(reasons, str) and reasons != "none reported"
    if reported:
        text += f". السبب الذي يذكره التعريف: {reasons}."
    else:
        text += ". التعريف لم يذكر سبباً (حرارة أو طاقة)، فقد يكون تغيراً في الحمل نفسه."
    if reported and "thermal" in str(reasons):
        fix = "السبب حراري: راجع منحنى المراوح وتهوية الصندوق والغبار."
    elif reported:
        fix = (
            "الكرت عند حد الطاقة أو تباطؤ عتادي؛ حد الطاقة طبيعي تحت الحمل الكامل، لكن إن تكرر مع القفزات "
            "فراجع Power Limit في أداة كرت الشاشة."
        )
    else:
        fix = "لا يوجد إجراء مؤكد؛ كرر الالتقاط وانظر هل يتكرر الانخفاض في نفس المشهد."
    return text, fix


def _background(v: Verdict, e: EventWindow) -> tuple[str, str]:
    name = v.subject or "عملية غير معروفة"
    text = (
        f"العملية {name} قفزت إلى {_num(v, 'process_cpu_pct') or 0:.0f}% من نواة واحدة "
        f"(المعتاد في هذا الالتقاط {_num(v, 'process_baseline_cpu_pct') or 0:.0f}%) في نفس وقت المشكلة."
    )
    faults = _num(v, "process_hard_faults_per_s")
    if faults:
        text += f" وسُجّلت معها {faults:.0f} قراءة صفحات من القرص في الثانية (أعلى قيمة لها في الحدث)."
    if v.subject and is_protected_process(v.subject):
        fix = (
            f"{name} عملية نظام أو حماية أو مكافحة غش، ولا تُغلق. إن تكررت مع القفزات فهي غالباً فحص أو تحديث؛ "
            "أجّل عملها خارج وقت اللعب، وقرار أي استثناء أمني قرارك أنت."
        )
    else:
        fix = f"أغلق {name} أثناء اللعب أو أجّل عمله (التحديثات، المزامنة، الفحص المجدول)."
    return text, fix


def _memory(v: Verdict, e: EventWindow) -> tuple[str, str]:
    text = (
        f"الـ Commit وصل {_num(v, 'commit_fraction') or 0:.0%} من الحد، والذاكرة المتاحة "
        f"{_num(v, 'ram_available_mb') or 0:.0f} MB، وقراءات الصفحات من القرص (hard faults) "
        f"{_num(v, 'hard_faults_per_s') or 0:.0f} في الثانية."
    )
    if v.value("paging") == "yes":
        text += (
            " هذا يعني قراءة كثيفة من القرص وقت المشكلة؛ مع ذاكرة ممتلئة يرجّح أنها من ملف الترحيل، "
            "لكنها قد تكون أيضاً تحميل ملفات اللعبة نفسها."
        )
    else:
        text += " لا توجد قراءة كثيفة من القرص الآن؛ هذا خطر محتمل وليس سبباً مؤكداً."
    fix = (
        "أغلق البرامج المستهلكة للذاكرة قبل اللعب، واجعل ملف الترحيل (page file) يُدار من النظام أو "
        "كبّره؛ صغره يسبب أيضاً رسالة DirectX عن حجم ملف الترحيل في بعض الألعاب. هذا إعداد نظام تغيّره أنت."
    )
    return text, fix


def _unknown(v: Verdict, e: EventWindow) -> tuple[str, str]:
    if v.value("cpu_waited") == "yes":
        text = (
            f"{_event_word(e)} لم يكن المعالج مشغولاً ولا كرت الشاشة؛ اللعبة كانت تنتظر شيئاً "
            "(قراءة من القرص، تجميع shaders، أو مزامنة داخلية). الأدلة لا تكفي لتحديد السبب."
        )
    else:
        text = f"{_event_word(e)} لا توجد أدلة كافية لتحديد السبب."
    fix = (
        "أعد الالتقاط مع الحساسات وكرر نفس المشهد. إن ظهرت القفزة أول مرة فقط عند دخول مكان جديد "
        "فالأرجح تجميع shaders، وتختفي في المرات التالية."
    )
    return text, fix


BUILDERS: dict[Cause, Callable[[Verdict, EventWindow], tuple[str, str]]] = {
    Cause.FRAME_CAP: _cap,
    Cause.CPU_BOUND: _cpu,
    Cause.GPU_BOUND: _gpu,
    Cause.VRAM_NEAR_FULL: _vram,
    Cause.GPU_CLOCK_DROP: _clock,
    Cause.BACKGROUND_PROCESS: _background,
    Cause.MEMORY_PRESSURE: _memory,
    Cause.UNKNOWN: _unknown,
}


def explain(verdict: Verdict, event: EventWindow) -> ExplainedVerdict:
    explanation, fix = BUILDERS[verdict.cause](verdict, event)
    return ExplainedVerdict(
        title=TITLES_AR[verdict.cause],
        confidence=CONFIDENCE_AR[verdict.confidence],
        explanation=explanation,
        fix=fix,
        caveats=tuple(CAVEATS_AR[c] for c in verdict.caveats),
    )
