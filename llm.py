"""
Logist AI Bot — LLM Service
OpenRouter (free pool → mistral-small-2503 fallback) + regex mock.
Set OPENROUTER_API_KEY in config.py or env.
"""
import re, json, os, time
import requests

# ── CONFIG (вставьте свой ключ здесь или через env) ──────
try:
    from config import OPENROUTER_API_KEY
except ImportError:
    OPENROUTER_API_KEY = os.environ.get('OPENROUTER_API_KEY', '')

FREE_MODELS = [
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "google/gemma-3-27b-it:free",
]
PAID_FALLBACK = "mistralai/mistral-small-2503"

URGENT = ['срочно','asap','pilnie','urgente','urgent','авария','проблема','застряла','застрял']

LANG_PATTERNS = {
    'ru': r'[а-яёА-ЯЁ]',
    'pl': r'\b(dzień|dobry|proszę|pilnie|potrzebuję|towar|dostawa|ciężarówka)\b',
    'es': r'\b(buenos|necesito|hola|cotización|camión|toneladas|por favor)\b',
    'en': r'\b(hello|need|truck|reefer|pallets|delivery|shipment|quotation)\b',
}

# ── HELPERS ──────────────────────────────────────────────

def detect_lang(text: str) -> str:
    for lang, pat in LANG_PATTERNS.items():
        if re.search(pat, text, re.IGNORECASE):
            return lang
    return 'en'

def is_urgent(text: str) -> bool:
    return any(w in text.lower() for w in URGENT)

def _llm(system: str, user: str, max_tokens: int = 800) -> str | None:
    if not OPENROUTER_API_KEY:
        return None
    for model in FREE_MODELS + [PAID_FALLBACK]:
        try:
            r = requests.post(
                'https://openrouter.ai/api/v1/chat/completions',
                headers={
                    'Authorization': f'Bearer {OPENROUTER_API_KEY}',
                    'Content-Type': 'application/json',
                    'HTTP-Referer': 'https://logist-ai-bot',
                    'X-Title': 'LogistAI',
                },
                json={
                    'model': model,
                    'messages': [
                        {'role': 'system', 'content': system},
                        {'role': 'user',   'content': user},
                    ],
                    'max_tokens': max_tokens,
                    'temperature': 0.3,
                },
                timeout=20,
            )
            if r.status_code == 200:
                return r.json()['choices'][0]['message']['content'].strip()
            if r.status_code == 429:
                time.sleep(1)
        except Exception:
            time.sleep(0.5)
    return None

def _parse_json(text: str) -> dict | None:
    try:
        clean = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
        return json.loads(clean)
    except Exception:
        return None

# ── REGEX EXTRACTORS (работают без API) ──────────────────

def _regex_extract(text: str) -> dict:
    d = {}
    phone = re.search(r'(\+?[\d][\d\s\-\(\)]{8,14}\d)', text)
    if phone:
        d['phone'] = re.sub(r'[\s\-\(\)]', '', phone.group(1))
    email = re.search(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z]{2,}', text)
    if email:
        d['email'] = email.group(0)
    company = re.search(
        r'(?:компани[яи]|фирм[аы]|ООО|ТОО|ИП|LLC|GmbH|Sp\.z\.o\.o|SL|Ltd)[:\s]+([^\.,\n]{3,40})|'
        r'([A-ZА-ЯЁ][a-zA-Zа-яёА-ЯЁ]+\s+(?:Trans|Logistics|Express|Cargo|Freight|GmbH|LLC|Sp|SL|Ltd))',
        text, re.IGNORECASE
    )
    if company:
        d['company'] = (company.group(1) or company.group(2) or '').strip()
    routes = re.findall(
        r'([А-ЯЁA-Z][a-яёa-zA-Z\-]+(?:\s[А-ЯЁA-Z][a-яёa-zA-Z]+)?)\s*[→\-–]+\s*([А-ЯЁA-Z][a-яёa-zA-Z\-]+(?:\s[А-ЯЁA-Z][a-яёa-zA-Z]+)?)',
        text
    )
    if routes:
        d['routes'] = [f"{a} → {b}" for a, b in routes[:3]]
    weight = re.findall(r'(\d+[\.,]?\d*)\s*(?:тонн|тн|т\b|ton[s]?)', text, re.IGNORECASE)
    if weight:
        d['weight_t'] = weight[0]
    pallets = re.findall(r'(\d+)\s*(?:паллет|pallet[s]?|palet)', text, re.IGNORECASE)
    if pallets:
        d['pallets'] = pallets[0]
    cargo = re.findall(
        r'\b(рефрижератор|реф\b|тент|фура|цветы|фрукты|овощи|металл|reefer|flowers|fruits|vegetables)\b',
        text, re.IGNORECASE
    )
    if cargo:
        d['cargo_types'] = list(set([c.lower() for c in cargo]))
    return d

# ── PUBLIC API ────────────────────────────────────────────

def analyze(text: str) -> dict:
    """Full message analysis: language, urgency, extracted data."""
    lang = detect_lang(text)
    urgent = is_urgent(text)

    if OPENROUTER_API_KEY:
        result = _llm(
            """Ты — AI-ассистент логиста. Проанализируй сообщение и верни ТОЛЬКО JSON (без пояснений):
{
  "language": "ru|en|pl|es",
  "is_urgent": true|false,
  "intent": "quote_request|status_check|complaint|document|greeting|other",
  "extracted": {
    "phone": null, "email": null, "company": null,
    "routes": [], "cargo_types": [], "weight_t": null, "pallets": null
  },
  "summary_ru": "краткое резюме на русском (1 предложение)"
}""",
            text[:1500]
        )
        if result:
            parsed = _parse_json(result)
            if parsed:
                return parsed

    # regex fallback
    return {
        'language': lang,
        'is_urgent': urgent,
        'intent': 'other',
        'extracted': _regex_extract(text),
        'summary_ru': text[:100] + ('...' if len(text) > 100 else ''),
        '_mock': True,
    }


def translate(text: str, target: str = 'ru') -> str:
    """Translate text. Falls back to hint-based mock."""
    lang = detect_lang(text)
    if lang == target:
        return text

    if OPENROUTER_API_KEY:
        names = {'ru': 'русский', 'en': 'английский', 'pl': 'польский', 'es': 'испанский'}
        result = _llm(
            f"Переведи сообщение на {names.get(target, target)}. Верни ТОЛЬКО перевод, без пояснений.",
            text[:1000]
        )
        if result:
            return result

    # Hint fallback
    HINTS = {
        'es': {'buenos días': 'добрый день', 'necesito': 'мне нужна', 'cotización': 'ставку',
               'toneladas': 'тонн', 'camión': 'грузовик', 'entrega': 'доставку',
               'hola': 'привет', 'por favor': 'пожалуйста'},
        'pl': {'dzień dobry': 'добрый день', 'potrzebuję': 'мне нужна', 'pilnie': 'срочно',
               'dostawa': 'доставка', 'towar': 'товар', 'ciężarówka': 'грузовик'},
        'en': {'good day': 'добрый день', 'reefer': 'рефрижератор', 'pallets': 'паллет',
               'flowers': 'цветы', 'delivery': 'доставка', 'truck': 'грузовик',
               'shipment': 'отправка', 'quotation': 'коммерческое предложение'},
    }
    hints = HINTS.get(lang, {})
    result = text.lower()
    for src, tgt in hints.items():
        result = result.replace(src, tgt)
    flag = {'es': '🇪🇸', 'pl': '🇵🇱', 'en': '🇬🇧'}.get(lang, '🌐')
    return f"{flag} _{result}_"


def suggest_reply(client: dict, message: str, lang: str = 'ru') -> str:
    """Suggest a short professional reply in given language."""
    if OPENROUTER_API_KEY:
        ctx = f"Клиент: {client.get('name','')}, компания: {client.get('company','')}, маршруты: {client.get('routes','[]')}"
        names = {'ru': 'русском', 'en': 'английском', 'pl': 'польском', 'es': 'испанском'}
        result = _llm(
            f"Ты — ассистент логиста. Напиши краткий профессиональный ответ на сообщение клиента на {names.get(lang,'русском')} языке. "
            f"Контекст клиента: {ctx}. Только текст ответа, без пояснений.",
            message[:800]
        )
        if result:
            return result

    defaults = {
        'ru': "Добрый день! Запрос получен, уточняю информацию. Свяжусь в ближайшее время.",
        'en': "Good day! Request received, clarifying details. Will get back to you shortly.",
        'pl': "Dzień dobry! Zapytanie otrzymane, wyjaśniam szczegóły. Odezwę się wkrótce.",
        'es': "¡Buenos días! Solicitud recibida, aclarando detalles. Me pondré en contacto pronto.",
    }
    return defaults.get(lang, defaults['ru'])


def is_live() -> bool:
    return bool(OPENROUTER_API_KEY)
