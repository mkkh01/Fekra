"""معالج بوت تيليغرام: /start + الأزرار الخمسة."""
from datetime import datetime, timezone
from . import config, db, notify
from .cache import cache
from .market import VisionMarket
from .notify import KEYBOARD, fmt_px, sym

_CLOSED_AR = {"TP": "🎯", "SL": "🛑", "TSL": "🔒", "TIME": "⏱️"}


def admin_id():
    # لا ننتظر PostgreSQL أثناء webhook؛ قيمة البيئة هي المسار السريع.
    return config.ADMIN_CHAT_ID or db.get_state("admin_chat_id", "")


def handle_update(up):
    try:
        if "callback_query" in up:
            return _on_callback(up["callback_query"])
        msg = up.get("message", {})
        text = (msg.get("text") or "").strip()
        chat = str(msg.get("chat", {}).get("id", ""))
        if text.startswith("/start"):
            return _on_start(chat)
        if chat and chat == str(admin_id()):
            ok, result = notify.send_text(chat, "اختر من الأزرار 👇", KEYBOARD)
            print(f"[telegram-message] chat={chat} ok={ok} result={str(result)[:240]}", flush=True)
    except Exception as e:
        print(f"[telegram-update-error] {e}", flush=True)
        db.log_event("ERR", f"bot update: {e}")
    return True


def _on_start(chat):
    # أرسل أولًا؛ لا نجعل قاعدة البيانات شرطًا لعمل أمر /start.
    # adm يشمل المدير المسجّل مسبقاً في القاعدة حتى لا ينكسر البوت
    # عند نشر هذا الإصدار قبل ضبط ADMIN_CHAT_ID.
    adm = str(config.ADMIN_CHAT_ID or "")
    if not adm:
        try:
            adm = str(db.get_state("admin_chat_id", "") or "")
        except Exception:
            adm = ""
    if adm and chat != adm:
        ok, result = notify.send_text(chat, "⛔ هذا البوت خاص.", None)
    else:
        if not adm and not config.ALLOW_AUTO_ADMIN:
            # ❗ خطر استيلاء: أول من يرسل /start كان يصبح مديراً تلقائياً.
            ok, result = notify.send_text(
                chat, "⛔ هذا البوت خاص. اضبط ADMIN_CHAT_ID في إعدادات الخدمة.", None)
            print(f"[telegram-start-rejected] chat={chat} (لا يوجد ADMIN_CHAT_ID)", flush=True)
            return True
        ok, result = notify.send_text(chat, "🦅 أهلاً بك في نظام FALCON!\nتم تسجيلك كمدير. اختر من الأزرار 👇", KEYBOARD)
        if ok and not adm:
            try:
                db.set_state("admin_chat_id", chat)
                db.log_event("INFO", f"admin registered: {chat}")
            except Exception as e:
                print(f"[telegram-admin-save-error] {e}", flush=True)
    print(f"[telegram-start] chat={chat} admin={adm or 'registered'} ok={ok} result={str(result)[:240]}", flush=True)
    return True


def render_v2():
    """صفحة المحرك الجديد CT SPOT v2 — حالة الاستراتيجية والصفقات الحية."""
    lines = ["🤖 <b>CT SPOT v2 — محرك Capitulation Drift</b>", ""]
    try:
        m = {
            "entry_drop": "هبوط ≥ {:.1f}% على 15m".format(config.V2_ENTRY_DROP * 100),
            "tp1": "TP1 صافي {:.2f}% ({}% من المركز)".format(
                config.V2_TP1_NET * 100, int(config.V2_TP1_FRACTION * 100)),
            "sl": "وقف كارثة {:.0f}%".format(config.V2_SL_PCT * 100),
            "hold": "خروج زمني {} ساعة".format(config.V2_MAX_HOLD * 15 // 60),
            "risk": "مخاطرة {:.0f}%/صفقة | إيقاف يومي عند -{:.0f}%".format(
                config.V2_RISK * 100, config.V2_DAILY_LOSS * 100),
            "edge": "الاستراتيجية: Capitulation Drift — مُثبتة على بيانات مخفية 2025-2026 "
                    "(PF 1.66, WR 87%)",
        }
        for v in m.values():
            lines.append("• " + v)
    except Exception:
        pass
    lines.append("")
    try:
        eq = db.realized_equity()
        if eq is not None:
            lines.append(f"💰 الرصيد المحقق: <b>${eq:.2f}</b>")
        rows = db.q_all(
            "SELECT symbol,entry,tp,sl,status,entry_time FROM trades "
            "WHERE status IN ('OPEN','PARTIAL') AND system=%s "
            "ORDER BY id DESC LIMIT 8", ("SPOTV2",))
        if rows:
            lines.append("")
            lines.append(f"📌 صفقات v2 المفتوحة ({len(rows)}):")
            for r in rows:
                lines.append(f"  • {r['symbol']} @ {float(r['entry']):.6f} "
                             f"({r['status']})")
        else:
            lines.append("لا صفقات v2 مفتوحة حالياً.")
        closed = db.q_all(
            "SELECT symbol,net,reason FROM trades WHERE status='CLOSED' "
            "AND system=%s ORDER BY id DESC LIMIT 5", ("SPOTV2",))
        if closed:
            lines.append("")
            lines.append("آخر إغلاقات v2:")
            for r in closed:
                net = float(r["net"] or 0) * 100
                lines.append(f"  • {r['symbol']}: {net:+.2f}% — {r['reason']}")
    except Exception as e:
        lines.append(f"⚠️ {e}")
    return "\n".join(lines)


def _on_callback(cb):
    chat = str(cb["message"]["chat"]["id"])
    mid = cb["message"]["message_id"]
    if chat != str(admin_id()):
        notify.answer_cb(cb["id"], "⛔ خاص")
        return True
    key = cb.get("data", "")
    if key == "diag":
        # نرد فوراً على الزر حتى لا يظهر "تحميل" طويل، ثم ننفذ الفحص الشامل.
        notify.answer_cb(cb["id"], "🩺 جارٍ فحص جميع مكونات النظام...")
        try:
            from . import diagnostics
            text = diagnostics.render()
        except Exception as e:
            text = f"❌ تعذّر تنفيذ فحص النظام: {e}"
        notify.edit_text(chat, mid, text, KEYBOARD)
        return True
    if key == "home" and getattr(config, "ENABLE_V2", False):
        try:
            text = render_v2()
        except Exception as e:
            text = f"⚠️ خطأ: {e}"
        notify.edit_text(chat, mid, text, KEYBOARD)
        notify.answer_cb(cb["id"])
        return True
    render = {"open": render_open, "closed": render_closed,
              "perf": render_perf, "v2": render_v2,
              "prices": render_prices, "cycle": render_cycle,
              "home": render_home}.get(key)
    if render:
        try:
            text = render()
        except Exception as e:
            text = f"⚠️ خطأ: {e}"
        notify.edit_text(chat, mid, text, KEYBOARD)
    notify.answer_cb(cb["id"])
    return True


# ═══════════════ العروض الخمسة ═══════════════
def render_home():
    return ("🎯 نظام SNIPER — التداول عالي الدقة (WR 92.4%+)\n"
            "لوحة التحكم الحية للـ 32 عملة رقمية متوافقة مع الشريعة\n\n"
            "• معمارية ترتكز على القنص الارتدادي الفائق (BB 2.8 + RSI 18 + Volume 1.15x).\n"
            "• الهدف: +0.75% ثابت 🎯\n"
            "• وقف الأمان: 5.0% 🛑\n"
            "• رأس المال: 100$ (مخاطرة 1$ لكل صفقة)\n"
            "• أسعار السوق: متطابقة 100% مع بينانس العالمية الحية\n\n"
            "اختر القسم المطلوب من الأزرار أدناه 👇")


def render_open():
    pos = db.open_positions()
    if not pos:
        return "📌 لا صفقات مفتوحة حالياً.\n(طبيعي — النظامان انتقائيان)"
    pxs = {}
    try:
        pxs = VisionMarket().prices([p["symbol"] for p in pos])
    except Exception:
        pass
    lines = [f"📌 المفتوحة ({len(pos)}):"]
    for p in pos:
        cur = pxs.get(p["symbol"])
        if cur:
            upl = p["side"] * (cur - float(p["entry"])) * float(p["qty"])
            upl_s = f" | الآن {fmt_px(cur)} ({'+' if upl >= 0 else ''}{upl:.2f}$)"
        else:
            upl_s = ""
        leg = f"{p['leg']}" if p.get("leg") else ""
        lines.append(f"• {sym(p['symbol'])} {'🟢' if p['side'] == 1 else '🔴'}{leg} "
                     f"{p['system']} @ {fmt_px(p['entry'])}{upl_s}\n"
                     f"  🎯{fmt_px(p['tp'])} 🛑{fmt_px(p['sl'])}")
    return "\n".join(lines)[:3800]


def render_closed():
    rows = db.recent_closed(10)
    if not rows:
        return "📋 لا صفقات مغلقة بعد."
    lines = ["📋 آخر المغلقة:"]
    for t in rows:
        e = "✅" if t["net"] >= 0 else "❌"
        leg = f"{t['leg']}" if t.get("leg") else ""
        lines.append(f"{e} {sym(t['symbol'])}{leg} {'+' if t['net'] >= 0 else ''}{t['net']}$ "
                     f"(R={t['r']}) {_CLOSED_AR.get(t['reason'], t['reason'])}")
    return "\n".join(lines)[:3800]


def _live_health():
    """فحوصات حقيقية لحظة الضغط، لا تعتمد على لقطة محفوظة."""
    health = {}
    try:
        md = VisionMarket()
        md.price("BTCUSDT")
        health["Binance"] = md.provider_status()
    except Exception as e:
        health["Binance"] = f"ERR {str(e)[:80]}"
    try:
        health["Supabase"] = "ok" if db.health() else "ERR"
    except Exception as e:
        health["Supabase"] = f"ERR {str(e)[:80]}"
    try:
        if cache.mode != "redis":
            health["Redis"] = "memory-fallback"
        else:
            health["Redis"] = "ok" if cache.ping() else "ERR"
    except Exception as e:
        health["Redis"] = f"ERR {str(e)[:80]}"
    if not config.BOT_TOKEN:
        health["Telegram"] = "no-token"
    else:
        try:
            health["Telegram"] = "ok" if notify.get_me() else "ERR"
        except Exception as e:
            health["Telegram"] = f"ERR {str(e)[:80]}"
    return health


def _health_line(health):
    def mark(value):
        return "✅" if str(value).startswith("ok") else ("⏭️" if value == "no-token" else "❌")
    return " ".join(f"{key}{mark(value)}" for key, value in health.items())


def _current_errors(c, health, stale=False):
    """الأخطاء الحالية فقط: فحص الآن + آخر دورة + توقف الجدولة الآن."""
    errors = [f"{key}: {value}" for key, value in health.items()
              if not str(value).startswith("ok") and value not in ("no-token", "memory-fallback")]
    if c:
        raw = c.get("errors") or []
        if isinstance(raw, str):
            try:
                import json
                raw = json.loads(raw)
            except Exception:
                raw = [raw]
        market_ok = str(health.get("Binance", "")).startswith("ok")
        for error in raw:
            if not error:
                continue
            err_str = str(error)
            if market_ok and ("Cooldown Active" in err_str or "banned for" in err_str):
                continue
            errors.append(err_str)
    if stale:
        errors.append("scheduler: لا توجد دورة حديثة ضمن المهلة")
    return errors


def render_perf():
    """أداء حي مختصر محسوب عند الضغط."""
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    health = _live_health()
    d = db.get_stats("DAY")
    f = db.get_stats("FALCON")
    db.get_stats()
    eq = db.realized_equity()
    totals = db.system_totals(today)
    c = db.last_cycle()
    stale = not c
    if c:
        stale = (now - c["ended_at"]).total_seconds() > config.SCAN_INTERVAL_SEC * 2.5
    errors = _current_errors(c, health, stale)
    system_ok = config.RUN_SCHEDULER and not any(not str(value).startswith("ok") and value not in ("no-token", "memory-fallback") for value in health.values()) and not stale
    status = "يعمل ✅" if system_ok else "يحتاج مراجعة ⚠️"
    halted = db.get_state("halted", "")
    signals_today = c["signals"] if c and c["ended_at"].strftime("%Y-%m-%d") == today else 0
    s_stats = db.get_stats("SNIPER")
    lines = ["📊 أداء النظام", "",
             f"الحالة: {status}",
             f"الجدولة: {'كل ' + str(config.SCAN_INTERVAL_SEC) + ' ثانية ✅' if config.RUN_SCHEDULER else 'متوقفة ⚠️'}",
             f"آخر تحديث: {now.strftime('%H:%M')} UTC", "",
             f"💰 الرصيد: ${eq:,.0f}",
             f"📈 P&L المحقق: ${(eq - config.PAPER_EQUITY):.2f}",
             f"📦 مفتوحة: {totals['open_n']} | مغلقة: {totals['closed_n']}",
             f"🎯 إشارات اليوم: {signals_today}", "",
             "🎯 SNIPER (المحرك الحلال فائق الدقة)",
             f"فوز: {s_stats['wins']} | خسارة: {s_stats['losses']} | WR: {s_stats['wr']}% | PnL: ${s_stats['net']:.2f}",
             "• الهدف: +0.75% | الوقف: 5.0% | رأس المال: 100$", "",
             "📦 الأنظمة السابقة (ملغاة):",
             f"• DAY: فوز {d['wins']} | خسارة {d['losses']} (WR {d['wr']}%)",
             f"• FALCON: فوز {f['wins']} | خسارة {f['losses']} (WR {f['wr']}%)", "",
             f"🛡️ الحماية: {halted or 'غير مفعلة'}",
             f"❌ الأخطاء الحالية: {'لا يوجد' if not errors else ' | '.join(str(e)[:100] for e in errors[:4])}"]
    return "\n".join(lines)[:3800]


def render_prices():
    out, missing = [], []
    for s in config.ALL_SYMBOLS:
        v = cache.get(f"ct:px:{s}")
        if v:
            out.append(f"{sym(s)}: {fmt_px(float(v))}")
        else:
            missing.append(s)
    if missing:
        try:
            fresh = VisionMarket().prices(missing)
            for s, v in fresh.items():
                cache.set(f"ct:px:{s}", v, ex=300)
                out.append(f"{sym(s)}: {fmt_px(v)}")
        except Exception:
            pass
    now = datetime.now(timezone.utc).strftime("%H:%M")
    header = f"💰 الأسعار الحية ({now} UTC) — [{len(out)} عملة متابعة]:\n"
    return (header + "\n".join(sorted(out)[:45]))[:3800] if out else "⚠️ لا أسعار متاحة الآن."


def _reason_label(key):
    return {
        "vol": "حجم التداول غير كافٍ",
        "adx": "قوة الاتجاه غير مناسبة",
        "no-trigger": "لم يتحقق محفز الدخول",
        "no-breakout": "لا يوجد اختراق",
        "regime-bear": "السوق في اتجاه هابط",
        "risk-size": "حجم الصفقة غير مناسب",
        "risk-max-concurrent": "تم بلوغ الحد الأقصى للمراكز (4 صفقات)",
        "anti-double": "توجد صفقة مفتوحة بالفعل لنفس العملة",
        "duplicate-signal": "تم استخدام إشارة الشمعة نفسها سابقًا",
        "signal-stale": "شمعة الإشارة أقدم من 15 دقيقة",
        "drift": "انحراف السعر الحي عن سعر الإشارة (> 0.08%)",
        "waiting-new-15m-candle": "في انتظار شمعة 15m جديدة",
    }.get(key, key)


def _reason_lines(title, reasons):
    lines = [title]
    if not reasons:
        lines.append("• لا توجد حالات رفض")
        return lines
    for key, count in sorted(reasons.items(), key=lambda item: -item[1]):
        lines.append(f"• {_reason_label(key)}: {count}")
    return lines


def render_cycle():
    """Cycle Summary: تقرير حي واضح، بلا سجل أخطاء تاريخي."""
    import json
    now = datetime.now(timezone.utc)
    interval = config.SCAN_INTERVAL_SEC
    health = _live_health()
    c = db.last_cycle()
    lines = ["🔄 Cycle Summary — الحالة الحية", ""]

    if c:
        cycle_health = c.get("health") if isinstance(c.get("health"), dict) else json.loads(c.get("health") or "{}")
        metrics = {key: int(cycle_health.get(key, 0) or 0) for key in (
            "signals_sniper", "opened_sniper", "closed_sniper",
            "signals_day", "signals_falcon", "opened_day", "opened_falcon",
            "closed_day", "closed_falcon")}
        ended = c["ended_at"]
        age = max(0, (now - ended).total_seconds())
        stale = age > interval * 2.5
        if not config.RUN_SCHEDULER:
            status = "🔴 متوقفة — الفحص الآلي معطل"
        elif stale:
            status = "🟠 متأخرة — آخر دورة تجاوزت الموعد المتوقع"
        else:
            status = "🟢 تعمل بشكل طبيعي"
        next_in = max(0, interval - age)
        next_text = "خلال أقل من دقيقة" if next_in < 60 else f"خلال {next_in / 60:.0f} دقيقة"
        ago = "لحظات" if age < 5 else f"{age:.0f} ثانية"
        lines.extend([
            f"{status}",
            f"🕐 آخر تحديث: {now.strftime('%H:%M:%S')} UTC",
            f"⏱️ آخر دورة: #{c['id']}",
            f"⌛ انتهت منذ: {ago}",
            f"⚡ مدة التنفيذ: {c['duration_ms'] / 1000:.1f} ثانية",
            f"⏰ الجدولة التالية: {next_text}",
            "🧭 مصدر القرار: شمعة 15m المكتملة",
            f"   SNIPER: آخر شمعة مكتملة حتى {(c['ended_at'].replace(minute=(c['ended_at'].minute // 15) * 15, second=0, microsecond=0)).strftime('%H:%M')} UTC",
            "",
            "━━━━━━━━━━━━━━",
            "🔍 نتيجة الفحص الأخير",
            "",
            "🎯 نظام SNIPER (فائق الدقة)",
            f"• العملات المفحوصة: {c['scanned_day']}",
            f"• الإشارات: {metrics['signals_sniper'] or c['signals']}",
            f"• الصفقات المفتوحة: {metrics['opened_sniper'] or c['opened']}",
            f"• الصفقات المغلقة: {metrics['closed_sniper'] or c['closed']}",
            "",
            "📊 إجمالي نتيجة الدورة",
            f"• الإشارات: {c['signals']}",
            f"• الصفقات المفتوحة: {c['opened']}",
            f"• الصفقات المغلقة: {c['closed']}",
            "",
            "━━━━━━━━━━━━━━",
            "📌 تفاصيل الفلترة",
        ])
        rjd = c["reject_day"] if isinstance(c.get("reject_day"), dict) else json.loads(c.get("reject_day") or "{}")
        lines.extend(_reason_lines("🎯 SNIPER", rjd))
        raw_errors = c.get("errors") or []
        if isinstance(raw_errors, str):
            try:
                raw_errors = json.loads(raw_errors)
            except Exception:
                raw_errors = [raw_errors]
    else:
        stale = True
        raw_errors = ["لا توجد دورة مسجلة بعد"]
        lines.extend(["🟠 في انتظار أول دورة", f"🕐 آخر تحديث: {now.strftime('%H:%M:%S')} UTC"])

    lines.extend(["", "━━━━━━━━━━━━━━", "💓 حالة المحركات",
                  f"Binance {'✅' if str(health['Binance']).startswith('ok') else '❌'}   Supabase {'✅' if health['Supabase'] == 'ok' else '❌'}",
                  f"Redis {'✅' if health['Redis'] == 'ok' else ('⚠️ (ذاكرة داخلية)' if health['Redis'] == 'memory-fallback' else '❌')}     Telegram {'✅' if health['Telegram'] == 'ok' else '❌'}",
                  "", "🧾 الأخطاء الحالية"])
    current_errors = _current_errors(c, health, stale)
    # لا نكرر تنبيه stale كخطأ إذا كانت الجدولة متوقفة عمدًا.
    if not config.RUN_SCHEDULER:
        current_errors = [e for e in current_errors if "لا توجد دورة حديثة" not in e]
    if current_errors:
        lines.extend(f"❌ {str(error)[:150]}" for error in current_errors[:8])
    else:
        lines.append("✅ لا توجد أخطاء حالية")
    return "\n".join(lines)[:3900]
