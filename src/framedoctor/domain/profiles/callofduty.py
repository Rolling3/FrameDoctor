"""Call of Duty profile (Call of Duty HQ on Steam, Black Ops 7 build "cod26"), in s.1.0.cod26.txt.

The current build reads and writes ``%LOCALAPPDATA%\\Activision\\Call of Duty\\players\\
s.1.0.cod26.txt``; the ``options.*.cst`` files under Documents are left over from older titles and
are never touched. Every setting line lists the values the game accepts (``// one of ...`` or
``// <min> to <max>``), so every value here is one of the game's own. A setting is addressed as
``Name@<slot>``; the two ids after the slot are kept as they are.

Modes: Performance takes the lightest step of every option, Balanced the middle ones and Quality
the high ones (not the top steps, which need more than 8 GB of video memory). V-Sync and motion
blur stay off, Reflex on. Render resolution, upscaling (DLSS, FSR, XeSS), ray tracing, the frame-rate
caps' values, the video memory scale and every display, audio, HUD and gameplay option are left to
the player. Several menu names are taken from the file's own descriptions.

The game also keeps settings in the cloud (``ConfigCloudStorageEnabled``) and runs its hardware
detection again after a GPU or driver change, so a value can come back: use Verify after the first
start. Anti-cheat: RICOCHET (kernel driver while the game runs); Activision has published nothing
about this file either way. A new Call of Duty title uses a new file name, which needs a new profile.
"""

from __future__ import annotations

from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.model import GameProfile, Impact, ProfileFile, Recommendation, ValueRange
from framedoctor.domain.profiles.tuning import Mode, pick

FILE_ID = "settings"
STEAM_APP_ID = "1938090"
RELATIVE = "Activision\\Call of Duty\\players\\s.1.0.cod26.txt"
BOOL_TEXT = ValueRange(allowed=("true", "false"))
SYNC = ("disabled", "100%", "50%", "33%", "25%")


def _row(key: str, label: str, value: str, allowed: tuple[str, ...], impact: tuple[Impact, ...], reason_ar: str,
         reason_en: str, shown: str | None = None, lighter: ValueRange | None = None) -> Recommendation:
    return Recommendation(FILE_ID, key, value, f"{label}: {shown or value}", impact, reason_ar,
                          ValueRange(allowed=allowed), reason_en=reason_en, lighter=lighter)


TEXTURE_NAMES = {"0": "Very High", "1": "High", "2": "lower (2)", "3": "lowest (3)"}


def _textures(mode: Mode, hw: Hardware) -> str:
    """0 is the highest texture resolution, 3 the lowest (the file: "higher number means lower resolution").

    By video memory, as in the other profiles: 0 from about 10 GB, 1 from 6 GB, 2 from 4 GB, 3 below. Balanced
    stays at High or below; Quality takes what the memory allows. With the memory unknown: High."""
    if hw.vram_mb is None:
        return "1"
    best = "0" if hw.vram_at_least(10) else "1" if hw.vram_at_least(6) else "2" if hw.vram_at_least(4) else "3"
    return best if mode is Mode.QUALITY else max(best, "1")


def recommendations(mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    def by_mode(performance: str, balanced: str, quality: str) -> str:
        return pick(mode, performance, balanced, quality)

    quality_levels = ("Low Quality", "Medium Quality", "High Quality")
    rows = [
        _row("VSync@0", "V-Sync (gameplay)", "disabled", SYNC, (Impact.LATENCY, Impact.PACING),
             "V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه.",
             "V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next one, "
             "doubling its time."),
        _row("VSyncInMenu@0", "V-Sync (menus)", "disabled", SYNC, (Impact.LATENCY,),
             "نفس المبدأ في القوائم؛ يبقى مطفأ.", "The same in the menus; it stays off."),
        _row("NvidiaReflex@0", "NVIDIA Reflex Low Latency", by_mode("Enabled + boost", "Enabled", "Enabled"),
             ("Disabled", "Enabled", "Enabled + boost"), (Impact.LATENCY,),
             "Reflex يقصّر طابور الإطارات بين المعالج وكرت الشاشة فيقل التأخير؛ Boost يبقي تردد كرت الشاشة عاليًا "
             "لأقل تأخير في وضع الأداء.",
             "Reflex shortens the frame queue between CPU and GPU, so latency drops; Boost keeps the GPU clock high "
             "for the lowest latency in Performance."),
        _row("CapFps@0", "Custom Frame Rate Limit", "false", ("true", "false"), (Impact.PACING,),
             "سقف الإطارات المخصص مطفأ؛ Reflex يحدّ الطابور دون أن يقيّد معدل الإطارات.",
             "The custom frame-rate cap stays off; Reflex limits the queue without capping the frame rate.",
             shown="Off"),
        _row("DofEnable@0", "Depth of Field", "Off", ("Off", "On", "Script"), (Impact.GPU,),
             "عمق المجال يطمس ما حول الهدف عند التصويب؛ عمل إضافي ويحجب الرؤية.",
             "Depth of field blurs around the target when aiming; extra work that hides detail."),
        _row("MotionBlur@0", "World Motion Blur", "Off", ("Off", "On", "Cinematic Only"), (Impact.GPU, Impact.PACING),
             "ضبابية الحركة تطمس الصورة عند الالتفات السريع؛ تبقى مطفأة.",
             "Motion blur smears the picture on fast turns; it stays off."),
        _row("WeaponMotionBlur@0", "Weapon Motion Blur", "false", ("true", "false"), (Impact.GPU, Impact.PACING),
             "ضبابية حركة السلاح تبقى مطفأة لنفس السبب.", "Weapon motion blur stays off for the same reason.",
             shown="Off"),
        _row("TextureFilter@0", "Texture Filter Anisotropic", by_mode("aniso 4x", "aniso 8x", "aniso 16x"),
             ("aniso 2x", "aniso 4x", "aniso 8x", "aniso 16x"), (Impact.GPU,),
             "الترشيح المتباين يوضّح الخامات على الزوايا المائلة بكلفة صغيرة؛ يرتفع مع الوضع.",
             "Anisotropic filtering sharpens textures at slanted angles for a small cost; it rises with the mode.",
             # Performance never raises a lighter choice the player made.
             lighter=ValueRange(allowed=("aniso 2x",)) if mode is Mode.PERFORMANCE else None),
        _row("ShadingQuality@0", "Shading Quality", by_mode("Low", "Low", "High"), ("Low", "High"), (Impact.GPU,),
             "جودة التظليل تحدد دقة حسابات الإضاءة على الأسطح لكل بكسل.",
             "Shading quality sets how detailed the per-pixel lighting of surfaces is."),
        _row("ModelQuality@0", "Model Quality", by_mode(*quality_levels), quality_levels, (Impact.CPU, Impact.GPU),
             "جودة المجسّمات تحدد تفاصيل الشخصيات والأجسام البعيدة؛ الأقل يخفف المعالج وكرت الشاشة.",
             "Model quality sets the detail of characters and distant objects; lower lightens CPU and GPU."),
        _row("ParticleQuality@0", "Particle Quality", by_mode("very low", "medium", "high"),
             ("very low", "low", "medium", "high"), (Impact.GPU,),
             "الدخان والشرر والانفجارات تكثر في القتال؛ المستوى الأقل يقلل عملها.",
             "Smoke, sparks and explosions pile up in fights; a lower level reduces their work."),
        _row("BulletImpacts@0", "Bullet Impacts", by_mode("false", "true", "true"), ("true", "false"),
             (Impact.GPU,),
             "آثار الرصاص على الأسطح تتراكم في القتال؛ تُطفأ في وضع الأداء فقط.",
             "Bullet marks pile up on surfaces during fights; only Performance turns them off.",
             shown=by_mode("Off", "On", "On")),
        _row("PersistentDamageLayer@0", "Persistent Effects", by_mode("false", "false", "true"), ("true", "false"),
             (Impact.GPU, Impact.VRAM),
             "آثار الضرر الباقية تتراكم طوال الجولة؛ وضع الجودة وحده يشغّلها.",
             "Lasting damage marks accumulate over a round; only Quality turns them on.",
             shown=by_mode("Off", "Off", "On")),
        _row("DeferredPhysics@0", "Deferred Physics Quality", by_mode(*quality_levels), quality_levels,
             (Impact.CPU,),
             "فيزياء الحطام والأجسام المتطايرة عمل على المعالج؛ الأقل يخففه.",
             "Physics of debris and flying objects is CPU work; lower lightens it."),
        _row("ShadowQuality@0", "Shadow Quality", by_mode("Very_Low", "Medium", "High"),
             ("Very_Low", "Low", "Medium", "High", "Very_High"), (Impact.GPU, Impact.VRAM),
             "الظلال من أثقل الإعدادات على كرت الشاشة وذاكرته.",
             "Shadows are among the heaviest settings for the GPU and its memory."),
        _row("ShadowFilteringQuality@0", "Shadow Filtering", by_mode("Low", "Medium", "High"), ("Low", "Medium", "High"),
             (Impact.GPU,),
             "تنعيم حواف الظلال عمل إضافي على كرت الشاشة.", "Softening shadow edges is extra GPU work."),
        _row("ScreenSpaceShadowQuality@0", "Screen Space Shadows", by_mode("Off", "Off", "Low"), ("Off", "Low", "High"),
             (Impact.GPU,),
             "ظلال الشاشة الدقيقة تضيف مرورًا على كرت الشاشة؛ وضع الجودة وحده يشغّلها.",
             "Screen-space shadows add a GPU pass; only Quality turns them on."),
        _row("AmbientLightingQuality@0", "Ambient Lighting Quality", by_mode("Off", "Low", "Medium"),
             ("Off", "Low", "Medium", "High", "Ultra"), (Impact.GPU,),
             "الإضاءة المحيطة تُحسب على كرت الشاشة لكل إطار.", "Ambient lighting is computed on the GPU every frame."),
        _row("SSRQuality@0", "Screen Space Reflections", by_mode("Off", "Low", "Medium"), ("Off", "Low", "Medium", "High"),
             (Impact.GPU,),
             "الانعكاسات عمل إضافي على كرت الشاشة في كل إطار.", "Reflections are extra GPU work every frame."),
        _row("SSRQuality@1", "Screen Space Reflections (second entry)", by_mode("Off", "Low", "Medium"),
             ("Off", "Low", "Medium", "High"), (Impact.GPU,),
             "الملف يحفظ الإعداد في موضعين؛ يُضبطان معًا.", "The file keeps this option twice; both are set together."),
        _row("VolumetricQuality@0", "Volumetric Quality", by_mode("QUALITY_LOW", "QUALITY_MEDIUM", "QUALITY_HIGH"),
             ("QUALITY_LOW", "QUALITY_MEDIUM", "QUALITY_HIGH", "QUALITY_VERYHIGH"), (Impact.GPU,),
             "الضباب والإضاءة الحجمية ثقيلة على كرت الشاشة.", "Fog and volumetric lighting are heavy GPU work."),
        _row("VolumetricQuality@1", "Volumetric Quality (second entry)",
             by_mode("QUALITY_LOW", "QUALITY_MEDIUM", "QUALITY_HIGH"),
             ("QUALITY_LOW", "QUALITY_MEDIUM", "QUALITY_HIGH", "QUALITY_VERYHIGH"), (Impact.GPU,),
             "الملف يحفظ الإعداد في موضعين؛ يُضبطان معًا.", "The file keeps this option twice; both are set together."),
        _row("TerrainQuality@0", "Terrain Quality", by_mode("Very Low", "Medium", "Medium"),
             ("Very Low", "Low", "Medium", "High", "Very High"), (Impact.VRAM, Impact.GPU),
             "تفاصيل الأرض تكلّف ذاكرة كرت الشاشة؛ وضع الجودة يبقى عند المتوسط لبطاقات 8 GB.",
             "Terrain detail costs video memory; Quality stays at Medium for 8 GB cards."),
        _row("Tessellation@0", "Tessellation", by_mode("0_Off", "1_Near", "2_All"), ("0_Off", "1_Near", "2_All"),
             (Impact.GPU,),
             "التقسيم الدقيق يضيف تفاصيل للأسطح القريبة أو كلها؛ عمل إضافي على كرت الشاشة.",
             "Tessellation adds surface detail near you or everywhere; extra GPU work.",
             shown=by_mode("Off", "Near", "All")),
        _row("WaterCausticsMode@0", "Water Caustics", by_mode("Off", "Off", "Low Quality"),
             ("Off", "Low Quality", "High Quality"), (Impact.GPU,),
             "انعكاس الضوء تحت الماء مؤثر جمالي؛ وضع الجودة وحده يشغّله.",
             "Light patterns under water are cosmetic; only Quality turns them on."),
        _row("WeatherGridVolumesQuality@0", "Weather Grid Volumes", by_mode("Off", "Low", "Medium"),
             ("Off", "Low", "Medium", "High", "Ultra"), (Impact.GPU,),
             "السحب والطقس الحجمي ثقيلة على كرت الشاشة.", "Volumetric clouds and weather are heavy GPU work."),
    ]
    if mode is not Mode.PERFORMANCE:
        value = _textures(mode, hw)
        rows.append(_row("TextureQuality@0", "Texture Resolution", value, ("0", "1", "2", "3"),
                         (Impact.VRAM, Impact.PACING),
                         "الخامات تكلّف ذاكرة كرت الشاشة لا زمن الإطار ما دامت تتسع لها، وإذا لم تتسع تقطّع اللعب؛ "
                         "الرقم الأصغر دقة أعلى: 0 يحتاج نحو 10 GB و1 نحو 6 GB و2 نحو 4 GB.",
                         "Textures cost video memory, not frame time, while they fit, and stutter when they do not; "
                         "a lower number is a higher resolution: 0 needs about 10 GB, 1 about 6 GB, 2 about 4 GB.",
                         shown=TEXTURE_NAMES[value]))
    if hw.not_nvidia:
        rows = [r for r in rows if r.key != "NvidiaReflex@0"]  # Reflex needs an NVIDIA GPU
    return tuple(rows)


CALL_OF_DUTY = GameProfile(
    game_id="callofduty",
    name="Call of Duty",
    process_names=("cod.exe",),
    launcher_process_names=("steam.exe", "Battle.net.exe"),
    anti_cheat="RICOCHET (Activision has published nothing about the settings file either way)",
    warning_ar=(
        "Call of Duty تستخدم RICOCHET (برنامج تشغيل في النواة أثناء اللعب)، ولم تنشر Activision شيئًا عن تعديل ملف "
        "الإعدادات لا سماحًا ولا منعًا. نغيّر فقط قيمًا من القوائم التي يكتبها الملف نفسه بجانب كل إعداد، في ملف "
        "النسخة الحالية (s.1.0.cod26.txt)، واللعبة و Steam و Battle.net مغلقة. اللعبة تحفظ الإعدادات في السحابة وتعيد كشف "
        "الجهاز بعد تغيير كرت الشاشة أو التعريف، فقد ترجع قيمة؛ تحقق بعد أول تشغيل."
    ),
    warning_en=(
        "Call of Duty uses RICOCHET (a kernel driver while the game runs), and Activision has published nothing "
        "about editing the settings file either way. Only values from the lists the file itself gives next to each "
        "setting are changed, in the current build's file (s.1.0.cod26.txt), with the game, Steam and Battle.net "
        "closed. The "
        "game keeps settings in the cloud and detects the hardware again after a GPU or driver change, so a value "
        "may come back; use Verify after the first start."
    ),
    files=(
        ProfileFile(FILE_ID, "%LOCALAPPDATA%\\" + RELATIVE, "codtxt", True, base="local_app_data", relative=RELATIVE),
    ),
    capture_names=("cod.exe",),
    recommendations=recommendations(),
)
