#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════╗
║  LOGIST AI BOT — Telegram MVP v1.0           ║
║  CRM + автоответы + перевод + задачи         ║
╚══════════════════════════════════════════════╝

Запуск:
  python3 bot.py

Команды:
  /start    — регистрация / главное меню
  /help     — справка по командам
  /crm      — база клиентов (только для admin)
  /tasks    — открытые задачи
  /stats    — статистика
  /note     — добавить заметку к клиенту
  /find     — найти клиента
  /newclient — добавить клиента вручную
  /admin    — панель администратора
"""

import sys, os, time, json, re, threading
import requests
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
import db
import llm as LLM
from config import TELEGRAM_BOT_TOKEN, ADMIN_CHAT_ID, MAX_HISTORY, DEBUG

# ── TELEGRAM API WRAPPER ──────────────────────

BASE = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"

def tg(method: str, **kwargs) -> dict:
    try:
        r = requests.post(f"{BASE}/{method}", json=kwargs, timeout=15)
        return r.json()
    except Exception as e:
        print(f"[TG ERROR] {method}: {e}")
        return {}

def send(chat_id: int, text: str, parse_mode: str = 'Markdown',
         reply_markup: dict = None, reply_to: int = None) -> dict:
    kwargs = dict(chat_id=chat_id, text=text, parse_mode=parse_mode)
    if reply_markup:
        kwargs['reply_markup'] = reply_markup
    if reply_to:
        kwargs['reply_to_message_id'] = reply_to
    return tg('sendMessage', **kwargs)

def edit(chat_id: int, msg_id: int, text: str, reply_markup: dict = None):
    kwargs = dict(chat_id=chat_id, message_id=msg_id, text=text, parse_mode='Markdown')
    if reply_markup:
        kwargs['reply_markup'] = reply_markup
    tg('editMessageText', **kwargs)

def answer_cb(cb_id: str, text: str = ''):
    tg('answerCallbackQuery', callback_query_id=cb_id, text=text, show_alert=False)

def inline_kb(*rows) -> dict:
    """rows = [[(text, callback_data), ...], ...]"""
    return {'inline_keyboard': [
        [{'text': t, 'callback_data': d} for t, d in row]
        for row in rows
    ]}

def reply_kb(*rows, resize: bool = True) -> dict:
    return {
        'keyboard': [[{'text': t} for t in row] for row in rows],
        'resize_keyboard': resize,
        'one_time_keyboard': False,
    }

MAIN_KB = reply_kb(
    ['📥 Входящие', '👥 Клиенты'],
    ['✅ Задачи',   '📊 Статистика'],
    ['🔍 Найти',   '➕ Новый клиент'],
)

# ── USER STATE MACHINE ────────────────────────

_state: dict[int, dict] = {}

def get_state(uid: int) -> dict:
    return _state.get(uid, {})

def set_state(uid: int, **kwargs):
    _state[uid] = {**_state.get(uid, {}), **kwargs}

def clear_state(uid: int):
    _state.pop(uid, None)

# ── FORMAT HELPERS ────────────────────────────

STARS = {0: '☆☆☆☆☆', 1: '★☆☆☆☆', 2: '★★☆☆☆', 3: '★★★☆☆', 4: '★★★★☆', 5: '★★★★★'}
STATUS_EMOJI = {'active': '🟢', 'lead': '🟡', 'inactive': '⚫', 'vip': '🌟'}
FLAG = {'ru': '🇷🇺', 'en': '🇬🇧', 'pl': '🇵🇱', 'es': '🇪🇸'}
DIRECTION = {'in': '⬇️', 'out': '⬆️'}

def fmt_client(c: dict, short: bool = False) -> str:
    status = STATUS_EMOJI.get(c.get('status',''), '❓')
    stars  = STARS.get(c.get('rating', 0), '☆☆☆☆☆')
    flag   = FLAG.get(c.get('language',''), '🌐')
    if short:
        return f"{status} *{c['name']}* {flag}\n   _{c.get('company','')}_"
    lines = [
        f"{status} *{c['name']}* {flag} {stars}",
        f"🏢 {c.get('company','—')}  |  💼 {c.get('role','—')}",
    ]
    if c.get('phone'): lines.append(f"📞 `{c['phone']}`")
    if c.get('email'): lines.append(f"📧 `{c['email']}`")
    if c.get('country'): lines.append(f"🌍 {c['country']}")
    try:
        routes = json.loads(c.get('routes','[]'))
        if routes: lines.append(f"🗺 {' | '.join(routes[:3])}")
    except: pass
    try:
        cargo = json.loads(c.get('cargo_types','[]'))
        if cargo: lines.append(f"📦 {', '.join(cargo[:3])}")
    except: pass
    if c.get('notes'): lines.append(f"📝 _{c['notes'][:80]}_")
    lines.append(f"\n🕒 _{c.get('updated_at','')[:16]}_")
    return '\n'.join(lines)

def fmt_task(t: dict) -> str:
    due = t.get('due_date','')
    due_str = f"  📅 {due}" if due else ''
    client = t.get('client_name','?')
    company = t.get('client_company','')
    return f"• *{t['title']}*{due_str}\n  👤 {client} {('· ' + company) if company else ''}"

def fmt_msg(m: dict) -> str:
    d = DIRECTION.get(m.get('direction','in'), '↕️')
    ts = m.get('created_at','')[:16]
    urgent = '🚨 ' if m.get('is_urgent') else ''
    lang = FLAG.get(m.get('language',''), '')
    text = m['text'][:200] + ('…' if len(m['text']) > 200 else '')
    lines = [f"{d} {urgent}{lang} `{ts}`\n{text}"]
    if m.get('translation'):
        lines.append(f"🔁 _{m['translation'][:150]}_")
    return '\n'.join(lines)

# ── COMMAND HANDLERS ─────────────────────────

def cmd_start(msg: dict):
    uid  = msg['from']['id']
    name = msg['from'].get('first_name','') + ' ' + msg['from'].get('last_name','')
    name = name.strip() or msg['from'].get('username', str(uid))
    lang = msg['from'].get('language_code', 'ru')[:2]

    client = db.get_or_create_client(uid, name, lang)
    is_new = client.get('status') == 'lead' and not client.get('company')
    is_admin_user = (uid == ADMIN_CHAT_ID)

    hello = (
        f"👋 Добро пожаловать, *{name}*!\n\n"
        f"Я — AI-ассистент логиста. Помогаю с:\n"
        f"• Управлением клиентами и перепиской\n"
        f"• Переводом сообщений (RU/EN/PL/ES)\n"
        f"• Автоматическим ответом на запросы\n"
        f"• Задачами и напоминаниями\n\n"
        f"{'🔑 _Режим администратора_\n' if is_admin_user else ''}"
        f"{'🟡 _Режим: regex (без LLM)_\n' if not LLM.is_live() else '🟢 _OpenRouter подключён_\n'}"
        f"\nВыберите действие:"
    )
    send(uid, hello, reply_markup=MAIN_KB)

def cmd_help(msg: dict):
    uid = msg['from']['id']
    text = (
        "*Команды AI-ассистента логиста:*\n\n"
        "📥 *Входящие* — непрочитанные сообщения\n"
        "👥 *Клиенты* — база клиентов и CRM\n"
        "✅ *Задачи* — открытые задачи\n"
        "📊 *Статистика* — сводка по системе\n"
        "🔍 *Найти* — поиск клиента\n"
        "➕ *Новый клиент* — добавить вручную\n\n"
        "*/translate* `текст` — перевести на русский\n"
        "*/reply* — предложить ответ на сообщение\n"
        "*/note* `id текст` — добавить заметку к клиенту\n"
        "*/task* `id задача` — добавить задачу\n"
        "*/done* `id` — закрыть задачу\n"
        "*/stats* — краткая статистика\n"
        "*/admin* — панель администратора\n\n"
        "_Просто напишите любое сообщение — бот проанализирует его, определит язык и срочность._"
    )
    send(uid, text)

def cmd_stats(msg: dict):
    uid = msg['from']['id']
    s = db.stats()
    mode = '🟢 OpenRouter (LLM)' if LLM.is_live() else '🟡 Regex (mock)'
    text = (
        f"📊 *Статистика системы*\n\n"
        f"👥 Клиентов: *{s['clients']}*  "
        f"(активных: {s['active']}, лидов: {s['leads']})\n"
        f"📨 Сообщений: *{s['messages']}*  "
        f"(непрочитанных: {s['unread']})\n"
        f"🚨 Срочных: *{s['urgent']}*\n"
        f"✅ Задач открыто: *{s['tasks_open']}*  "
        f"(закрыто: {s['tasks_done']})\n\n"
        f"🤖 LLM: {mode}\n"
        f"🕒 _{datetime.now().strftime('%d.%m.%Y %H:%M')}_"
    )
    send(uid, text)

def cmd_clients(msg: dict):
    uid = msg['from']['id']
    clients = db.all_clients(limit=8)
    if not clients:
        send(uid, "👥 База клиентов пуста. Добавьте первого клиента: */newclient*")
        return
    text = f"👥 *База клиентов* ({len(clients)} последних)\n\n"
    rows = []
    for c in clients:
        status = STATUS_EMOJI.get(c.get('status',''), '❓')
        rows.append([(
            f"{status} {c['name']} · {c.get('company','—')[:20]}",
            f"client_{c['id']}"
        )])
    rows.append([("➕ Добавить клиента", "new_client"), ("🔍 Поиск", "search_client")])
    send(uid, text, reply_markup=inline_kb(*rows))

def cmd_tasks(msg: dict):
    uid = msg['from']['id']
    tasks = db.open_tasks(limit=10)
    if not tasks:
        send(uid, "✅ Открытых задач нет. Отлично!")
        return
    text = f"✅ *Открытые задачи* ({len(tasks)})\n\n"
    text += '\n\n'.join(fmt_task(t) for t in tasks[:8])
    rows = [[("✓ Закрыть задачу", f"done_task_select")] ]
    send(uid, text, reply_markup=inline_kb(*rows))

def cmd_inbox(msg: dict):
    uid = msg['from']['id']
    msgs = db.get_messages(limit=8)
    if not msgs:
        send(uid, "📥 Новых сообщений нет.")
        return

    unread = [m for m in msgs if not m.get('is_read') and m.get('direction') == 'in']
    text = f"📥 *Входящие сообщения*\n_Непрочитанных: {len(unread)}_\n\n"

    for m in msgs[:6]:
        client_name = m.get('client_name', '?')
        company = m.get('client_company', '')
        header = f"👤 *{client_name}*" + (f" · _{company}_" if company else '')
        text += header + "\n" + fmt_msg(m) + "\n\n"

    send(uid, text[:4000])

def cmd_find(msg: dict, query: str = ''):
    uid = msg['from']['id']
    if not query:
        set_state(uid, action='search')
        send(uid, "🔍 Введите имя, компанию или телефон для поиска:")
        return
    _do_search(uid, query)

def _do_search(uid: int, query: str):
    results = db.all_clients(search=query, limit=8)
    if not results:
        send(uid, f"🔍 По запросу «{query}» ничего не найдено.\n\nПопробуйте другой запрос или добавьте клиента: */newclient*")
        return
    text = f"🔍 *Результаты поиска:* «{query}»\n\n"
    rows = []
    for c in results:
        status = STATUS_EMOJI.get(c.get('status',''), '❓')
        flag = FLAG.get(c.get('language',''), '🌐')
        rows.append([(f"{status} {flag} {c['name']} · {c.get('company','—')[:20]}", f"client_{c['id']}")])
    send(uid, text + f"Найдено: {len(results)}", reply_markup=inline_kb(*rows))

def cmd_new_client(msg: dict):
    uid = msg['from']['id']
    set_state(uid, action='new_client', step='name')
    send(uid, "➕ *Новый клиент*\n\nШаг 1/4 — Введите имя и фамилию:")

def cmd_translate(msg: dict, text_to_translate: str = ''):
    uid = msg['from']['id']
    if not text_to_translate:
        send(uid, "Используйте: */translate* `текст для перевода`\n\nНапример:\n`/translate Buenos días, necesito cotización`")
        return
    result = LLM.translate(text_to_translate, 'ru')
    analysis = LLM.analyze(text_to_translate)
    lang = analysis.get('language', '?')
    flag = FLAG.get(lang, '🌐')
    mode = '' if LLM.is_live() else '\n_🟡 regex-перевод, для точного перевода добавьте OpenRouter API_'
    send(uid, f"🔁 *Перевод* {flag} → 🇷🇺\n\n*Оригинал:* _{text_to_translate[:300]}_\n\n*Перевод:* {result}{mode}")

def cmd_note(msg: dict, args: str = ''):
    uid = msg['from']['id']
    parts = args.strip().split(None, 1)
    if len(parts) < 2 or not parts[0].isdigit():
        send(uid, "📝 Использование: */note* `[id клиента] [текст заметки]`\n\nНапример:\n`/note 3 Скидка 5% на апрель, перезвонить в понедельник`")
        return
    cid, note = int(parts[0]), parts[1]
    client = db.get_client(cid)
    if not client:
        send(uid, f"❌ Клиент с ID {cid} не найден.")
        return
    existing = client.get('notes', '')
    new_notes = (existing + '\n' if existing else '') + f"[{datetime.now().strftime('%d.%m %H:%M')}] {note}"
    db.update_client_field(cid, notes=new_notes)
    send(uid, f"📝 Заметка добавлена к клиенту *{client['name']}*:\n\n_{note}_")

def cmd_task(msg: dict, args: str = ''):
    uid = msg['from']['id']
    parts = args.strip().split(None, 1)
    if len(parts) < 2 or not parts[0].isdigit():
        send(uid, "✅ Использование: */task* `[id клиента] [описание задачи]`\n\nНапример:\n`/task 1 Отправить КП до пятницы`")
        return
    cid, title = int(parts[0]), parts[1]
    client = db.get_client(cid)
    if not client:
        send(uid, f"❌ Клиент с ID {cid} не найден.")
        return
    tid = db.add_task(cid, title)
    send(uid, f"✅ Задача создана (#{tid}):\n\n*{title}*\n👤 {client['name']} · {client.get('company','')}")

def cmd_done(msg: dict, args: str = ''):
    uid = msg['from']['id']
    if not args.strip().isdigit():
        send(uid, "Использование: */done* `[id задачи]`")
        return
    tid = int(args.strip())
    db.done_task(tid)
    send(uid, f"✅ Задача #{tid} закрыта!")

def cmd_admin(msg: dict):
    uid = msg['from']['id']
    if uid != ADMIN_CHAT_ID and ADMIN_CHAT_ID != 0:
        send(uid, "⛔️ Раздел только для администратора.")
        return
    s = db.stats()
    text = (
        f"🔑 *Панель администратора*\n\n"
        f"📊 *БД:*\n"
        f"  Клиентов: {s['clients']} (активных: {s['active']}, лидов: {s['leads']})\n"
        f"  Сообщений: {s['messages']} (непрочит: {s['unread']})\n"
        f"  Срочных: {s['urgent']}\n"
        f"  Задач открыто: {s['tasks_open']}\n\n"
        f"🤖 *LLM:* {'🟢 OpenRouter активен' if LLM.is_live() else '🟡 Regex/mock — добавьте OPENROUTER_API_KEY'}\n"
        f"🗄 *DB:* `{db.DB_PATH}`\n"
        f"🕒 _{datetime.now().strftime('%d.%m.%Y %H:%M:%S')}_"
    )
    rows = [
        [("📋 Все клиенты", "admin_clients"), ("📨 Все сообщения", "admin_messages")],
        [("✅ Все задачи",  "admin_tasks"),   ("⚙️ Системные логи", "admin_logs")],
    ]
    send(uid, text, reply_markup=inline_kb(*rows))

# ── INLINE MESSAGE HANDLER ────────────────────

def handle_text(msg: dict):
    uid   = msg['from']['id']
    text  = msg.get('text', '')
    mid   = msg.get('message_id')
    state = get_state(uid)

    # State machine: multi-step flows
    if state.get('action') == 'search':
        clear_state(uid)
        _do_search(uid, text)
        return

    if state.get('action') == 'new_client':
        _handle_new_client_flow(uid, text, state)
        return

    if state.get('action') == 'send_reply':
        cid = state.get('reply_to_client')
        if cid:
            client = db.get_client(cid)
            db.save_message(cid, text, direction='out', language='ru')
            clear_state(uid)
            send(uid, f"✅ Ответ отправлен клиенту *{client.get('name','?')}*:\n\n_{text[:300]}_")
        return

    # Normal incoming message — analyze and store
    client = db.get_client_by_tg(uid)
    if not client:
        client = db.get_or_create_client(uid, msg['from'].get('first_name', str(uid)), 'ru')

    cid    = client['id']
    analysis = LLM.analyze(text)
    lang   = analysis.get('language', 'ru')
    urgent = analysis.get('is_urgent', False)
    intent = analysis.get('intent', 'other')

    # Translate if not Russian
    translation = None
    if lang != 'ru':
        translation = LLM.translate(text, 'ru')

    db.save_message(cid, text, direction='in', language=lang,
                    is_urgent=urgent, translation=translation, tg_msg_id=mid)

    # Update client info from extracted data
    extracted = analysis.get('extracted', {})
    updates = {}
    if extracted.get('phone') and not client.get('phone'):
        updates['phone'] = extracted['phone']
    if extracted.get('email') and not client.get('email'):
        updates['email'] = extracted['email']
    if extracted.get('company') and not client.get('company'):
        updates['company'] = extracted['company']
    if extracted.get('routes'):
        try:
            existing = json.loads(client.get('routes','[]'))
            new_routes = list(set(existing + extracted['routes']))[:5]
            updates['routes'] = json.dumps(new_routes, ensure_ascii=False)
        except: pass
    if updates:
        db.update_client_field(cid, **updates)

    # Build response
    reply_parts = []

    if urgent:
        reply_parts.append("🚨 *Срочное сообщение!*")

    if translation:
        flag = FLAG.get(lang, '🌐')
        reply_parts.append(f"🔁 *Перевод* {flag}→🇷🇺:\n_{translation[:300]}_")

    if analysis.get('_mock'):
        pass  # silent in mock mode

    summary = analysis.get('summary_ru', '')
    if summary and not analysis.get('_mock'):
        reply_parts.append(f"🔍 _{summary[:200]}_")

    # Suggest reply
    suggested = LLM.suggest_reply(client, text, lang)

    # Action keyboard
    kb_rows = [
        [("💬 Ответить этим", f"use_reply_{cid}"), ("✏️ Написать своё", f"custom_reply_{cid}")],
        [("👤 Карточка клиента", f"client_{cid}"),   ("➕ Добавить задачу", f"task_from_msg_{cid}")],
    ]

    full = '\n\n'.join(reply_parts) if reply_parts else ''
    if full:
        send(uid, full, reply_markup=None)

    send(uid,
         f"💬 *Предложенный ответ:*\n_{suggested[:400]}_",
         reply_markup=inline_kb(*kb_rows))

def _handle_new_client_flow(uid: int, text: str, state: dict):
    step = state.get('step', 'name')
    data = state.get('data', {})

    if step == 'name':
        data['name'] = text.strip()
        set_state(uid, action='new_client', step='company', data=data)
        send(uid, f"✅ Имя: *{data['name']}*\n\nШаг 2/4 — Компания (или /skip):")
        return
    if step == 'company':
        if text != '/skip':
            data['company'] = text.strip()
        set_state(uid, action='new_client', step='phone', data=data)
        send(uid, f"{'✅ Компания: *' + data.get('company','') + '*' + chr(10) + chr(10) if 'company' in data else ''}Шаг 3/4 — Телефон (или /skip):")
        return
    if step == 'phone':
        if text != '/skip':
            data['phone'] = text.strip()
        set_state(uid, action='new_client', step='routes', data=data)
        send(uid, "Шаг 4/4 — Основные маршруты через запятую\n_(например: Варшава→Минск, Берлин→Москва)_\nИли /skip:")
        return
    if step == 'routes':
        if text != '/skip':
            routes = [r.strip() for r in text.split(',') if r.strip()]
            data['routes'] = routes
        clear_state(uid)
        cid = db.create_client_raw(data) if hasattr(db, 'create_client_raw') else _create_client_simple(data)
        send(uid,
             f"✅ *Клиент создан (ID: {cid})*\n\n"
             f"👤 {data.get('name','')}\n"
             f"🏢 {data.get('company','—')}\n"
             f"📞 {data.get('phone','—')}\n"
             f"🗺 {', '.join(data.get('routes', [])) or '—'}",
             reply_markup=inline_kb([("👤 Открыть карточку", f"client_{cid}")]))

def _create_client_simple(data: dict) -> int:
    c = db.conn()
    cur = c.execute(
        "INSERT INTO clients(name,company,phone,routes,status) VALUES(?,?,?,?,?)",
        (
            data.get('name',''),
            data.get('company',''),
            data.get('phone',''),
            json.dumps(data.get('routes',[]), ensure_ascii=False),
            'lead',
        )
    )
    cid = cur.lastrowid
    c.commit()
    c.close()
    return cid

# ── CALLBACK QUERY HANDLER ────────────────────

def handle_callback(cb: dict):
    uid  = cb['from']['id']
    data = cb.get('data', '')
    msg  = cb.get('message', {})
    mid  = msg.get('message_id')
    answer_cb(cb['id'])

    # Show client card
    if data.startswith('client_'):
        cid = int(data.split('_')[1])
        client = db.get_client(cid)
        if not client:
            send(uid, "❌ Клиент не найден.")
            return
        text  = fmt_client(client)
        hist  = db.get_history(cid, limit=3)
        if hist:
            text += "\n\n📨 *Последние сообщения:*\n"
            for m in hist[-3:]:
                d = DIRECTION.get(m.get('direction','in'), '↕')
                text += f"{d} _{m['text'][:80]}…_\n"
        kb = inline_kb(
            [("✉️ Написать", f"custom_reply_{cid}"), ("➕ Задача", f"task_for_{cid}")],
            [("📝 Заметка",  f"note_for_{cid}"),     ("⭐ Рейтинг", f"rate_{cid}")],
            [("📜 История",  f"history_{cid}"),       ("🗑 Удалить", f"del_confirm_{cid}")],
        )
        try:
            edit(uid, mid, text, kb)
        except:
            send(uid, text, reply_markup=kb)
        return

    # Use suggested reply
    if data.startswith('use_reply_'):
        cid = int(data.split('_')[2])
        client = db.get_client(cid)
        hist = db.get_history(cid, limit=1)
        last_msg = hist[-1]['text'] if hist else ''
        lang = hist[-1].get('language','ru') if hist else 'ru'
        suggested = LLM.suggest_reply(client or {}, last_msg, lang)
        db.save_message(cid, suggested, direction='out', language='ru')
        send(uid, f"✅ *Ответ отправлен:*\n_{suggested[:400]}_")
        return

    # Start custom reply
    if data.startswith('custom_reply_'):
        cid = int(data.split('_')[2])
        client = db.get_client(cid)
        set_state(uid, action='send_reply', reply_to_client=cid)
        send(uid, f"✉️ Напишите ответ клиенту *{client.get('name','?')}*:")
        return

    # Add task from message
    if data.startswith('task_from_msg_') or data.startswith('task_for_'):
        cid = int(data.split('_')[-1])
        client = db.get_client(cid)
        set_state(uid, action='new_task', task_client=cid)
        send(uid, f"✅ Новая задача для *{client.get('name','?')}*\n\nВведите описание задачи:")
        return

    # Note for client
    if data.startswith('note_for_'):
        cid = int(data.split('_')[2])
        client = db.get_client(cid)
        set_state(uid, action='new_note', note_client=cid)
        send(uid, f"📝 Заметка для *{client.get('name','?')}*\n\nВведите текст заметки:")
        return

    # Rating
    if data.startswith('rate_'):
        cid = int(data.split('_')[1])
        send(uid, f"⭐ Выберите рейтинг:", reply_markup=inline_kb(
            [("☆☆☆☆☆ 0", f"setrate_{cid}_0"), ("★☆☆☆☆ 1", f"setrate_{cid}_1"), ("★★☆☆☆ 2", f"setrate_{cid}_2")],
            [("★★★☆☆ 3", f"setrate_{cid}_3"), ("★★★★☆ 4", f"setrate_{cid}_4"), ("★★★★★ 5", f"setrate_{cid}_5")],
        ))
        return

    if data.startswith('setrate_'):
        parts = data.split('_')
        cid, rating = int(parts[1]), int(parts[2])
        db.update_client_field(cid, rating=rating)
        client = db.get_client(cid)
        send(uid, f"⭐ Рейтинг клиента *{client.get('name','?')}* → {STARS.get(rating,'?')}")
        return

    # History
    if data.startswith('history_'):
        cid = int(data.split('_')[1])
        client = db.get_client(cid)
        hist = db.get_history(cid, limit=MAX_HISTORY)
        if not hist:
            send(uid, "📜 История переписки пуста.")
            return
        text = f"📜 *История: {client.get('name','?')}*\n\n"
        text += '\n\n'.join(fmt_msg(m) for m in hist[-8:])
        send(uid, text[:4000])
        return

    # Delete confirm
    if data.startswith('del_confirm_'):
        cid = int(data.split('_')[2])
        client = db.get_client(cid)
        send(uid, f"⚠️ Удалить клиента *{client.get('name','?')}* и все его данные?",
             reply_markup=inline_kb(
                 [("🗑 Да, удалить", f"del_do_{cid}"), ("❌ Отмена", f"client_{cid}")],
             ))
        return

    if data.startswith('del_do_'):
        cid = int(data.split('_')[2])
        client = db.get_client(cid)
        name = client.get('name','?') if client else '?'
        db.delete_client(cid)
        send(uid, f"✅ Клиент *{name}* удалён.")
        return

    # Task done select
    if data == 'done_task_select':
        tasks = db.open_tasks(limit=10)
        if not tasks:
            send(uid, "Нет открытых задач.")
            return
        rows = [[(f"#{t['id']} {t['title'][:30]}", f"done_t_{t['id']}")] for t in tasks[:8]]
        send(uid, "Выберите задачу для закрытия:", reply_markup=inline_kb(*rows))
        return

    if data.startswith('done_t_'):
        tid = int(data.split('_')[2])
        db.done_task(tid)
        send(uid, f"✅ Задача #{tid} закрыта!")
        return

    # New client from button
    if data == 'new_client':
        cmd_new_client({'from': cb['from']})
        return

    if data == 'search_client':
        set_state(uid, action='search')
        send(uid, "🔍 Введите запрос для поиска:")
        return

    # Admin panels
    if data == 'admin_clients':
        clients = db.all_clients(limit=15)
        text = f"👥 *Все клиенты ({len(clients)}):*\n\n"
        for c in clients:
            status = STATUS_EMOJI.get(c.get('status',''), '❓')
            text += f"{status} [{c['id']}] *{c['name']}* · {c.get('company','—')[:20]}\n"
        send(uid, text[:4000])
        return

    if data == 'admin_tasks':
        tasks = db.open_tasks(limit=15)
        text = f"✅ *Открытые задачи ({len(tasks)}):*\n\n"
        text += '\n\n'.join(fmt_task(t) for t in tasks) if tasks else "Задач нет."
        send(uid, text[:4000])
        return

    if data == 'admin_messages':
        msgs = db.get_messages(limit=10)
        text = f"📨 *Последние сообщения ({len(msgs)}):*\n\n"
        for m in msgs[:6]:
            text += f"👤 {m.get('client_name','?')}\n{fmt_msg(m)}\n\n"
        send(uid, text[:4000])
        return

    if data == 'admin_logs':
        s = db.stats()
        send(uid,
             f"⚙️ *Системная информация*\n\n"
             f"🤖 LLM: {'OpenRouter' if LLM.is_live() else 'Mock/regex'}\n"
             f"🗄 БД: `{db.DB_PATH}`\n"
             f"📊 Клиентов: {s['clients']}, сообщений: {s['messages']}\n"
             f"🕒 {datetime.now().isoformat()}")
        return


# ── STATE CONTINUATIONS ───────────────────────

def handle_state_text(uid: int, text: str, state: dict) -> bool:
    """Returns True if state handled the message."""
    action = state.get('action')

    if action == 'new_task':
        cid = state.get('task_client')
        if cid:
            tid = db.add_task(cid, text)
            client = db.get_client(cid)
            clear_state(uid)
            send(uid, f"✅ Задача #{tid} создана:\n*{text}*\n👤 {client.get('name','?')}")
            return True

    if action == 'new_note':
        cid = state.get('note_client')
        if cid:
            client = db.get_client(cid)
            existing = client.get('notes','')
            new_notes = (existing + '\n' if existing else '') + f"[{datetime.now().strftime('%d.%m %H:%M')}] {text}"
            db.update_client_field(cid, notes=new_notes)
            clear_state(uid)
            send(uid, f"📝 Заметка добавлена к *{client.get('name','?')}*:\n_{text[:300]}_")
            return True

    return False

# ── MESSAGE ROUTER ────────────────────────────

def get_messages(offset: int = 0) -> list:
    r = tg('getUpdates', offset=offset, timeout=30, allowed_updates=['message', 'callback_query'])
    return r.get('result', [])

def route(update: dict):
    if 'callback_query' in update:
        handle_callback(update['callback_query'])
        return

    msg = update.get('message', {})
    if not msg:
        return

    uid  = msg['from']['id']
    text = msg.get('text', '')

    if DEBUG:
        print(f"[MSG] uid={uid} text={text[:60]!r}")

    # Command dispatch
    cmd = text.split()[0] if text.startswith('/') else ''
    args = text[len(cmd):].strip()

    command_map = {
        '/start':      lambda: cmd_start(msg),
        '/help':       lambda: cmd_help(msg),
        '/stats':      lambda: cmd_stats(msg),
        '/crm':        lambda: cmd_clients(msg),
        '/tasks':      lambda: cmd_tasks(msg),
        '/inbox':      lambda: cmd_inbox(msg),
        '/find':       lambda: cmd_find(msg, args),
        '/newclient':  lambda: cmd_new_client(msg),
        '/translate':  lambda: cmd_translate(msg, args),
        '/note':       lambda: cmd_note(msg, args),
        '/task':       lambda: cmd_task(msg, args),
        '/done':       lambda: cmd_done(msg, args),
        '/admin':      lambda: cmd_admin(msg),
    }

    # Button text → command mapping
    button_map = {
        '📥 Входящие':    lambda: cmd_inbox(msg),
        '👥 Клиенты':    lambda: cmd_clients(msg),
        '✅ Задачи':      lambda: cmd_tasks(msg),
        '📊 Статистика': lambda: cmd_stats(msg),
        '🔍 Найти':      lambda: cmd_find(msg),
        '➕ Новый клиент': lambda: cmd_new_client(msg),
    }

    if cmd in command_map:
        command_map[cmd]()
        return

    if text in button_map:
        button_map[text]()
        return

    # State machine
    state = get_state(uid)
    if state:
        if state.get('action') == 'new_client':
            _handle_new_client_flow(uid, text, state)
            return
        if handle_state_text(uid, text, state):
            return

    # Default: analyze incoming message
    handle_text(msg)

# ── POLLING LOOP ──────────────────────────────

def alert_admin(text: str):
    if ADMIN_CHAT_ID:
        send(ADMIN_CHAT_ID, f"🔔 *Системный алерт*\n\n{text}")

def run():
    db.init()

    # Validate bot token
    me = tg('getMe')
    if not me.get('ok'):
        print(f"\n❌ Ошибка: Неверный токен бота!")
        print(f"   Откройте config.py и вставьте корректный TELEGRAM_BOT_TOKEN")
        print(f"   Создать бота: https://t.me/BotFather → /newbot\n")
        sys.exit(1)

    bot_name = me['result']['username']
    bot_id   = me['result']['id']

    # Set bot commands
    tg('setMyCommands', commands=[
        {'command': 'start',     'description': '🚀 Главное меню'},
        {'command': 'help',      'description': '❓ Справка'},
        {'command': 'inbox',     'description': '📥 Входящие сообщения'},
        {'command': 'crm',       'description': '👥 База клиентов'},
        {'command': 'tasks',     'description': '✅ Задачи'},
        {'command': 'stats',     'description': '📊 Статистика'},
        {'command': 'find',      'description': '🔍 Найти клиента'},
        {'command': 'newclient', 'description': '➕ Новый клиент'},
        {'command': 'translate', 'description': '🔁 Перевести текст'},
        {'command': 'note',      'description': '📝 Заметка к клиенту'},
        {'command': 'task',      'description': '✅ Создать задачу'},
        {'command': 'done',      'description': '☑️ Закрыть задачу'},
        {'command': 'admin',     'description': '🔑 Панель администратора'},
    ])

    mode_str = '🟢 OpenRouter LLM' if LLM.is_live() else '🟡 Regex/mock (добавьте OPENROUTER_API_KEY)'

    print(f"""
╔══════════════════════════════════════════════╗
║  🚀 LOGIST AI BOT ЗАПУЩЕН                   ║
╠══════════════════════════════════════════════╣
║  Бот:     @{bot_name:<34}║
║  ID:      {str(bot_id):<35}║
║  LLM:     {mode_str[:35]:<35}║
║  БД:      {db.DB_PATH[-35:]:<35}║
╠══════════════════════════════════════════════╣
║  Откройте Telegram и напишите боту /start   ║
║  Остановить: Ctrl+C                         ║
╚══════════════════════════════════════════════╝
""")

    if ADMIN_CHAT_ID:
        alert_admin(f"Бот @{bot_name} запущен\nLLM: {mode_str}\n{datetime.now().strftime('%d.%m.%Y %H:%M')}")

    offset = 0
    error_count = 0
    while True:
        try:
            updates = get_messages(offset)
            error_count = 0
            for upd in updates:
                offset = upd['update_id'] + 1
                try:
                    route(upd)
                except Exception as e:
                    print(f"[ERROR] update {upd['update_id']}: {e}")
                    if DEBUG:
                        import traceback
                        traceback.print_exc()
        except KeyboardInterrupt:
            print("\n\n👋 Бот остановлен.")
            if ADMIN_CHAT_ID:
                alert_admin("Бот остановлен (Ctrl+C)")
            break
        except Exception as e:
            error_count += 1
            wait = min(30, error_count * 2)
            print(f"[POLL ERROR] {e} — retry in {wait}s")
            time.sleep(wait)


if __name__ == '__main__':
    run()
