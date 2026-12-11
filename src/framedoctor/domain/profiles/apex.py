"""Apex Legends profile: CPU-light settings for high, steady frame rates, in three modes.

File keys were read from a real install (Saved Games\\Respawn\\Apex\\local).
The link between a file value and the in-game menu label is not documented by
EA or Respawn, so ``mapping_verified`` stays False until a write is confirmed
in the game's own menu. No claim here is a measured gain; each change has to
be measured before and after.

Balanced and Quality raise only options the menu sets with a single key
(model detail, effects detail, sun shadow coverage and detail, ambient
occlusion, volumetric lighting). Spot shadows, ragdolls and impact marks stay
at their lowest value in every mode: the spot shadow menu option sets several
keys together, and ragdolls and impact marks are CPU work that piles up in
fights.
"""

from __future__ import annotations

from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.model import GameProfile, Impact, ProfileFile, Recommendation, ValueRange
from framedoctor.domain.profiles.tuning import Mode, pick

BOOL = ValueRange(allowed=("0", "1"))

_VIDEO = "videoconfig"
_SETTINGS = "settings_cfg"
_LAUNCH = "launch_options"
DEFAULT_FPS_MAX = "300"  # used when the display's refresh rate is unknown
LEVEL3 = {"0": "Low", "1": "Medium", "2": "High"}


def _fps_max(hw: Hardware) -> str:
    if hw.refresh_hz and 30 <= hw.refresh_hz <= 1000:
        return str(hw.refresh_hz)
    return DEFAULT_FPS_MAX


def recommendations(mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    effects = pick(mode, "0", "1", "2")
    model = pick(mode, "0.6", "0.8", "1.0")
    coverage = pick(mode, "0", "1", "1")
    cascade = pick(mode, "512", "512", "1024")
    volumetric = pick(mode, "0", "0", "1")
    ssao = pick(mode, "0", "1", "2")
    fps_max = _fps_max(hw)
    rows = [
        Recommendation(
            _VIDEO, "setting.mat_vsync_mode", "0", "V-Sync: Disabled", (Impact.LATENCY, Impact.PACING),
            "V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه.",
            ValueRange(allowed=("0", "1", "2", "3", "4")),
            reason_en="V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next "
            "one, doubling its time.",
        ),
        Recommendation(
            _VIDEO, "setting.dvs_enable", "0", "Adaptive Resolution FPS Target: 0 (off)", (Impact.GPU, Impact.PACING),
            "الدقة التكيفية تخفض دقة الرسم تحت الدقة الأصلية عند الضغط؛ نبقي الرسم على الدقة الأصلية.",
            BOOL,
            reason_en="Adaptive resolution drops below native resolution under load; rendering stays at native.",
        ),
        Recommendation(
            _VIDEO, "setting.particle_cpu_level", effects, f"Effects Detail: {LEVEL3[effects]}", (Impact.CPU,),
            "المؤثرات والانفجارات في القتال من أثقل ما يقع على المعالج؛ Low يقلل عملها.",
            ValueRange(allowed=("0", "1", "2")),
            reason_en="Effects and explosions in fights are among the heaviest CPU loads; Low reduces their work.",
        ),
        Recommendation(
            _VIDEO, "setting.cl_ragdoll_maxcount", "0", "Ragdolls: Low", (Impact.CPU,),
            "فيزياء الجثث (ragdolls) تُحسب على المعالج، وتكثر في القتال الجماعي.",
            ValueRange(minimum=0, maximum=64),
            reason_en="Ragdoll physics runs on the CPU and piles up in team fights.",
        ),
        Recommendation(
            _VIDEO, "setting.r_lod_switch_scale", model, f"Model Detail: {LEVEL3[pick(mode, '0', '1', '2')]}",
            (Impact.CPU, Impact.GPU),
            "تفاصيل النماذج الأقل تعني draw calls أقل يرسلها المعالج لكل إطار.",
            ValueRange(allowed=("0.6", "0.8", "1.0")),
            reason_en="Lower model detail means fewer draw calls the CPU sends each frame.",
        ),
        Recommendation(
            _VIDEO, "setting.csm_coverage", coverage, f"Sun Shadow Coverage: {'High' if coverage == '1' else 'Low'}",
            (Impact.CPU, Impact.GPU),
            "تغطية ظلال الشمس الأوسع تضيف طبقات ظل يرسمها المعالج وكرت الشاشة في كل إطار.",
            BOOL,
            reason_en="Wider sun shadow coverage adds shadow cascades the CPU and GPU draw every frame.",
        ),
        Recommendation(
            _VIDEO, "setting.csm_cascade_res", cascade, f"Sun Shadow Detail: {'High' if cascade == '1024' else 'Low'}",
            (Impact.GPU, Impact.CPU),
            "دقة ظلال الشمس الأقل تخفف عمل كرت الشاشة، مع أثر بصري محدود في اللعب التنافسي.",
            ValueRange(allowed=("512", "1024", "2048")),
            reason_en="Lower sun shadow resolution lightens the GPU, with little visual effect in competitive play.",
        ),
        Recommendation(
            _VIDEO, "setting.shadow_enable", "0", "Spot Shadow Detail: Disabled", (Impact.CPU, Impact.GPU),
            "ظلال الأضواء النقطية تضيف رسم ظلال إضافياً في الأماكن المغلقة. هذا الخيار يغيّر عدة مفاتيح معاً في "
            "القائمة، لذلك يبقى مطفأً في كل الأوضاع؛ شغّله من قائمة اللعبة إن أردته.",
            BOOL,
            reason_en="Spot light shadows add extra shadow drawing indoors. The menu sets several keys together for "
            "this option, so it stays off in every mode; turn it on in the game's menu if you want it.",
        ),
        Recommendation(
            _VIDEO, "setting.volumetric_lighting", volumetric,
            f"Volumetric Lighting: {'Enabled' if volumetric == '1' else 'Disabled'}", (Impact.GPU,),
            "الإضاءة الحجمية مكلفة على كرت الشاشة ولا تفيد في الرؤية التنافسية.",
            BOOL,
            reason_en="Volumetric lighting is costly on the GPU and does not help competitive visibility.",
        ),
        Recommendation(
            _VIDEO, "setting.ssao_quality", ssao,
            f"Ambient Occlusion Quality: {'Disabled' if ssao == '0' else LEVEL3[ssao]}", (Impact.GPU,),
            "Ambient Occlusion عمل إضافي على كرت الشاشة في كل إطار.",
            ValueRange(allowed=("0", "1", "2")),
            reason_en="Ambient occlusion is extra GPU work every frame.",
        ),
        Recommendation(
            _VIDEO, "setting.r_decals", "0", "Impact Marks: Disabled", (Impact.CPU,),
            "آثار الرصاص على الأسطح تتراكم في القتال وتضيف عملاً للمعالج.",
            ValueRange(minimum=0, maximum=10000),
            reason_en="Bullet marks pile up on surfaces in fights and add CPU work.",
        ),
        Recommendation(
            _SETTINGS, "gfx_nvnUseLowLatency", "1", "NVIDIA Reflex: Enabled", (Impact.LATENCY,),
            "Reflex يقلل طابور الإطارات بين المعالج وكرت الشاشة فيقل التأخير؛ لا يرفع حداً يفرضه المعالج.",
            BOOL,
            reason_en="Reflex shortens the frame queue between CPU and GPU, so latency drops; it does not raise a "
            "limit the CPU sets.",
        ),
        Recommendation(
            _LAUNCH, "+fps_max", fps_max, f"Launch option: +fps_max {fps_max}", (Impact.PACING,),
            "بدون +fps_max قد تستخدم اللعبة حداً افتراضياً أقل من هدفك (مصادر المجتمع تقول 144، وهذا غير مؤكد "
            "من مصدر رسمي). القيمة المقترحة تساوي تردد شاشتك. كاشف الـ frame cap في الالتقاط يُظهر الحد الفعلي.",
            ValueRange(minimum=30, maximum=1000),
            menu_producible=False,
            reason_en="Without +fps_max the game may use a default cap below your target (community sources say "
            "144; no official source confirms it). The suggested value is your display's refresh rate. The frame "
            "cap detector in a capture shows the real limit.",
        ),
    ]
    if hw.not_nvidia:
        rows = [r for r in rows if r.key != "gfx_nvnUseLowLatency"]  # Reflex needs an NVIDIA GPU
    return tuple(rows)


APEX = GameProfile(
    game_id="apex",
    name="Apex Legends",
    process_names=("r5apex.exe", "r5apex_dx12.exe", "EasyAntiCheat.exe", "EasyAntiCheat_EOS.exe"),
    launcher_process_names=("steam.exe", "EADesktop.exe", "EABackgroundService.exe"),
    anti_cheat="Easy Anti-Cheat",
    warning_ar=(
        "Apex تستخدم Easy Anti-Cheat. لم نجد بياناً رسمياً من EA أو Respawn يسمح بتعديل ملفات الإعدادات "
        "أو يمنعه، لذلك لا نغيّر إلا قيماً تستطيع قائمة اللعبة نفسها إنتاجها، في ملفات تكتبها اللعبة بنفسها، "
        "واللعبة والمشغّل مغلقان. اللعبة تعيد كتابة videoconfig.txt عند تغيير الإعدادات من القائمة."
    ),
    warning_en=(
        "Apex uses Easy Anti-Cheat. EA and Respawn have published nothing that allows or forbids editing the "
        "settings files, so only values the game's own menu can produce are changed, in files the game writes "
        "itself, with the game and its launcher closed. The game rewrites videoconfig.txt when settings change "
        "in its menu."
    ),
    files=(
        ProfileFile(_VIDEO, "Saved Games\\Respawn\\Apex\\local\\videoconfig.txt", "keyvalues", True,
                    base="saved_games", relative="Respawn\\Apex\\local\\videoconfig.txt"),
        ProfileFile(_SETTINGS, "Saved Games\\Respawn\\Apex\\local\\settings.cfg", "cfg", True,
                    base="saved_games", relative="Respawn\\Apex\\local\\settings.cfg"),
        ProfileFile(_LAUNCH, "Steam launch options (localconfig.vdf, app 1172470)", "launch_options", False),
    ),
    capture_names=("r5apex_dx12.exe", "r5apex.exe"),
    recommendations=recommendations(),
)
