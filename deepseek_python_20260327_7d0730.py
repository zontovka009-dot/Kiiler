# Raid Killer Bot - Единый файл

import logging
import asyncio
import re
from datetime import datetime, timedelta
from collections import defaultdict
from telegram import (
    Update, ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ChatMemberHandler,
    CallbackQueryHandler, filters, ContextTypes
)
from telegram.constants import ChatMemberStatus

# ─────────────────────────────────────────────
# КОНФИГУРАЦИЯ
# ─────────────────────────────────────────────

# Токен бота от @BotFather
BOT_TOKEN = "8387931402:AAF6j-tpSMfi5pgE6zXhd7ZXZ5r1t6ANZew"

# Ваш Telegram ID
OWNER_ID = 1554051346

# ─────────────────────────────────────────────
# НАСТРОЙКА ЛОГИРОВАНИЯ
# ─────────────────────────────────────────────

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# ПАТТЕРНЫ ДЛЯ ОБНАРУЖЕНИЯ ССЫЛОК
# ─────────────────────────────────────────────

LINK_PATTERNS = [
    re.compile(r'https?://\S+', re.IGNORECASE),
    re.compile(r't\.me/\S+', re.IGNORECASE),
    re.compile(r'telegram\.me/\S+', re.IGNORECASE),
    re.compile(r'telegram\.dog/\S+', re.IGNORECASE),
    re.compile(r'tg://\S+', re.IGNORECASE),
    re.compile(r'@[\w]{4,}'),  # @username (4+ символа чтобы не ловить обычные упоминания)
]

def contains_link(text: str) -> bool:
    if not text:
        return False
    for pattern in LINK_PATTERNS:
        if pattern.search(text):
            return True
    return False

# ─────────────────────────────────────────────
# STORAGE
# ─────────────────────────────────────────────

# Используем обычный dict чтобы избежать проблем с defaultdict и вложенными объектами
_chat_data = {}

def get_chat(chat_id: int) -> dict:
    if chat_id not in _chat_data:
        _chat_data[chat_id] = {
            "enabled": True,
            "raid_mode": False,
            "raid_threshold": 10,       # вступлений за окно → рейд
            "raid_window": 60,          # секунд окна
            "spam_limit": 5,            # гиф/стикеров за минуту → мут
            "mute_duration": 300,       # секунд мута за спам
            "autokick_raid": True,      # кик вместо мута при рейде
            "antilink": False,          # удалять ссылки от новичков
            "antilink_all": False,      # удалять ссылки от ВСЕХ
            "antilink_kick": False,     # кик за ссылку (иначе удаление + предупреждения)
            "join_log": [],             # [(user_id, timestamp), ...]
            "newcomers": {},            # {user_id: timestamp} — все кто вошёл
            "media_log": {},            # {user_id: [timestamps]} — гиф/стикеры
            "link_warn": {},            # {user_id: count} — предупреждения за ссылки
            "whitelisted": set(),       # user_id кто был до включения бота
        }
    return _chat_data[chat_id]

# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────

async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Проверка: является ли отправитель команды админом группы."""
    user_id = update.effective_user.id
    chat = update.effective_chat

    # В личке команды не работают (кроме /start и /help)
    if chat.type == "private":
        return False

    if user_id == OWNER_ID:
        return True
    try:
        member = await context.bot.get_chat_member(chat.id, user_id)
        return member.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER]
    except Exception:
        return False

async def is_admin_by_id(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    if user_id == OWNER_ID:
        return True
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return member.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER]
    except Exception:
        return False

async def admin_only(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Проверяет что команду пишет админ. Если нет — молча игнорирует."""
    if update.effective_chat.type == "private":
        await update.message.reply_text(
            "⚠️ Эта команда работает только в группе."
        )
        return False
    if not await is_admin(update, context):
        # Молча удаляем команду от не-админа
        try:
            await update.message.delete()
        except Exception:
            pass
        return False
    return True

def fmt_time(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} сек"
    elif seconds < 3600:
        return f"{seconds // 60} мин"
    else:
        return f"{seconds // 3600} ч"

async def mute_user(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user_id: int,
    duration: int,
    reason: str
) -> bool:
    until = datetime.now() + timedelta(seconds=duration)
    try:
        await context.bot.restrict_chat_member(
            chat_id,
            user_id,
            permissions=ChatPermissions(
                can_send_messages=False,
                can_send_media_messages=False,
                can_send_other_messages=False,
                can_add_web_page_previews=False,
            ),
            until_date=until,
        )
        logger.info(f"[MUTE] {user_id} в {chat_id} на {duration}с — {reason}")
        return True
    except Exception as e:
        logger.warning(f"[MUTE FAIL] {user_id}: {e}")
        return False

async def kick_user(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user_id: int
) -> bool:
    try:
        await context.bot.ban_chat_member(chat_id, user_id)
        await asyncio.sleep(0.5)
        await context.bot.unban_chat_member(chat_id, user_id)
        logger.info(f"[KICK] {user_id} из {chat_id}")
        return True
    except Exception as e:
        logger.warning(f"[KICK FAIL] {user_id}: {e}")
        return False

# ─────────────────────────────────────────────
# ТЕКСТЫ
# ─────────────────────────────────────────────

START_TEXT = """
🛡️ <b>RAID KILLER — Защита группы от рейдов</b>

Привет! Я специализированный бот-защитник для Telegram-групп.
Моя единственная задача — уничтожать рейды и спам. Без пощады.

<b>🤖 Автоматическая защита:</b>
• 🚨 Обнаружение рейда → карантин + автокик накрученных
• 🔇 Автомут за спам гифками/стикерами (5+ за минуту)
• 🔗 Удаление ссылок от новичков (настраивается)
• 👢 Автокик накрученных участников во время рейда

<b>🔧 Ручные команды (только для админов группы):</b>
• /raidon — включить режим рейда вручную
• /raidoff — отключить режим рейда
• /clean &lt;минуты&gt; — кикнуть вступивших за N минут (5–60)
• /antilink on/off — включить/выключить антиссылку
• /antilinkall on/off — фильтр ссылок для ВСЕХ
• /antilinkmode kick/delete — кик или удаление за ссылку
• /autokick on/off — кик вместо мута при рейде
• /settings — все настройки
• /status — статус защиты

<b>📋 Добавь меня как администратора</b> с правами:
— Удалять участников
— Ограничивать участников
— Удалять сообщения

/help — полный список команд
"""

HELP_TEXT = """
📋 <b>RAID KILLER — Все команды</b>

━━━━━━━━━━━━━━━━━━━━━━
🛡️ <b>УПРАВЛЕНИЕ РЕЙДОМ</b>
━━━━━━━━━━━━━━━━━━━━━━
/raidon — 🚨 Включить режим рейда вручную
/raidoff — ✅ Выключить режим рейда
/autokick on|off — 👢 Кик вместо мута при рейде
/status — 📊 Текущий статус защиты

━━━━━━━━━━━━━━━━━━━━━━
🧹 <b>ЧИСТКА УЧАСТНИКОВ</b>
━━━━━━━━━━━━━━━━━━━━━━
/clean &lt;минуты&gt; — Кикнуть вступивших за N минут
  Пример: /clean 15
  Диапазон: 5–60 минут
  ⚠️ Не трогает старых участников и админов

━━━━━━━━━━━━━━━━━━━━━━
🔗 <b>АНТИССЫЛКА</b>
━━━━━━━━━━━━━━━━━━━━━━
/antilink on|off — Фильтр ссылок от новичков
/antilinkall on|off — Фильтр ссылок от ВСЕХ
/antilinkmode kick|delete — Реакция: кик или удаление

━━━━━━━━━━━━━━━━━━━━━━
⚙️ <b>НАСТРОЙКИ</b>
━━━━━━━━━━━━━━━━━━━━━━
/settings — Все текущие настройки
/setthreshold &lt;N&gt; — Порог рейда (вступлений за окно)
/setmute &lt;сек&gt; — Мут за спам гиф/стикеров
/setspam &lt;N&gt; — Лимит гиф/стикеров в минуту
/setwindow &lt;сек&gt; — Окно обнаружения рейда

━━━━━━━━━━━━━━━━━━━━━━
📌 <b>РАЗНОЕ</b>
━━━━━━━━━━━━━━━━━━━━━━
/whitelist — Список "старых" участников
/help — Этот список
/start — Главное меню (в личке)

━━━━━━━━━━━━━━━━━━━━━━
🤖 <b>АВТОМАТИКА (без команд)</b>
━━━━━━━━━━━━━━━━━━━━━━
• Рейд → карантин + автокик/мут новичков
• 5+ гиф/стикеров за минуту → автомут
• Ссылки от новичков → удаление/кик (если включено)

⚠️ <b>Все команды работают только для администраторов группы!</b>
"""

# ─────────────────────────────────────────────
# КОМАНДЫ — ТОЛЬКО ДЛЯ АДМИНОВ
# ─────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type == "private":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 Все команды", callback_data="help")],
            [InlineKeyboardButton("ℹ️ О боте", callback_data="about")],
        ])
        await update.message.reply_text(START_TEXT, parse_mode="HTML", reply_markup=kb)
    else:
        if await is_admin(update, context):
            await update.message.reply_text(
                "🛡️ <b>Raid Killer активен!</b>\n"
                "Напиши /help для команд или /status для статуса.",
                parse_mode="HTML"
            )

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # /help работает везде
    await update.message.reply_text(HELP_TEXT, parse_mode="HTML")

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    s = get_chat(chat_id)
    now = datetime.now().timestamp()
    recent_joins = [j for j in s["join_log"] if now - j[1] < 3600]
    raid_emoji = "🚨 АКТИВЕН" if s["raid_mode"] else "✅ Спокойно"
    link_mode = "👢 кик" if s["antilink_kick"] else "🗑️ удаление"
    link_scope = "все" if s["antilink_all"] else "только новички"

    text = (
        f"📊 <b>Статус защиты чата</b>\n\n"
        f"🛡️ Защита: {'включена' if s['enabled'] else 'выключена'}\n"
        f"🚨 Режим рейда: {raid_emoji}\n"
        f"👢 Автокик при рейде: {'✅' if s['autokick_raid'] else '❌ (мут)'}\n\n"
        f"🔗 Антиссылка: {'✅ вкл' if s['antilink'] else '❌ выкл'}\n"
        f"   └ Режим: {link_mode} | Кто: {link_scope}\n\n"
        f"📈 Вступили за час: {len(recent_joins)}\n"
        f"👥 Новичков на контроле: {len(s['newcomers'])}\n\n"
        f"⚙️ <b>Настройки:</b>\n"
        f"  • Порог рейда: {s['raid_threshold']} вступ./{fmt_time(s['raid_window'])}\n"
        f"  • Спам-мут: {s['spam_limit']} гиф/стик → {fmt_time(s['mute_duration'])}\n"
    )
    await update.message.reply_text(text, parse_mode="HTML")

async def cmd_raidon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    get_chat(chat_id)["raid_mode"] = True
    await update.message.reply_text(
        "🚨 <b>РЕЖИМ РЕЙДА АКТИВИРОВАН</b>\n\n"
        "Новые участники будут автоматически кикаться/мутиться.\n"
        "Используй /raidoff чтобы отключить или /clean N для чистки.",
        parse_mode="HTML"
    )

async def cmd_raidoff(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    get_chat(chat_id)["raid_mode"] = False
    await update.message.reply_text(
        "✅ <b>Режим рейда отключён</b>\n\nЧат возвращается в нормальный режим.",
        parse_mode="HTML"
    )

async def cmd_autokick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or args[0].lower() not in ("on", "off"):
        await update.message.reply_text("❌ Пример: /autokick on  или  /autokick off")
        return
    val = args[0].lower() == "on"
    get_chat(chat_id)["autokick_raid"] = val
    action = "Накрученные участники будут кикаться." if val else "Накрученные участники будут получать мут."
    await update.message.reply_text(
        f"{'✅' if val else '❌'} Автокик при рейде: {'включён' if val else 'выключен'}\n{action}"
    )

async def cmd_antilink(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or args[0].lower() not in ("on", "off"):
        await update.message.reply_text("❌ Пример: /antilink on  или  /antilink off")
        return
    val = args[0].lower() == "on"
    get_chat(chat_id)["antilink"] = val
    await update.message.reply_text(
        f"🔗 Антиссылка: {'✅ включена' if val else '❌ выключена'}\n"
        f"{'Ссылки от новых участников будут удаляться.' if val else 'Фильтр ссылок отключён.'}"
    )

async def cmd_antilinkall(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or args[0].lower() not in ("on", "off"):
        await update.message.reply_text("❌ Пример: /antilinkall on  или  /antilinkall off")
        return
    val = args[0].lower() == "on"
    s = get_chat(chat_id)
    s["antilink_all"] = val
    if val:
        s["antilink"] = True
    await update.message.reply_text(
        f"🔗 Фильтр ссылок для всех: {'✅ включён' if val else '❌ выключен'}\n"
        f"{'Ссылки удаляются у ВСЕХ участников.' if val else 'Фильтр только для новичков.'}"
    )

async def cmd_antilinkmode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or args[0].lower() not in ("kick", "delete"):
        await update.message.reply_text("❌ Пример: /antilinkmode kick  или  /antilinkmode delete")
        return
    kick = args[0].lower() == "kick"
    get_chat(chat_id)["antilink_kick"] = kick
    await update.message.reply_text(
        f"🔗 Режим антиссылки: {'👢 КИК за ссылку' if kick else '🗑️ удаление + 3 предупреждения → мут'}"
    )

async def cmd_clean(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    s = get_chat(chat_id)
    args = context.args

    if not args or not args[0].isdigit():
        await update.message.reply_text(
            "❌ Укажи период в минутах.\nПример: /clean 15\nДиапазон: 5–60 минут"
        )
        return
    minutes = int(args[0])
    if not (5 <= minutes <= 60):
        await update.message.reply_text("❌ Диапазон: от 5 до 60 минут.")
        return

    cutoff = datetime.now().timestamp() - (minutes * 60)
    to_kick = [
        uid for uid, ts in list(s["newcomers"].items())
        if ts >= cutoff and uid not in s["whitelisted"]
    ]

    if not to_kick:
        await update.message.reply_text(f"✅ Нет новых участников за последние {minutes} минут.")
        return

    msg = await update.message.reply_text(
        f"🧹 Начинаю чистку... найдено {len(to_kick)} участников за {minutes} мин."
    )

    kicked = 0
    failed = 0
    for uid in to_kick:
        if await is_admin_by_id(context, chat_id, uid):
            failed += 1
            continue
        success = await kick_user(context, chat_id, uid)
        if success:
            kicked += 1
            s["newcomers"].pop(uid, None)
        else:
            failed += 1
        await asyncio.sleep(0.5)

    await msg.edit_text(
        f"🧹 <b>Чистка завершена</b>\n\n"
        f"✅ Кикнуто: {kicked}\n"
        f"❌ Ошибок/пропущено: {failed}\n"
        f"⏱️ Период: последние {minutes} минут",
        parse_mode="HTML"
    )

async def cmd_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    s = get_chat(chat_id)
    link_mode = "👢 кик" if s["antilink_kick"] else "🗑️ удаление"
    link_scope = "все участники" if s["antilink_all"] else "только новички"
    text = (
        f"⚙️ <b>Настройки Raid Killer</b>\n\n"
        f"<b>Рейд-защита:</b>\n"
        f"  Порог: {s['raid_threshold']} вступлений за {fmt_time(s['raid_window'])}\n"
        f"  Автокик при рейде: {'✅' if s['autokick_raid'] else '❌ (мут)'}\n\n"
        f"<b>Спам-фильтр (гиф/стикеры):</b>\n"
        f"  Лимит: {s['spam_limit']} за 60 сек\n"
        f"  Мут: {fmt_time(s['mute_duration'])}\n\n"
        f"<b>Антиссылка:</b>\n"
        f"  Статус: {'✅ вкл' if s['antilink'] else '❌ выкл'}\n"
        f"  Режим: {link_mode}\n"
        f"  Кто: {link_scope}\n\n"
        f"<b>Изменить:</b>\n"
        f"  /setthreshold N  /setmute N\n"
        f"  /setspam N  /setwindow N\n"
        f"  /autokick on|off\n"
        f"  /antilink on|off\n"
        f"  /antilinkall on|off\n"
        f"  /antilinkmode kick|delete"
    )
    await update.message.reply_text(text, parse_mode="HTML")

async def cmd_set_threshold(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or not args[0].isdigit():
        await update.message.reply_text("❌ Пример: /setthreshold 10")
        return
    val = int(args[0])
    get_chat(chat_id)["raid_threshold"] = val
    await update.message.reply_text(f"✅ Порог рейда: {val} вступлений за окно.")

async def cmd_set_mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or not args[0].isdigit():
        await update.message.reply_text("❌ Пример: /setmute 300")
        return
    val = int(args[0])
    get_chat(chat_id)["mute_duration"] = val
    await update.message.reply_text(f"✅ Мут за спам: {fmt_time(val)}")

async def cmd_set_spam(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or not args[0].isdigit():
        await update.message.reply_text("❌ Пример: /setspam 5")
        return
    val = int(args[0])
    get_chat(chat_id)["spam_limit"] = val
    await update.message.reply_text(f"✅ Лимит гиф/стикеров: {val} за минуту.")

async def cmd_set_window(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    args = context.args
    if not args or not args[0].isdigit():
        await update.message.reply_text("❌ Пример: /setwindow 60")
        return
    val = int(args[0])
    get_chat(chat_id)["raid_window"] = val
    await update.message.reply_text(f"✅ Окно обнаружения рейда: {fmt_time(val)}")

async def cmd_whitelist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    wl = get_chat(chat_id)["whitelisted"]
    if not wl:
        await update.message.reply_text(
            "📋 Белый список пуст.\n"
            "Сюда попадают участники, которые были в чате до включения защиты."
        )
    else:
        ids = "\n".join(f"• <code>{uid}</code>" for uid in list(wl)[:50])
        await update.message.reply_text(
            f"📋 <b>Белый список</b> ({len(wl)} уч.):\n{ids}",
            parse_mode="HTML"
        )

# ─────────────────────────────────────────────
# ОБРАБОТЧИК ВСТУПЛЕНИЯ В ЧАТ
# ФИХ: используем оба хендлера — ChatMemberHandler И message handler
# потому что ChatMemberHandler не всегда срабатывает без особых настроек
# ─────────────────────────────────────────────

async def handle_new_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обрабатывает вступление через ChatMemberHandler (работает если включён в BotFather)."""
    chat_id = update.effective_chat.id
    s = get_chat(chat_id)
    if not s["enabled"]:
        return

    member = update.chat_member
    # Только новые члены (вступили, не были раньше)
    old_status = member.old_chat_member.status
    new_status = member.new_chat_member.status

    joined = (
        old_status in [ChatMemberStatus.LEFT, ChatMemberStatus.BANNED, "kicked"]
        and new_status in [ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED]
    )
    if not joined:
        return

    user = member.new_chat_member.user
    if user.is_bot:
        return

    await _process_new_join(context, chat_id, user.id, s)


async def handle_service_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    РЕЗЕРВНЫЙ обработчик: ловит системные сообщения о вступлении
    (new_chat_members). Работает даже без ChatMemberHandler.
    """
    msg = update.message
    if not msg or not msg.new_chat_members:
        return

    chat_id = update.effective_chat.id
    s = get_chat(chat_id)
    if not s["enabled"]:
        return

    for user in msg.new_chat_members:
        if user.is_bot:
            continue
        await _process_new_join(context, chat_id, user.id, s)


async def _process_new_join(context, chat_id: int, user_id: int, s: dict):
    """Общая логика для любого нового участника."""
    now = datetime.now().timestamp()

    # Пропускаем если уже в белом списке
    if user_id in s["whitelisted"]:
        return

    # Логируем
    s["join_log"].append((user_id, now))
    s["newcomers"][user_id] = now

    # Чистим записи старше 24ч
    s["join_log"] = [(u, t) for u, t in s["join_log"] if now - t < 86400]

    # Уже активен режим рейда → сразу кик/мут
    if s["raid_mode"]:
        if s["autokick_raid"]:
            success = await kick_user(context, chat_id, user_id)
            if success:
                s["newcomers"].pop(user_id, None)
        else:
            await mute_user(context, chat_id, user_id, s["mute_duration"], "raid mode active")
        return

    # Проверяем не началcя ли рейд
    window_start = now - s["raid_window"]
    recent = [t for _, t in s["join_log"] if t >= window_start]

    if len(recent) >= s["raid_threshold"]:
        s["raid_mode"] = True
        raid_users = [
            uid for uid, ts in list(s["newcomers"].items())
            if ts >= window_start and uid not in s["whitelisted"]
        ]

        await context.bot.send_message(
            chat_id,
            f"🚨 <b>РЕЙД ОБНАРУЖЕН!</b>\n\n"
            f"За последние {fmt_time(s['raid_window'])} вступило <b>{len(recent)}</b> участников.\n"
            f"Режим защиты: {'👢 автокик' if s['autokick_raid'] else '🔇 автомут'}\n\n"
            f"Используй /raidoff для отключения или /clean N для чистки.",
            parse_mode="HTML"
        )

        # Применяем меры ко всем кто вошёл за окно рейда
        for uid in raid_users:
            if await is_admin_by_id(context, chat_id, uid):
                continue
            if s["autokick_raid"]:
                success = await kick_user(context, chat_id, uid)
                if success:
                    s["newcomers"].pop(uid, None)
            else:
                await mute_user(context, chat_id, uid, s["mute_duration"], "raid auto")
            await asyncio.sleep(0.4)

# ─────────────────────────────────────────────
# ОБРАБОТЧИК СООБЩЕНИЙ (гифки, стикеры, ссылки)
# ─────────────────────────────────────────────

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg:
        return

    # Пропускаем системные сообщения о вступлении (они идут в handle_service_message)
    if msg.new_chat_members:
        return

    chat_id = update.effective_chat.id
    s = get_chat(chat_id)
    if not s["enabled"]:
        return

    user = msg.from_user
    if not user or user.is_bot:
        return
    user_id = user.id

    # Админов не трогаем
    if await is_admin_by_id(context, chat_id, user_id):
        return

    # Участник является "новичком" если его нет в белом списке
    is_newcomer = user_id not in s["whitelisted"]
    now = datetime.now().timestamp()

    # ── АНТИССЫЛКА ──────────────────────────────
    if s["antilink"]:
        text = msg.text or msg.caption or ""
        should_check = s["antilink_all"] or is_newcomer

        if should_check and contains_link(text):
            try:
                await msg.delete()
            except Exception:
                pass

            if s["antilink_kick"]:
                await kick_user(context, chat_id, user_id)
                s["newcomers"].pop(user_id, None)
                await context.bot.send_message(
                    chat_id,
                    f"👢 <b>{user.full_name}</b> кикнут за отправку ссылки.",
                    parse_mode="HTML"
                )
            else:
                s["link_warn"][user_id] = s["link_warn"].get(user_id, 0) + 1
                warns = s["link_warn"][user_id]
                if warns >= 3:
                    s["link_warn"][user_id] = 0
                    await mute_user(context, chat_id, user_id, s["mute_duration"], "link spam x3")
                    await context.bot.send_message(
                        chat_id,
                        f"🔇 <b>{user.full_name}</b> получил мут за повторные ссылки.",
                        parse_mode="HTML"
                    )
                else:
                    await context.bot.send_message(
                        chat_id,
                        f"🔗 <b>{user.full_name}</b>, ссылки запрещены! "
                        f"Предупреждение {warns}/3",
                        parse_mode="HTML"
                    )
            return

    # ── АНТИСПАМ ГИФ/СТИКЕРЫ ────────────────────
    is_media = msg.sticker is not None or msg.animation is not None
    if not is_media:
        return

    # Спам-фильтр работает для всех (не только новичков)
    if user_id not in s["media_log"]:
        s["media_log"][user_id] = []

    s["media_log"][user_id].append(now)
    # Оставляем только за последние 60 секунд
    s["media_log"][user_id] = [t for t in s["media_log"][user_id] if now - t <= 60]

    count = len(s["media_log"][user_id])
    logger.debug(f"[SPAM CHECK] user={user_id} count={count} limit={s['spam_limit']}")

    if count >= s["spam_limit"]:
        s["media_log"][user_id] = []  # сбрасываем счётчик
        muted = await mute_user(
            context, chat_id, user_id,
            s["mute_duration"],
            f"gif/sticker spam {count} in 60s"
        )
        if muted:
            try:
                await msg.delete()
            except Exception:
                pass
            await context.bot.send_message(
                chat_id,
                f"🔇 <b>{user.full_name}</b> получил мут на {fmt_time(s['mute_duration'])}\n"
                f"Причина: спам гифками/стикерами ({count} за минуту)",
                parse_mode="HTML"
            )

# ─────────────────────────────────────────────
# CALLBACK КНОПКИ (личные сообщения)
# ─────────────────────────────────────────────

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "help":
        await query.message.reply_text(HELP_TEXT, parse_mode="HTML")
    elif query.data == "about":
        about = (
            "🛡️ <b>Raid Killer</b>\n\n"
            "Специализированный бот защиты Telegram-групп от рейдов.\n\n"
            "<b>Возможности:</b>\n"
            "• Автодетект рейда по частоте вступлений\n"
            "• Автокик накрученных участников\n"
            "• Мут/карантин для новичков при рейде\n"
            "• Удаление ссылок от новичков или всех\n"
            "• Автомут за спам гифками и стикерами\n"
            "• Ручная чистка новых участников (/clean)\n"
            "• Все команды только для администраторов\n\n"
            "Добавь меня как <b>администратора</b> и я защищу чат."
        )
        await query.message.reply_text(about, parse_mode="HTML")

# ─────────────────────────────────────────────
# ЗАПУСК
# ─────────────────────────────────────────────

async def post_init(application: Application):
    await application.bot.set_my_commands([
        BotCommand("start", "Главное меню"),
        BotCommand("help", "Все команды"),
        BotCommand("status", "Статус защиты"),
        BotCommand("raidon", "Включить режим рейда"),
        BotCommand("raidoff", "Выключить режим рейда"),
        BotCommand("autokick", "Автокик при рейде on/off"),
        BotCommand("clean", "Кикнуть новичков /clean <мин>"),
        BotCommand("antilink", "Фильтр ссылок on/off"),
        BotCommand("antilinkall", "Фильтр ссылок для всех on/off"),
        BotCommand("antilinkmode", "Режим антиссылки: kick или delete"),
        BotCommand("settings", "Все настройки"),
        BotCommand("setthreshold", "Порог рейда"),
        BotCommand("setmute", "Длительность мута"),
        BotCommand("setspam", "Лимит гиф/стикеров"),
        BotCommand("setwindow", "Окно обнаружения рейда"),
        BotCommand("whitelist", "Белый список"),
    ])

def main():
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    # ── Команды ──
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("raidon", cmd_raidon))
    app.add_handler(CommandHandler("raidoff", cmd_raidoff))
    app.add_handler(CommandHandler("autokick", cmd_autokick))
    app.add_handler(CommandHandler("antilink", cmd_antilink))
    app.add_handler(CommandHandler("antilinkall", cmd_antilinkall))
    app.add_handler(CommandHandler("antilinkmode", cmd_antilinkmode))
    app.add_handler(CommandHandler("clean", cmd_clean))
    app.add_handler(CommandHandler("settings", cmd_settings))
    app.add_handler(CommandHandler("setthreshold", cmd_set_threshold))
    app.add_handler(CommandHandler("setmute", cmd_set_mute))
    app.add_handler(CommandHandler("setspam", cmd_set_spam))
    app.add_handler(CommandHandler("setwindow", cmd_set_window))
    app.add_handler(CommandHandler("whitelist", cmd_whitelist))

    # ── Вступление: основной обработчик ──
    app.add_handler(ChatMemberHandler(handle_new_member, ChatMemberHandler.CHAT_MEMBER))

    # ── Вступление: резервный через системные сообщения ──
    # Ловит new_chat_members даже если ChatMemberHandler не срабатывает
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, handle_service_message))

    # ── Сообщения: текст + стикеры + гифки ──
    app.add_handler(MessageHandler(
        (filters.TEXT | filters.CAPTION | filters.Sticker.ALL | filters.ANIMATION)
        & ~filters.COMMAND,
        handle_message
    ))

    # ── Callback кнопки ──
    app.add_handler(CallbackQueryHandler(callback_handler))

    logger.info("🛡️ Raid Killer v3 запущен!")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()