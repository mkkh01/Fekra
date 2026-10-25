"""
🩺 فحص صحة النظام الشامل (زر "فحص النظام" في تيليغرام).

كل فحص يُنفَّذ حياً لحظة الضغط ويعيد:
    Check(group, name, level, detail, fix)
level ∈ {"ok", "warn", "fail"}
  * ok   → يعمل بشكل سليم
  * warn → يعمل لكن يحتاج انتباه
  * fail → مشكلة فعلية تمنع النظام من العمل بشكل صحيح

الفحوصات تعمل بالتوازي (ThreadPool) حتى يبقى الرد سريعاً (عادة < 3 ثوانٍ)،
ولا يستهلك الفحص من بينانس إلا ~8 وحدات وزن (من 6000 المسموحة بالدقيقة).
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone

from . import config, db, notify
from .cache import cache
from .market import VisionMarket

OK, WARN, FAIL = "ok", "warn", "fail"
ICON = {OK: "✅", WARN: "⚠️", FAIL: "❌"}

# مفاتيح النبض التي تكتبها الحلقات الخلفية في main.py
HB_SCHEDULER = "ct:hb:scheduler"
HB_MONITOR = "ct:hb:monitor"
BOOT_TS = "ct:boot_ts"


@dataclass
class Check:
    group: str
    name: str
    level: str
    detail: str
    fix: str = ""


def heartbeat(key):
    """تكتبها الحلقات الخلفية في كل دورة لتثبت أنها حية."""
    try:
        cache.set(key, f"{time.time():.0f}", ex=3600)
    except Exception:
        pass


def _age(key):
    v = cache.get(key)
    try:
        return time.time() - float(v) if v else None
    except Exception:
        return None


def _fmt_age(sec):
    if sec is None:
        return "غير معروف"
    if sec < 60:
        return f"{sec:.0f} ث"
    if sec < 3600:
        return f"{sec / 60:.0f} د"
    if sec < 86400:
        return f"{sec / 3600:.1f} س"
    return f"{sec / 86400:.1f} يوم"


def _json(v, default):
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _tz(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ═══════════════════════════ 1) بينانس ═══════════════════════════
def check_binance():
    out = []
    g = "🌐 بينانس"
    md = VisionMarket()
    status = VisionMarket.provider_status()
    if status.startswith("cooldown"):
        out.append(Check(g, "الاتصال", FAIL, status,
                         "حظر مؤقت من بينانس — النظام يتوقف تلقائياً عن الطلبات حتى انتهاء المهلة ثم يعود وحده."))
        return out

    # الاتصال + زمن الاستجابة + فرق التوقيت (ضروري للتداول الحي بالتوقيع)
    try:
        t0 = time.monotonic()
        r = md._get("/api/v3/time")
        lat = (time.monotonic() - t0) * 1000
        server_ms = int(r.json()["serverTime"])
        drift = abs(server_ms - time.time() * 1000)
        weight = r.headers.get("x-mbx-used-weight-1m", "?")
        base = VisionMarket._active_base.replace("https://", "")
        lvl = OK if lat < 1500 else WARN
        out.append(Check(g, "الاتصال", lvl, f"{base} | {lat:.0f}ms",
                         "" if lvl == OK else "استجابة بطيئة من بينانس — راقب إن تكررت."))
        lvl = OK if drift < 1000 else (WARN if drift < 5000 else FAIL)
        out.append(Check(g, "تزامن الساعة", lvl, f"فرق {drift:.0f}ms",
                         "" if lvl == OK else "ساعة الخادم منحرفة — التداول الحي سيُرفض (recvWindow)."))
        try:
            ip_w = int(weight)
        except Exception:
            ip_w = None
        own = VisionMarket.own_weight_1m()
        lvl = OK if own < 600 else (WARN if own < 1500 else FAIL)
        out.append(Check(g, "استهلاك نظامنا", lvl, f"{own} / 6000 وحدة بالدقيقة",
                         "" if lvl == OK else "نظامنا يرسل طلبات أكثر من المتوقع — راجع حلقات الفحص."))
        if ip_w is not None:
            lvl = OK if ip_w < 4800 else (WARN if ip_w < 5700 else FAIL)
            out.append(Check(g, "إجمالي عنوان IP", lvl,
                             f"{ip_w} / 6000 (مشترك مع خدمات أخرى على Render)",
                             "" if lvl == OK else
                             "عنوان IP الصادر من Render مشترك مع عملاء آخرين يستهلكون حد بينانس — "
                             "استهلاكنا نحن منخفض؛ إن تكرر الحظر فالحل خادم بعنوان IP ثابت خاص."))
    except Exception as e:
        out.append(Check(g, "الاتصال", FAIL, str(e)[:120],
                         "تعذّر الوصول لخوادم بينانس — تحقق من شبكة Render أو منطقة الخادم (frankfurt)."))
        return out

    # الأسعار المجمّعة لكل العملات في طلب واحد
    syms = list(getattr(config, "SNIPER_SYMBOLS", config.ALL_SYMBOLS))
    try:
        px = md.prices(syms)
        miss = [s for s in syms if not px.get(s)]
        lvl = OK if not miss else (WARN if len(miss) <= 2 else FAIL)
        out.append(Check(g, "الأسعار الحية", lvl, f"{len(px)}/{len(syms)} عملة",
                         "" if not miss else f"عملات بلا سعر: {', '.join(miss[:6])}"))
    except Exception as e:
        out.append(Check(g, "الأسعار الحية", FAIL, str(e)[:120], "فشل الاستعلام المجمّع عن الأسعار."))

    # حداثة شموع 15m (آخر شمعة يجب أن تكون الحالية)
    try:
        df = md.klines("BTCUSDT", "15m", 3)
        last_open = _tz(df.iloc[-1]["open_time"].to_pydatetime())
        lag = (datetime.now(timezone.utc) - last_open).total_seconds()
        lvl = OK if lag < 1200 else FAIL
        out.append(Check(g, "شموع 15m", lvl, f"آخر شمعة {last_open.strftime('%H:%M')} UTC",
                         "" if lvl == OK else "بيانات الشموع متأخرة — الإشارات قد تكون قديمة."))
    except Exception as e:
        out.append(Check(g, "شموع 15m", FAIL, str(e)[:120], "تعذّر جلب الشموع."))

    # مفاتيح API (للتداول الحي)
    has_key = bool(getattr(config, "BINANCE_API_KEY", ""))
    has_sec = bool(getattr(config, "BINANCE_API_SECRET", ""))
    if getattr(config, "LIVE_TRADING", False) and not (has_key and has_sec):
        out.append(Check(g, "مفاتيح API", FAIL, "LIVE_TRADING=1 بدون مفاتيح",
                         "أضف BINANCE_API_KEY و BINANCE_API_SECRET في Render أو أعد LIVE_TRADING=0."))
    else:
        out.append(Check(g, "مفاتيح API", OK,
                         "مضبوطة" if has_key and has_sec else "غير مطلوبة (تداول ورقي)"))
    return out


# ═══════════════════════════ 2) البنية التحتية ═══════════════════════════
def check_infra():
    out = []
    g = "🗄️ البنية التحتية"
    # Supabase
    try:
        t0 = time.monotonic()
        ok = db.health()
        lat = (time.monotonic() - t0) * 1000
        if not ok:
            out.append(Check(g, "Supabase", FAIL, "SELECT 1 فشل", "تحقق من DATABASE_URL."))
        else:
            lvl = OK if lat < 1500 else WARN
            out.append(Check(g, "Supabase", lvl, f"{lat:.0f}ms",
                             "" if lvl == OK else "قاعدة البيانات بطيئة."))
            sch = db.schema_ok()
            out.append(Check(g, "مخطط الجداول", OK if sch else FAIL,
                             "مكتمل" if sch else "أعمدة ناقصة",
                             "" if sch else "أعد النشر ليُطبّق ensure_schema الترحيلات."))
    except Exception as e:
        out.append(Check(g, "Supabase", FAIL, str(e)[:120], "تعذّر الاتصال بقاعدة البيانات."))

    # Redis
    try:
        t0 = time.monotonic()
        ok = cache.ping()
        lat = (time.monotonic() - t0) * 1000
        if cache.mode != "redis":
            out.append(Check(g, "Redis", WARN, "يعمل على الذاكرة الداخلية (fallback)",
                             "REDIS_URL غير متاح — النظام يعمل لكن الأقفال والكاش لا تُشارك بين العمليات."))
        elif ok:
            out.append(Check(g, "Redis", OK, f"{lat:.0f}ms"))
        else:
            out.append(Check(g, "Redis", FAIL, "ping فشل", "تحقق من REDIS_URL."))
    except Exception as e:
        out.append(Check(g, "Redis", FAIL, str(e)[:120], "تعذّر الاتصال بـ Redis."))

    # Telegram + Webhook
    if not config.BOT_TOKEN:
        out.append(Check(g, "Telegram", FAIL, "BOT_TOKEN غير مضبوط", "أضف BOT_TOKEN."))
    else:
        try:
            ok, info = notify._api("getWebhookInfo", {}, timeout=8)
            if not ok:
                out.append(Check(g, "Telegram", FAIL, str(info)[:120], "توكن البوت غير صالح؟"))
            else:
                info = info.get("result", {}) if isinstance(info, dict) else {}
                pend = int(info.get("pending_update_count", 0) or 0)
                last_err = info.get("last_error_message") or ""
                err_age = time.time() - int(info.get("last_error_date", 0) or 0)
                if not info.get("url"):
                    out.append(Check(g, "Telegram Webhook", FAIL, "غير مسجّل",
                                     "اضبط PUBLIC_URL ثم أعد النشر لتسجيل الـ webhook."))
                elif last_err and err_age < 900:
                    out.append(Check(g, "Telegram Webhook", WARN,
                                     f"خطأ قبل {_fmt_age(err_age)}: {last_err[:70]}",
                                     "تيليغرام لم يتمكن من الوصول للخادم مؤخراً."))
                elif pend > 20:
                    out.append(Check(g, "Telegram Webhook", WARN, f"{pend} تحديث معلّق",
                                     "الخادم لا يعالج الرسائل بسرعة كافية."))
                else:
                    out.append(Check(g, "Telegram", OK, f"Webhook سليم | معلّق: {pend}"))
        except Exception as e:
            out.append(Check(g, "Telegram", FAIL, str(e)[:120], "تعذّر الاتصال بتيليغرام."))
    return out


# ═══════════════════════════ 3) المحرك والجدولة ═══════════════════════════
def check_engine():
    out = []
    g = "⚙️ المحرك والجدولة"
    interval = config.SCAN_INTERVAL_SEC
    now = datetime.now(timezone.utc)

    if not config.RUN_SCHEDULER:
        out.append(Check(g, "المجدول", FAIL, "RUN_SCHEDULER=0 (الفحص الآلي معطّل)",
                         "اضبط RUN_SCHEDULER=1 في Render."))
    if not getattr(config, "ENABLE_SNIPER", True):
        out.append(Check(g, "محرك SNIPER", FAIL, "ENABLE_SNIPER=0", "اضبط ENABLE_SNIPER=1."))

    # آخر دورة مسجلة
    c = None
    try:
        c = db.last_cycle()
    except Exception as e:
        out.append(Check(g, "آخر دورة", FAIL, str(e)[:120], "تعذّر قراءة الدورات."))
    if c:
        age = (now - _tz(c["ended_at"])).total_seconds()
        dur = (c.get("duration_ms") or 0) / 1000
        lvl = OK if age <= interval * 2.5 else (WARN if age <= interval * 5 else FAIL)
        out.append(Check(g, "آخر دورة", lvl, f"#{c['id']} قبل {_fmt_age(age)} | مدتها {dur:.1f} ث",
                         "" if lvl == OK else "المجدول متأخر أو متوقف — أعد تشغيل الخدمة إن استمر."))
        if dur > interval * 0.8:
            out.append(Check(g, "مدة الدورة", WARN, f"{dur:.1f} ث من {interval} ث",
                             "الدورة تقترب من الفاصل الزمني — قد تتداخل الدورات."))
        symbols = list(getattr(config, "SNIPER_SYMBOLS", config.ALL_SYMBOLS))
        scanned = int(c.get("scanned_day") or 0)
        lvl = OK if scanned >= len(symbols) else (WARN if scanned > 0 else FAIL)
        out.append(Check(g, "تغطية الفحص", lvl, f"{scanned}/{len(symbols)} عملة",
                         "" if lvl == OK else "لم تُفحص كل العملات في آخر دورة."))
        errs = [e for e in _json(c.get("errors"), []) if e]
        if errs:
            out.append(Check(g, "أخطاء آخر دورة", WARN, f"{len(errs)} خطأ: {str(errs[0])[:90]}",
                             "راجع السبب أدناه."))
    elif config.RUN_SCHEDULER:
        out.append(Check(g, "آخر دورة", FAIL, "لا توجد دورات مسجلة", "المجدول لم يبدأ بعد."))

    # نبض الخيوط الخلفية
    hs = _age(HB_SCHEDULER)
    if config.RUN_SCHEDULER and hs is not None:
        lvl = OK if hs <= interval * 2.5 else FAIL
        out.append(Check(g, "خيط المجدول", lvl, f"آخر نبض قبل {_fmt_age(hs)}",
                         "" if lvl == OK else "خيط المجدول متوقف — أعد تشغيل الخدمة."))
    hm = _age(HB_MONITOR)
    if hm is None:
        out.append(Check(g, "مراقبة TP/SL", WARN, "لا يوجد نبض بعد (يظهر بعد أول نشر)",
                         "إن استمر بعد دقيقتين من النشر فخيط المراقبة لا يعمل."))
    else:
        lim = max(30, config.MONITOR_INTERVAL_SEC * 6)
        lvl = OK if hm <= lim else FAIL
        out.append(Check(g, "مراقبة TP/SL", lvl,
                         f"كل {config.MONITOR_INTERVAL_SEC} ث | آخر نبض قبل {_fmt_age(hm)}",
                         "" if lvl == OK else "خيط مراقبة الأهداف متوقف — الصفقات المفتوحة لا تُدار!"))

    boot = _age(BOOT_TS)
    if boot is not None:
        out.append(Check(g, "مدة التشغيل", OK, f"منذ {_fmt_age(boot)}"))

    # الأخطاء المسجلة خلال آخر ساعة
    try:
        rows = db.q_all("SELECT ts, msg FROM events WHERE level='ERR' "
                        "AND ts > NOW() - INTERVAL '1 hour' ORDER BY id DESC LIMIT 20")
        if rows:
            out.append(Check(g, "سجل الأخطاء (ساعة)", WARN if len(rows) < 10 else FAIL,
                             f"{len(rows)} خطأ — آخرها: {str(rows[0]['msg']).splitlines()[0][:90]}",
                             "أخطاء متكررة تشير لمشكلة مستمرة."))
        else:
            out.append(Check(g, "سجل الأخطاء (ساعة)", OK, "لا أخطاء"))
    except Exception:
        pass
    return out


# ═══════════════════════════ 4) الصفقات والمخاطر ═══════════════════════════
def check_trading():
    out = []
    g = "💼 الصفقات والمخاطر"
    mode = "حي 🔴 (أموال حقيقية)" if getattr(config, "LIVE_TRADING", False) else "ورقي 📝"
    out.append(Check(g, "وضع التداول", OK, mode))
    try:
        eq = db.realized_equity()
        start = config.PAPER_EQUITY
        pnl = (eq - start) / start * 100 if start else 0
        lvl = OK if pnl > -10 else (WARN if pnl > -20 else FAIL)
        out.append(Check(g, "الرصيد", lvl, f"${eq:,.2f} ({pnl:+.2f}%)",
                         "" if lvl == OK else "تراجع كبير في الرصيد — راجع الصفقات الخاسرة."))
    except Exception as e:
        out.append(Check(g, "الرصيد", FAIL, str(e)[:100], "تعذّر حساب الرصيد."))

    try:
        halted = db.get_state("halted", "")
        out.append(Check(g, "إيقاف الحماية", WARN if halted else OK,
                         halted or "غير مفعّل",
                         "النظام أوقف فتح صفقات جديدة بسبب حدود الخسارة." if halted else ""))
    except Exception:
        pass

    try:
        pos = db.open_positions()
        mx = config.RISK.get("max_concurrent", 4)
        out.append(Check(g, "الصفقات المفتوحة", OK if len(pos) <= mx else WARN, f"{len(pos)} / {mx}"))
        bad, old, retired = [], [], []
        now = datetime.now(timezone.utc)
        for p in pos:
            if not float(p.get("tp") or 0) or not float(p.get("sl") or 0):
                bad.append(p["symbol"])
            et = _tz(p.get("entry_time"))
            hold = float(p.get("hold_hours") or 24)
            if et and (now - et).total_seconds() / 3600 > hold + 1:
                old.append(p["symbol"])
            if p.get("system") != "SNIPER":
                retired.append(f"{p['symbol']}({p.get('system')})")
        if bad:
            out.append(Check(g, "سلامة الأهداف", FAIL, f"بلا TP/SL: {', '.join(bad)}",
                             "صفقات بلا هدف أو وقف — يجب إغلاقها يدوياً."))
        if old:
            out.append(Check(g, "صفقات عالقة", WARN, f"تجاوزت مدة الاحتفاظ: {', '.join(old)}",
                             "مراقبة الوقت لم تغلقها — تحقق من خيط المراقبة."))
        if retired:
            out.append(Check(g, "أنظمة ملغاة", WARN, ", ".join(retired[:5]),
                             "صفقات من DAY/FALCON ما زالت مفتوحة."))
    except Exception as e:
        out.append(Check(g, "الصفقات المفتوحة", FAIL, str(e)[:100], "تعذّر قراءة الصفقات."))
    return out


# ═══════════════════════════ التشغيل والعرض ═══════════════════════════
def run_checks():
    groups = [check_binance, check_infra, check_engine, check_trading]
    results = []
    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        futures = [(fn, pool.submit(fn)) for fn in groups]
        for fn, fut in futures:
            try:
                results.extend(fut.result(timeout=25))
            except Exception as e:
                results.append(Check("🧪 الفحص", fn.__name__, FAIL, f"تعذّر تنفيذ الفحص: {e}"[:120]))
    return results


def render(results=None):
    t0 = time.monotonic()
    results = results if results is not None else run_checks()
    took = time.monotonic() - t0
    now = datetime.now(timezone.utc)
    fails = [r for r in results if r.level == FAIL]
    warns = [r for r in results if r.level == WARN]
    oks = [r for r in results if r.level == OK]

    if fails:
        verdict = f"🔴 توجد {len(fails)} مشكلة تحتاج تدخّل"
    elif warns:
        verdict = f"🟡 النظام يعمل — مع {len(warns)} تنبيه"
    else:
        verdict = "🟢 النظام يعمل بشكل سليم 100% — لا توجد أي مشاكل"

    lines = ["🩺 فحص صحة النظام الشامل", "",
             verdict,
             f"🕐 {now.strftime('%Y-%m-%d %H:%M:%S')} UTC | ⏱️ {took:.1f} ث",
             f"📋 {len(results)} فحص: ✅ {len(oks)}  ⚠️ {len(warns)}  ❌ {len(fails)}"]

    current = None
    for r in results:
        if r.group != current:
            current = r.group
            lines.extend(["", "━━━━━━━━━━━━━━", current])
        lines.append(f"{ICON[r.level]} {r.name}: {r.detail}")

    lines.extend(["", "━━━━━━━━━━━━━━"])
    problems = fails + warns
    if problems:
        lines.append("🚨 المشاكل المكتشفة والحل المقترح")
        for i, r in enumerate(problems, 1):
            lines.append(f"{i}. {ICON[r.level]} {r.name}: {r.detail}")
            if r.fix:
                lines.append(f"   💡 {r.fix}")
    else:
        lines.append("✅ لا توجد مشاكل — جميع الأنظمة تعمل بكفاءة")

    text = "\n".join(lines)
    return text if len(text) <= 4000 else text[:3990] + "\n…"
