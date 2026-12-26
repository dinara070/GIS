import streamlit as st
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import json
import io
import os
import hmac
import datetime
import random as _rnd
import random
import shared_store
import board
import extras
import home
import incidents
from html import escape as esc

try:
    import folium
    from streamlit_folium import st_folium
    FOLIUM_AVAILABLE = True
except ImportError:
    FOLIUM_AVAILABLE = False

st.set_page_config(
    page_title="ГІС Диспетчерська Система Регіональних Електромереж v6.0",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
/* Суцільна риска під усіма вкладками меню — включно з тими, що виходять за межі
   видимої області та доступні через прокрутку/стрілку "›" (інакше в них риска зникає). */
.stTabs [data-baseweb="tab-list"] {
    border-bottom: 1px solid #334155;
    gap: 4px;
}
.stTabs [data-baseweb="tab-list"] button[data-baseweb="tab"] {
    border-bottom: 1px solid #334155 !important;
}
.stTabs [data-baseweb="tab-list"] button[aria-selected="true"] {
    border-bottom: 2px solid #ef4444 !important;
}
</style>
""", unsafe_allow_html=True)

plt.style.use('dark_background')

# ==========================================
# ДОПОМІЖНІ ФУНКЦІЇ: БЕЗПЕКА, СУМІСНІСТЬ, ВИПАДКОВІСТЬ
# ==========================================
# Окремий генератор: глобальні _rnd.seed(...) нижче виконуються на кожному rerun і роблять _rnd детермінованим.
_sys_rnd = random.SystemRandom()
UA_MONTHS = ["січень", "лютий", "березень", "квітень", "травень", "червень",
             "липень", "серпень", "вересень", "жовтень", "листопад", "грудень"]


def _csv_safe_value(v):
    """Нейтралізує значення, що починаються з = + - @ (виконуються як формули в Excel/CSV)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def csv_safe(df):
    out = df.copy()
    for c in out.columns:
        s = out[c]
        if s.dtype == object or pd.api.types.is_string_dtype(s):
            out[c] = s.map(_csv_safe_value)
    return out


def to_csv_bytes(df):
    """CSV для завантаження: захист від формул + utf-8-sig, щоб Excel коректно показував кирилицю."""
    return csv_safe(df).to_csv(index=False).encode("utf-8-sig")


def style_map(styler, fn, subset):
    """Styler.map (pandas >= 2.1) з відкатом на applymap для старіших версій."""
    return styler.map(fn, subset=subset) if hasattr(styler, "map") else styler.applymap(fn, subset=subset)


# ==========================================
# СИСТЕМА АВТОРИЗАЦІЇ
# ==========================================
# Демо-акаунти. У продакшні задайте [users.<login>] у .streamlit/secrets.toml (password, role, display_name, subdivision).
USERS_DB = {
    "dispatcher": {
        "password": "disp2026",
        "role": "dispatcher",
        "display_name": "Диспетчер Коваленко О.В.",
        "subdivision": "Центральний диспетчерський пункт"
    },
    "admin": {
        "password": "admin2026",
        "role": "admin",
        "display_name": "Адміністратор Чорна Єлизавета Миколаївна",
        "subdivision": "ІТ-відділ АТ «Вінницяобленерго»"
    },
    "brigade1": {
        "password": "brigade1",
        "role": "brigade",
        "display_name": "Бригадир Сидоренко В.П.",
        "subdivision": "Бригада №1 (ОВБ Центр)"
    },
    "brigade2": {
        "password": "brigade2",
        "role": "brigade",
        "display_name": "Бригадир Мельник Т.С.",
        "subdivision": "Бригада №2 (Шаргородська дільниця)"
    },
    "crm_manager": {
        "password": "crm2026",
        "role": "crm",
        "display_name": "Менеджер CRM Волошина Н.Б.",
        "subdivision": "Відділ комерційного обліку"
    },
}
DEMO_MODE = os.environ.get("VOE_DEMO", "1") == "1"  # VOE_DEMO=0 — сховати таблицю тестових акаунтів


def _load_users():
    try:
        u = st.secrets.get("users")
        if u:
            return {k: dict(v) for k, v in u.items()}
    except Exception:
        pass
    return USERS_DB


ACTIVE_USERS = _load_users()

ROLE_LABELS = {
    "dispatcher": "👷 Диспетчер",
    "admin": "🔑 Адміністратор",
    "brigade": "🪖 Монтер / Мобільна бригада",
    "crm": "💰 Менеджер CRM",
}

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False
if "current_user" not in st.session_state:
    st.session_state.current_user = None
if "login_error" not in st.session_state:
    st.session_state.login_error = ""

def do_login(username, password):
    uname = username.strip().lower()
    user = ACTIVE_USERS.get(uname)
    if user and hmac.compare_digest(str(user["password"]).encode("utf-8"), (password or "").encode("utf-8")):
        st.session_state.authenticated = True
        st.session_state.current_user = {
            "login": uname, "role": user["role"],
            "display_name": user["display_name"], "subdivision": user["subdivision"]
        }
        st.session_state.login_error = ""
    else:
        st.session_state.login_error = "❌ Невірний логін або пароль. Спробуйте ще раз."

_PERSONAL_STATE_KEYS = (
    "lms_current_test", "uploaded_photos", "camera_shots", "voice_transcript", "geo_arrived",
    "geo_lat", "geo_lon", "geo_time", "gis_pending_point", "diag_demo_requested", "task_closed",
)

def do_logout():
    # Очищаємо персональні дані сеансу, щоб наступний користувач не бачив чужих тестів, фото та GPS.
    for k in _PERSONAL_STATE_KEYS:
        st.session_state.pop(k, None)
    st.session_state.authenticated = False
    st.session_state.current_user = None
    st.session_state.login_error = ""

if not st.session_state.authenticated:
    col_l, col_center, col_r = st.columns([1, 1.4, 1])
    with col_center:
        st.markdown("""
        <div style='text-align:center; padding: 2rem 0 1rem 0;'>
            <div style='font-size: 3rem;'>⚡</div>
            <h2 style='color: #185FA5; margin-bottom: 0;'>АТ «Вінницяобленерго»</h2>
            <p style='color: #555; font-size: 0.9rem; margin-top: 0.3rem;'>
                ГІС Диспетчерська Система v6.0 — Вхід до системи
            </p>
        </div>
        """, unsafe_allow_html=True)
        with st.container(border=True):
            st.markdown("### 🔐 Авторизація")
            username_input = st.text_input("Логін користувача", placeholder="Введіть логін...")
            password_input = st.text_input("Пароль", type="password", placeholder="Введіть пароль...")
            if st.session_state.login_error:
                st.error(st.session_state.login_error)
            if st.button("▶️ Увійти до системи", use_container_width=True, type="primary"):
                do_login(username_input, password_input)
                st.rerun()
        st.markdown("""
        <div style='text-align:center; margin-top: 1.5rem;'>
            <p style='color: #888; font-size: 0.78rem;'>
                🔒 Система розмежування доступу за ролями.<br>
                Для отримання облікових даних зверніться до ІТ-відділу.
            </p>
        </div>
        """, unsafe_allow_html=True)
        if DEMO_MODE:
            with st.expander("ℹ️ Тестові облікові записи (для демо)", expanded=False):
                st.markdown("""
                | Логін | Пароль | Роль |
                |---|---|---|
                | `dispatcher` | `disp2026` | 👷 Диспетчер |
                | `admin` | `admin2026` | 🔑 Адміністратор |
                | `brigade1` | `brigade1` | 🪖 Монтер (Бригада №1) |
                | `brigade2` | `brigade2` | 🪖 Монтер (Бригада №2) |
                | `crm_manager` | `crm2026` | 💰 Менеджер CRM |
                """)
    st.stop()

current_user = st.session_state.current_user
user_role = current_user["role"]

# ==========================================
# 🚨 ОПЕРАТИВНИЙ ЧАТ / СПОВІЩЕННЯ — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# (розміщено рано, до сайдбару, щоб бейдж непрочитаних рахувався одразу)
# ==========================================
BRIGADE_NAMES = ["Бригада №1 (ОВБ Центр)", "Бригада №2 (Шаргородська дільниця)"]
NOTIFY_RECIPIENTS = ["Усі бригади"] + BRIGADE_NAMES
NOTIFY_PRIORITIES = {"🔴 Термінове": "#ef4444", "🟡 Важливе": "#f59e0b", "🔵 Інформаційне": "#38bdf8"}
NOTIFY_CHANNELS = ["📲 Push-сповіщення", "✉️ SMS", "📲✉️ Push + SMS"]
NOTIFY_TEMPLATES = [
    "— оберіть шаблон —",
    "🌩️ Зміна погодних умов у зоні робіт — очікується посилення вітру/грози. Дотримуйтесь техніки безпеки.",
    "🔁 Можливе повторне відключення на лінії протягом найближчої години.",
    "🛑 Термінове припинення робіт — негайно вийдіть на зв'язок з диспетчером.",
    "⚡ На об'єкті зафіксовано стрибок напруги — перевірте показники перед продовженням робіт.",
    "✅ Роботи на суміжній ділянці завершено, можна продовжувати за графіком.",
    "🚗 Змінено маршрут виїзду через ускладнення дорожнього руху.",
]

if "notifications" not in st.session_state:
    _rnd.seed(77)
    _now_notif = datetime.datetime.now()
    _seed_notifications = [
        ("Бригада №2 (Шаргородська дільниця)", "🔴 Термінове", "📲✉️ Push + SMS",
         "Погіршення погодних умов", "Очікується грозовий фронт над Шаргородською дільницею близько 15:00. Призупиніть роботи на висоті до відбою.", 40),
        ("Бригада №1 (ОВБ Центр)", "🟡 Важливе", "📲 Push-сповіщення",
         "Повторне відключення", "На ТП-245 можливе повторне відключення протягом години через заміну обладнання.", 95),
        ("Усі бригади", "🔵 Інформаційне", "📲 Push-сповіщення",
         "Зміна графіка нарядів", "З понеділка наряди видаються централізовано через диспетчерську з 07:30.", 300),
    ]
    st.session_state.notifications = []
    st.session_state.notification_counter = 0
    for recipient, priority, channel, subject, message, minutes_ago in _seed_notifications:
        st.session_state.notification_counter += 1
        sent_dt = _now_notif - datetime.timedelta(minutes=minutes_ago)
        st.session_state.notifications.append({
            "id": f"NOTICE-{st.session_state.notification_counter}",
            "Час": sent_dt.strftime("%d.%m.%Y %H:%M"),
            "_dt": sent_dt,
            "Відправник": "Диспетчер Коваленко О.В.",
            "Отримувач": recipient,
            "Пріоритет": priority,
            "Канал": channel,
            "Тема": subject,
            "Повідомлення": message,
            "Статус": "Прочитано" if minutes_ago > 60 else "Доставлено",
            "Прочитано_ким": [current_user["login"]] if minutes_ago > 60 else [],
        })

shared_store.sync()  # щоб лічильник сповіщень був актуальний

with st.sidebar:
    st.markdown(f"### {ROLE_LABELS.get(user_role, '👤 Користувач')}")
    st.markdown(f"**{current_user['display_name']}**")
    st.markdown(f"*{current_user['subdivision']}*")
    st.divider()
    st.markdown(f"🟢 Сеанс активний  \n`{datetime.datetime.now().strftime('%d.%m.%Y %H:%M')}`")
    board.notification_badge(user_role, current_user)
    if st.button("🚪 Вийти з системи", use_container_width=True):
        do_logout()
        st.rerun()

# ==========================================
# ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================
if "org_structure" not in st.session_state:
    st.session_state.org_structure = {
        "СО «Вінницькі міські ЕМ»": {"база": "м. Вінниця", "дільниці": ["Вінницька міська дільниця"]},
        "СО «Вінницькі центральні ЕМ»": {"база": "м. Вінниця", "дільниці": ["Вінницька", "Літинська", "Тиврівська"]},
        "СО «Вінницькі східні ЕМ»": {"база": "м. Іллінці", "дільниці": ["Іллінецька", "Липовецька", "Немирівська", "Оратівська", "Погребищенська"]},
        "СО «Гайсинські ЕМ»": {"база": "м. Гайсин", "дільниці": ["Гайсинська", "Бершадська", "Теплицька", "Тростянецька", "Чечельницька"]},
        "СО «Жмеринські ЕМ»": {"база": "м. Жмеринка", "дільниці": ["Жмеринська", "Барська", "Шаргородська (повне охоплення громади)"]},
        "СО «Хмільницькі ЕМ»": {"база": "м. Хмільник", "дільниці": ["Хмільницька", "Калинівська", "Козятинська"]},
        "СО «Могилів-Подільські ЕМ»": {"база": "м. Могилів-Подільський", "дільниці": ["Могилів-Подільська", "Мурованокуриловецька", "Чернівецька", "Ямпільська"]},
        "СО «Тульчинські ЕМ»": {"база": "м. Тульчин", "дільниці": ["Тульчинська", "Крижопільська", "Піщанська", "Томашпільська"]}
    }

if "objects" not in st.session_state:
    st.session_state.objects = [
        {"name": "ТП-12", "type": "Підстанція", "status": "Нормальна", "desc": "ВН-110 кВ. Обслуговує: СО Вінницькі міські ЕМ", "latitude": 49.2331, "longitude": 28.4682, "criticality": "Висока", "subdivision": "СО «Вінницькі міські ЕМ»"},
        {"name": "ТП-28", "type": "Підстанція", "status": "Нормальна", "desc": "ВН-35 кВ. Літинський напрямок", "latitude": 49.2425, "longitude": 28.4810, "criticality": "Середня", "subdivision": "СО «Вінницькі центральні ЕМ»"},
        {"name": "ТП-245", "type": "Підстанція", "status": "АВАРІЯ", "desc": "ВН-10 кВ. Потребує термінової заміни обладнання", "latitude": 49.2210, "longitude": 28.4422, "criticality": "Критична", "subdivision": "СО «Вінницькі міські ЕМ»"},
        {"name": "ТП-Шаргород-100", "type": "Підстанція", "status": "Нормальна", "desc": "ВН-35/10 кВ. Шаргородська дільниця. Технічне обслуговування мереж та ліній громади.", "latitude": 48.7364, "longitude": 28.0822, "criticality": "Висока", "subdivision": "СО «Жмеринські ЕМ»"},
        {"name": "ЦОК Шаргород", "type": "Центр клієнтів", "status": "Нормальна", "desc": "Фізичне звернення громадян: приєднання, техумови, документація.", "latitude": 48.7390, "longitude": 28.0805, "criticality": "Низька", "subdivision": "СО «Жмеринські ЕМ»"},
        {"name": "Оп. №9", "type": "Опора", "status": "Попередження", "desc": "Пошкоджено ізолятор після грози. Калинівський напрямок", "latitude": 49.4410, "longitude": 28.5122, "criticality": "Середня", "subdivision": "СО «Хмільницькі ЕМ»"}
    ]

if "log_data" not in st.session_state:
    st.session_state.log_data = [
        {"Час": "23.05 09:14", "Тип": "Аварія", "Об'єкт": "ТП-245", "Опис": "Відключення трансформатора, немає напруги", "Критичність": "Критична"},
        {"Час": "23.05 08:52", "Тип": "Аварія", "Об'єкт": "Оп. №9", "Опис": "Пошкоджено ізолятор після грози у Калинівському районі", "Критичність": "Середня"},
        {"Час": "23.05 07:30", "Тип": "Планове ТО", "Об'єкт": "ТП-Шаргород-100", "Опис": "Профілактичний огляд вимикачів лінії Шаргородської дільниці", "Критичність": "Висока"},
        {"Час": "22.05 18:45", "Тип": "Ремонт", "Об'єкт": "КЛ-3", "Опис": "Замінено кабельну муфту 10 кВ", "Критичність": "Висока"},
        {"Час": "22.05 15:20", "Тип": "Інспекція", "Об'єкт": "Оп. №11", "Опис": "Виявлено корозію на опорі 1988 р.", "Критичність": "Низька"}
    ]

if "schedule_data" not in st.session_state:
    st.session_state.schedule_data = [
        {"Дата": "2026-05-24", "Об'єкт": "ТП-12", "Вид робіт": "Регламентне ТО силового трансформатора", "Статус": "Заплановано"},
        {"Дата": "2026-05-26", "Об'єкт": "ТП-Шаргород-100", "Вид робіт": "Діагностика шин розподільчого пристрою", "Статус": "Підготовка"},
        {"Дата": "2026-05-28", "Об'єкт": "Оп. №11", "Вид робіт": "Заміна застарілої стійки опори", "Статус": "Заплановано"}
    ]

if "selected_object" not in st.session_state:
    st.session_state.selected_object = st.session_state.objects[3]
if "task_closed" not in st.session_state:
    st.session_state.task_closed = False

# ==========================================
# 📨 ЗАЯВКИ КЛІЄНТІВ — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================
REQUEST_TYPES = ["Аварійне відключення", "Нове підключення", "Заміна/повірка лічильника",
                  "Перерахунок / скарга на оплату", "Пошкодження майна", "Інше"]
REQUEST_PRIORITY_SLA_HOURS = {"Критичний": 4, "Високий": 24, "Звичайний": 72}

if "client_requests" not in st.session_state:
    _rnd.seed(123)
    _now = datetime.datetime.now()
    _sample = [
        ("Бойко Іван Петрович", "+380671112233", "м. Вінниця, вул. Київська, 14", "Аварійне відключення",
         "Немає світла в будинку з ранку, сусіди теж без напруги.", "Критичний", "Нова", None),
        ("ОСББ «Мрія»", "+380632223344", "м. Шаргород, вул. Героїв Майдану, 5", "Пошкодження майна",
         "Опора похилилась після грози, загроза падіння на паркан.", "Високий", "В роботі", "Бригада №2 (Шаргородська дільниця)"),
        ("Кравченко Л.П.", "+380501234567", "м. Хмільник, вул. Соборна, 22", "Заміна/повірка лічильника",
         "Лічильник зупинився, показники не змінюються 2 тижні.", "Звичайний", "Передано бригаді", "Бригада №1 (ОВБ Центр)"),
        ("ТОВ «БудМаш»", "+380442345566", "м. Вінниця, вул. Замостянська, 1", "Перерахунок / скарга на оплату",
         "Не згодні з нарахуванням за квітень, прохання перевірити.", "Звичайний", "Нова", None),
        ("Гнатюк О.В.", "+380975566778", "м. Тульчин, центральна частина", "Нове підключення",
         "Потрібні технічні умови на підключення приватного будинку.", "Звичайний", "Виконано", "Бригада №1 (ОВБ Центр)"),
    ]
    st.session_state.client_requests = []
    for i, (name, phone, addr, rtype, desc, prio, status, brigade) in enumerate(_sample):
        created = _now - datetime.timedelta(hours=_rnd.randint(1, 60))
        st.session_state.client_requests.append({
            "id": f"REQ-{1000+i}",
            "Створено": created.strftime("%d.%m.%Y %H:%M"),
            "_created_dt": created,
            "ПІБ / Організація": name,
            "Телефон": phone,
            "Адреса": addr,
            "Тип звернення": rtype,
            "Опис": desc,
            "Пріоритет": prio,
            "Статус": status,
            "Бригада": brigade,
            "Коментар диспетчера": "",
        })

if "request_counter" not in st.session_state:
    st.session_state.request_counter = 1000 + len(st.session_state.client_requests)

# ==========================================
# CRM — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================

# Райони / дільниці та їх координати (центроїди для теплової карти)
CRM_DISTRICTS = [
    {"id": "vinnytsia_city",  "name": "Вінниця міська",     "so": "СО «Вінницькі міські ЕМ»",       "lat": 49.233, "lon": 28.468,
     "consumers_total": 124500, "consumers_paid": 108200, "debt_uah": 4_820_000, "consumption_kwh": 18_450_000, "released_kwh": 19_630_000},
    {"id": "vinnytsia_cent",  "name": "Вінницька центр.",    "so": "СО «Вінницькі центральні ЕМ»",   "lat": 49.320, "lon": 28.560,
     "consumers_total": 38400,  "consumers_paid": 33100,  "debt_uah": 2_150_000, "consumption_kwh": 6_200_000, "released_kwh": 6_530_000},
    {"id": "vinnytsia_east",  "name": "Вінницька східна",    "so": "СО «Вінницькі східні ЕМ»",       "lat": 49.105, "lon": 29.100,
     "consumers_total": 41200,  "consumers_paid": 34800,  "debt_uah": 3_670_000, "consumption_kwh": 7_100_000, "released_kwh": 7_630_000},
    {"id": "haisyn",          "name": "Гайсинська",          "so": "СО «Гайсинські ЕМ»",             "lat": 48.810, "lon": 29.380,
     "consumers_total": 29800,  "consumers_paid": 21400,  "debt_uah": 5_940_000, "consumption_kwh": 5_050_000, "released_kwh": 5_870_000},
    {"id": "zhmerynka",       "name": "Жмеринська + Шаргород", "so": "СО «Жмеринські ЕМ»",          "lat": 48.900, "lon": 28.100,
     "consumers_total": 33600,  "consumers_paid": 30100,  "debt_uah": 1_820_000, "consumption_kwh": 5_700_000, "released_kwh": 6_060_000},
    {"id": "khmilnyk",        "name": "Хмільницька",         "so": "СО «Хмільницькі ЕМ»",           "lat": 49.560, "lon": 27.950,
     "consumers_total": 27100,  "consumers_paid": 23400,  "debt_uah": 2_310_000, "consumption_kwh": 4_600_000, "released_kwh": 4_840_000},
    {"id": "mohyliv",         "name": "Могилів-Подільська",  "so": "СО «Могилів-Подільські ЕМ»",    "lat": 48.450, "lon": 27.800,
     "consumers_total": 24900,  "consumers_paid": 19800,  "debt_uah": 4_480_000, "consumption_kwh": 4_200_000, "released_kwh": 4_830_000},
    {"id": "tulchyn",         "name": "Тульчинська",         "so": "СО «Тульчинські ЕМ»",           "lat": 48.670, "lon": 28.840,
     "consumers_total": 22300,  "consumers_paid": 19700,  "debt_uah": 1_960_000, "consumption_kwh": 3_800_000, "released_kwh": 4_040_000},
]

# Тарифи (грн/кВт·год) — двозонний та тризонний лічильник (2026)
TARIFF_SINGLE  = 4.32   # одноставковий
TARIFF_DAY     = 4.32   # двозонний день    (07:00–23:00)
TARIFF_NIGHT   = 2.16   # двозонний ніч     (23:00–07:00)
TARIFF_PEAK    = 7.01   # тризонний пік     (08:00–11:00, 20:00–22:00)
TARIFF_SEMI    = 4.32   # тризонний напівпік
TARIFF_VALLEY  = 2.16   # тризонний ніч/провал

# Поріг нетехнічних втрат: якщо розрив між "Відпущено в мережу" та "Спожито" по дільниці
# перевищує це значення — це тригер для позапланової перевірки (крадіжки / несправні лічильники).
ENERGY_LOSS_TRIGGER_PCT = 10.0

# Місячна динаміка платежів (% сплачено до кінця кожного місяця)
MONTHS_SHORT = ["Січ", "Лют", "Бер", "Кві", "Тра", "Чер",
                "Лип", "Сер", "Вер", "Жов", "Лис", "Гру"]
_rnd.seed(99)

def _gen_monthly_pay_pct(base):
    return [min(99.5, max(55.0, base + _rnd.uniform(-8, 8))) for _ in range(12)]

if "crm_monthly_pay" not in st.session_state:
    st.session_state.crm_monthly_pay = {d["id"]: _gen_monthly_pay_pct(
        d["consumers_paid"] / d["consumers_total"] * 100
    ) for d in CRM_DISTRICTS}

_rnd.seed(2077)

def _gen_monthly_loss_pct(base_pct):
    return [max(1.5, min(28.0, base_pct + _rnd.uniform(-2.2, 2.2))) for _ in range(12)]

if "crm_monthly_loss" not in st.session_state:
    st.session_state.crm_monthly_loss = {
        d["id"]: _gen_monthly_loss_pct(
            round((d["released_kwh"] - d["consumption_kwh"]) / d["released_kwh"] * 100, 2)
        ) for d in CRM_DISTRICTS
    }

# Категорії боржників
DEBTOR_CATEGORIES = ["Населення", "Бюджетні орг.", "Підприємства", "ОСББ / ЖКГ", "Агросектор"]
if "crm_debtors" not in st.session_state:
    _rnd.seed(42)
    st.session_state.crm_debtors = []
    _names = [
        ("ТОВ «Агро-Вінниця»","Агросектор"),("ФОП Ткаченко В.М.","Населення"),
        ("КП «Теплосервіс»","Бюджетні орг."),("ОСББ «Центральний»","ОСББ / ЖКГ"),
        ("ТОВ «БудМаш»","Підприємства"),("ДП «Водоканал»","Бюджетні орг."),
        ("ФОП Кравченко Л.П.","Населення"),("ОСББ «Садовий»","ОСББ / ЖКГ"),
        ("ТОВ «ЕнергоПром»","Підприємства"),("ФОП Гнатюк О.В.","Населення"),
        ("КЗ «СШ №15»","Бюджетні орг."),("ТОВ «Кормові культури»","Агросектор"),
        ("ОСББ «Мрія»","ОСББ / ЖКГ"),("ТОВ «Мегалит»","Підприємства"),
        ("ФОП Савченко І.С.","Населення"),
    ]
    _districts_ids = [d["id"] for d in CRM_DISTRICTS]
    for nm, cat in _names:
        debt = round(_rnd.uniform(12_000, 840_000), 2)
        months_overdue = _rnd.randint(1, 18)
        st.session_state.crm_debtors.append({
            "Назва / ПІБ": nm,
            "Категорія": cat,
            "Дільниця": _rnd.choice(CRM_DISTRICTS)["name"],
            "Борг (грн)": debt,
            "Місяців прострочення": months_overdue,
            "Статус": "⛔ Відключено" if months_overdue > 6 else ("⚠️ Попередження" if months_overdue > 2 else "🟡 Нагадування"),
            "Останній платіж": (datetime.date.today() - datetime.timedelta(days=months_overdue * 30)).strftime("%d.%m.%Y"),
        })

# ==========================================
# 📦 РЕСУРСНИЙ МЕНЕДЖМЕНТ (ASSET & INVENTORY) — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================
ASSET_CATALOG = [
    ("Ізолятори", "шт"),
    ("Силові запобіжники", "шт"),
    ("Силові трансформатори", "шт"),
    ("Кабель ВН (10-35 кВ)", "м"),
    ("Кабель НН (0.4 кВ)", "м"),
    ("Опори залізобетонні", "шт"),
    ("Роз'єднувачі", "шт"),
    ("Кабельні муфти", "шт"),
    ("Засоби захисту (ЗІЗ)", "компл."),
]

# Категорії обладнання, релевантні для кожного типу об'єкта мережі.
# Використовується для автоматичної перевірки складу при реєстрації аварії.
OBJECT_TYPE_REQUIRED_ASSETS = {
    "Підстанція": ["Силові запобіжники", "Силові трансформатори", "Роз'єднувачі"],
    "Опора": ["Ізолятори", "Опори залізобетонні", "Кабель ВН (10-35 кВ)"],
    "Центр клієнтів": [],
}

if "inventory" not in st.session_state:
    _rnd.seed(2026)
    st.session_state.inventory = []
    _inv_id = 0
    for _so_name in st.session_state.org_structure.keys():
        for _item_name, _unit in ASSET_CATALOG:
            _inv_id += 1
            _min_threshold = _rnd.choice([3, 5, 8, 10])
            _qty = _rnd.randint(2, 40)
            st.session_state.inventory.append({
                "id": f"INV-{_inv_id:04d}",
                "СО": _so_name,
                "Найменування": _item_name,
                "Одиниця": _unit,
                "Кількість": _qty,
                "Мін. запас": _min_threshold,
            })
    # Навмисно занулюємо силові запобіжники на складі Жмеринських ЕМ (охоплює Шаргородську
    # дільницю) — демонстраційний сценарій «Увага: немає в наявності» при реєстрації аварії.
    for _inv_item in st.session_state.inventory:
        if _inv_item["СО"] == "СО «Жмеринські ЕМ»" and _inv_item["Найменування"] == "Силові запобіжники":
            _inv_item["Кількість"] = 0
        if _inv_item["СО"] == "СО «Вінницькі міські ЕМ»" and _inv_item["Найменування"] == "Силові трансформатори":
            _inv_item["Кількість"] = 1

if "inventory_counter" not in st.session_state:
    st.session_state.inventory_counter = len(st.session_state.inventory)

if "gis_last_stock_check" not in st.session_state:
    st.session_state.gis_last_stock_check = None

def get_stock_status(qty, min_threshold):
    if qty <= 0:
        return "🔴 Немає в наявності", "#ef4444"
    if qty < min_threshold:
        return "🟡 Низький запас", "#f59e0b"
    return "🟢 Норма", "#22c55e"

def get_inventory_for_subdivision(subdivision):
    return [i for i in st.session_state.inventory if i["СО"] == subdivision]

def check_stock_warnings_for_object(obj):
    """Перевіряє наявність ключових запчастин на складі підпорядкування об'єкта,
    релевантних його типу (напр. для 'Підстанція' — силові запобіжники, трансформатори)."""
    subdivision = obj.get("subdivision")
    obj_type = obj.get("type")
    required_categories = OBJECT_TYPE_REQUIRED_ASSETS.get(obj_type, [])
    warnings = []
    if not subdivision or not required_categories:
        return warnings
    sub_inventory = get_inventory_for_subdivision(subdivision)
    for cat in required_categories:
        match = next((i for i in sub_inventory if i["Найменування"] == cat), None)
        if match is None:
            continue
        label, color = get_stock_status(match["Кількість"], match["Мін. запас"])
        if label != "🟢 Норма":
            warnings.append({
                "item": cat, "qty": match["Кількість"], "unit": match["Одиниця"],
                "min": match["Мін. запас"], "label": label, "color": color,
                "subdivision": subdivision,
            })
    return warnings

def render_stock_warnings(warnings, context_label=""):
    """Відображає попередження про дефіцит запчастин у форматі st.error/st.warning."""
    if not warnings:
        st.success(f"✅ Перевірка складу{(' — ' + context_label) if context_label else ''}: необхідні запчастини в наявності.")
        return
    for w in warnings:
        if w["label"] == "🔴 Немає в наявності":
            st.error(
                f"🚨 Увага: на складі **{w['subdivision']}** немає в наявності «{w['item']}» "
                f"(0 {w['unit']}, потрібно мін. {w['min']} {w['unit']})."
            )
        else:
            st.warning(
                f"⚠️ Низький запас на складі **{w['subdivision']}**: «{w['item']}» — "
                f"{w['qty']} {w['unit']} (мін. {w['min']} {w['unit']})."
            )

# ==========================================
# 🦺 ОХОРОНА ПРАЦІ ТА БЕЗПЕКА (SAFETY & COMPLIANCE) — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================
BRIEFING_TYPES = ["Цільовий (перед зміною)", "Повторний", "Позаплановий", "Вступний", "Первинний"]
BRIEFING_TOPICS = [
    "ПТБ (Правила технічної безпеки)",
    "ПЕЕ (Правила експлуатації електроустановок)",
    "Правила пожежної безпеки",
    "Надання домедичної допомоги",
]

PPE_TYPES_PERIODICITY_MONTHS = {
    "Діелектричні рукавички": 6,
    "Діелектричний килимок": 12,
    "Інструмент з ізольованими ручками": 12,
    "Штанга ізолювальна": 12,
    "Каска захисна діелектрична": 24,
    "Пояс запобіжний (страхувальний)": 12,
}

DANGER_ZONE_REASONS = [
    "Наряд-допуск: планове ТО", "Аварійно-відновлювальні роботи",
    "Заміна обладнання", "Огляд / діагностика",
]

if "safety_briefings" not in st.session_state:
    _rnd.seed(31)
    _sb_now = datetime.datetime.now()
    st.session_state.safety_briefings = []
    _brief_id = 0
    for _b_name, _days_ago in [(BRIGADE_NAMES[0], 0), (BRIGADE_NAMES[1], 2)]:
        _brief_id += 1
        _dt = _sb_now - datetime.timedelta(days=_days_ago, hours=_rnd.randint(0, 4))
        st.session_state.safety_briefings.append({
            "id": f"BRF-{_brief_id:04d}",
            "Дата": _dt.strftime("%d.%m.%Y"), "Час": _dt.strftime("%H:%M"),
            "_dt": _dt,
            "Бригада": _b_name,
            "Тип інструктажу": "Цільовий (перед зміною)",
            "Тема": "ПТБ (Правила технічної безпеки)",
            "Провів": "Диспетчер Коваленко О.В.",
            "Підпис підтверджено": True,
        })
if "safety_briefing_counter" not in st.session_state:
    st.session_state.safety_briefing_counter = len(st.session_state.safety_briefings)

if "ppe_inventory" not in st.session_state:
    _rnd.seed(77)
    st.session_state.ppe_inventory = []
    _ppe_id = 0
    for _b_name in BRIGADE_NAMES:
        for _ppe_type, _period_months in PPE_TYPES_PERIODICITY_MONTHS.items():
            _ppe_id += 1
            _days_since_test = _rnd.randint(10, _period_months * 30 - 20)
            _last_test = datetime.date.today() - datetime.timedelta(days=_days_since_test)
            st.session_state.ppe_inventory.append({
                "id": f"PPE-{_ppe_id:04d}",
                "Бригада": _b_name,
                "Тип ЗІЗ": _ppe_type,
                "Інв. №": f"{_rnd.randint(100, 999)}-{_ppe_id}",
                "Періодичність, міс": _period_months,
                "_last_test": _last_test,
            })
    # Навмисно робимо рукавички Бригади №2 простроченими — демонстраційний сценарій
    # автоматичного блокування робіт під напругою через прострочені ЗІЗ.
    for _item in st.session_state.ppe_inventory:
        if _item["Бригада"] == BRIGADE_NAMES[1] and _item["Тип ЗІЗ"] == "Діелектричні рукавички":
            _item["_last_test"] = datetime.date.today() - datetime.timedelta(days=220)
if "ppe_counter" not in st.session_state:
    st.session_state.ppe_counter = len(st.session_state.ppe_inventory)

if "danger_zones" not in st.session_state:
    st.session_state.danger_zones = []
    _seed_obj = next((o for o in st.session_state.objects if o["name"] == "ТП-Шаргород-100"), None)
    if _seed_obj:
        st.session_state.danger_zones.append({
            "id": "DZ-0001",
            "Об'єкт": _seed_obj["name"],
            "latitude": _seed_obj["latitude"], "longitude": _seed_obj["longitude"],
            "Бригада": BRIGADE_NAMES[1],
            "Причина": "Наряд-допуск: планове ТО",
            "Початок": (datetime.datetime.now() - datetime.timedelta(hours=2)).strftime("%d.%m.%Y %H:%M"),
            "Кінець": None,
            "Статус": "Активна",
            "Створив": "Диспетчер Коваленко О.В.",
        })
if "danger_zone_counter" not in st.session_state:
    st.session_state.danger_zone_counter = len(st.session_state.danger_zones)

def get_ppe_next_test_date(item):
    return item["_last_test"] + datetime.timedelta(days=item["Періодичність, міс"] * 30)

def get_ppe_status(item):
    next_test = get_ppe_next_test_date(item)
    days_left = (next_test - datetime.date.today()).days
    if days_left < 0:
        return "🔴 Прострочено", "#ef4444", days_left
    if days_left <= 30:
        return "🟡 Плановий огляд", "#f59e0b", days_left
    return "🟢 Дійсний", "#22c55e", days_left

def get_active_danger_zone(obj_name):
    return next((z for z in st.session_state.danger_zones if z["Об'єкт"] == obj_name and z["Статус"] == "Активна"), None)

def get_last_briefing(brigade_name):
    briefs = [b for b in st.session_state.safety_briefings if b["Бригада"] == brigade_name]
    if not briefs:
        return None
    return max(briefs, key=lambda b: b["_dt"])

# ==========================================
# ⚡ ВЗАЄМОДІЯ З УКРЕНЕРГО (СИСТЕМНИЙ ОПЕРАТОР) — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================
GPV_QUEUES = ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2"]
GPV_RESTRICTION_LEVELS = [
    "Рівень не застосовується", "Рівень 1", "Рівень 2", "Рівень 3",
    "Рівень 4", "Рівень 5", "Рівень 6",
]
PROTECTED_FACILITY_CATEGORIES = [
    "1 категорія (об'єкти життєзабезпечення)",
    "2 категорія (соціально важливі об'єкти)",
]

def generate_gpv_schedule(level_index):
    """Генерує матрицю графіка погодинних відключень (24 години × 6 черг) для заданого
    рівня обмеження. Формат: True = напруга є, False = відключено. level_index: 0..6."""
    hours_off = min(level_index * 2, 20)
    schedule = {}
    for i, queue in enumerate(GPV_QUEUES):
        start = (i * 4) % 24
        off_hours = {(start + h) % 24 for h in range(hours_off)}
        schedule[queue] = [h not in off_hours for h in range(24)]
    return schedule

if "gpv_current_level" not in st.session_state:
    st.session_state.gpv_current_level = "Рівень 2"
if "gpv_schedule" not in st.session_state:
    st.session_state.gpv_schedule = generate_gpv_schedule(GPV_RESTRICTION_LEVELS.index(st.session_state.gpv_current_level))
if "gpv_last_update" not in st.session_state:
    st.session_state.gpv_last_update = {
        "Час": datetime.datetime.now().strftime("%d.%m.%Y %H:%M"),
        "Джерело": "НЕК «Укренерго» — офіційне диспетчерське розпорядження",
        "Ким внесено": "Диспетчер Коваленко О.В.",
    }
if "gpv_update_log" not in st.session_state:
    st.session_state.gpv_update_log = [dict(st.session_state.gpv_last_update, Рівень=st.session_state.gpv_current_level)]

# Демонстраційна прив'язка адрес (з реєстру звернень клієнтів) до черг ГПВ
if "gpv_address_queue_map" not in st.session_state:
    st.session_state.gpv_address_queue_map = {
        "київська": "1.1", "соборна": "1.2", "замостянська": "2.1",
        "героїв майдану": "2.2", "центральна": "3.1", "шевченка": "3.2",
        "незалежності": "1.1", "миру": "2.1",
    }

def get_queue_for_address(address_query):
    q = address_query.strip().lower()
    if not q:
        return None
    for street, queue in st.session_state.gpv_address_queue_map.items():
        if street in q:
            return queue
    return None

def get_off_hours_for_queue(queue):
    sched = st.session_state.gpv_schedule.get(queue, [True] * 24)
    return [h for h, is_on in enumerate(sched) if not is_on]

if "protected_facilities" not in st.session_state:
    st.session_state.protected_facilities = [
        {"id": "PF-0001", "name": "КНП «Вінницька обласна клінічна лікарня»", "category": PROTECTED_FACILITY_CATEGORIES[0],
         "address": "м. Вінниця, вул. Пирогова", "subdivision": "СО «Вінницькі міські ЕМ»",
         "contact": "+380432550101", "latitude": 49.2280, "longitude": 28.4796},
        {"id": "PF-0002", "name": "КП «Вінницяводоканал» (головна насосна станція)", "category": PROTECTED_FACILITY_CATEGORIES[0],
         "address": "м. Вінниця, вул. Немирівське шосе", "subdivision": "СО «Вінницькі міські ЕМ»",
         "contact": "+380432550202", "latitude": 49.2185, "longitude": 28.5010},
        {"id": "PF-0003", "name": "Шаргородська центральна районна лікарня", "category": PROTECTED_FACILITY_CATEGORIES[0],
         "address": "м. Шаргород, вул. Героїв Майдану", "subdivision": "СО «Жмеринські ЕМ»",
         "contact": "+380432550303", "latitude": 48.7382, "longitude": 28.0798},
        {"id": "PF-0004", "name": "Обласна станція екстреної медичної допомоги", "category": PROTECTED_FACILITY_CATEGORIES[0],
         "address": "м. Вінниця, вул. Хмельницьке шосе", "subdivision": "СО «Вінницькі центральні ЕМ»",
         "contact": "+380432550404", "latitude": 49.2460, "longitude": 28.4550},
        {"id": "PF-0005", "name": "Пологовий будинок №2", "category": PROTECTED_FACILITY_CATEGORIES[0],
         "address": "м. Вінниця, вул. Келецька", "subdivision": "СО «Вінницькі міські ЕМ»",
         "contact": "+380432550505", "latitude": 49.2395, "longitude": 28.4635},
        {"id": "PF-0006", "name": "КП «Хмільникводоканал»", "category": PROTECTED_FACILITY_CATEGORIES[0],
         "address": "м. Хмільник, вул. Соборна", "subdivision": "СО «Хмільницькі ЕМ»",
         "contact": "+380432550606", "latitude": 49.5555, "longitude": 27.9530},
        {"id": "PF-0007", "name": "Гайсинська центральна районна лікарня", "category": PROTECTED_FACILITY_CATEGORIES[0],
         "address": "м. Гайсин, вул. Соборна", "subdivision": "СО «Гайсинські ЕМ»",
         "contact": "+380432550707", "latitude": 48.8115, "longitude": 29.3790},
        {"id": "PF-0008", "name": "Міська рада (центр надання адмінпослуг)", "category": PROTECTED_FACILITY_CATEGORIES[1],
         "address": "м. Тульчин, центральна частина", "subdivision": "СО «Тульчинські ЕМ»",
         "contact": "+380432550808", "latitude": 48.6710, "longitude": 28.8420},
    ]
if "protected_facility_counter" not in st.session_state:
    st.session_state.protected_facility_counter = len(st.session_state.protected_facilities)

# ==========================================
# 🎓 НАВЧАННЯ ТА ТЕСТУВАННЯ (LMS) — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================
LMS_PASS_THRESHOLD_PCT = 80
LMS_CERT_VALIDITY_DAYS = 365
LMS_TEST_QUESTIONS_COUNT = 5
LMS_TOPICS = ["ПТБ", "ПЕЕ", "Пожежна безпека", "Домедична допомога"]

LMS_QUESTION_BANK = [
    {"id": "Q01", "topic": "ПТБ",
     "question": "Перед початком робіт на відключеній ділянці мережі бригада повинна:",
     "options": ["Перевірити відсутність напруги покажчиком напруги", "Розпочати роботи одразу",
                 "Зняти засоби захисту", "Викликати диспетчера лише після завершення робіт"], "correct": 0},
    {"id": "Q02", "topic": "ПТБ",
     "question": "Хто має право видавати наряд-допуск на роботи в діючих електроустановках?",
     "options": ["Будь-який працівник бригади", "Відповідальний керівник робіт",
                 "Водій службового автомобіля", "Клієнт"], "correct": 1},
    {"id": "Q03", "topic": "ПТБ",
     "question": "Мінімальний склад бригади для робіт в електроустановках напругою понад 1000 В — не менше:",
     "options": ["1 особи", "2 осіб", "5 осіб", "10 осіб"], "correct": 1},
    {"id": "Q04", "topic": "ПТБ",
     "question": "Знак «Не вмикати! Працюють люди» встановлюється:",
     "options": ["На комутаційних апаратах, з яких знято напругу для проведення робіт", "На в'їзді до диспетчерської",
                 "На особистому автомобілі бригадира", "На складі ЗІЗ"], "correct": 0},
    {"id": "Q05", "topic": "ПЕЕ",
     "question": "Планове технічне обслуговування силового трансформатора проводиться згідно з:",
     "options": ["Особистим бажанням електромонтера", "Графіком ПЕЕ (Правил експлуатації електроустановок)",
                 "Лише погодними умовами", "Рішенням клієнта"], "correct": 1},
    {"id": "Q06", "topic": "ПЕЕ",
     "question": "Термін періодичної перевірки діелектричних рукавичок становить:",
     "options": ["1 місяць", "6 місяців", "5 років", "Не перевіряються"], "correct": 1},
    {"id": "Q07", "topic": "Пожежна безпека",
     "question": "У разі загоряння електроустановки під напругою забороняється гасити вогонь:",
     "options": ["Вуглекислотним вогнегасником", "Порошковим вогнегасником", "Водою", "Піском"], "correct": 2},
    {"id": "Q08", "topic": "Пожежна безпека",
     "question": "Первинні засоби пожежогасіння на об'єкті електромереж повинні перевірятися:",
     "options": ["Ніколи", "Раз на 5 років", "Регулярно згідно з графіком", "Тільки після пожежі"], "correct": 2},
    {"id": "Q09", "topic": "Домедична допомога",
     "question": "Перша дія при виявленні потерпілого під напругою:",
     "options": ["Негайно доторкнутися голими руками", "Знеструмити ділянку або відтягнути потерпілого ізольованим предметом",
                 "Залишити до приїзду швидкої", "Полити водою"], "correct": 1},
    {"id": "Q10", "topic": "Домедична допомога",
     "question": "Ознака зупинки серця, за якої необхідно розпочати непрямий масаж серця:",
     "options": ["Відсутність дихання та пульсу", "Легкий кашель", "Почервоніння шкіри", "Позіхання"], "correct": 0},
]

EMPLOYEE_ROSTER = [
    {"id": "EMP-001", "name": "Сидоренко В.П.", "position": "Бригадир", "brigade": BRIGADE_NAMES[0]},
    {"id": "EMP-002", "name": "Іванов О.М.", "position": "Електромонтер", "brigade": BRIGADE_NAMES[0]},
    {"id": "EMP-003", "name": "Петров С.В.", "position": "Електромонтер", "brigade": BRIGADE_NAMES[0]},
    {"id": "EMP-004", "name": "Мельник Т.С.", "position": "Бригадир", "brigade": BRIGADE_NAMES[1]},
    {"id": "EMP-005", "name": "Коваль Р.І.", "position": "Електромонтер", "brigade": BRIGADE_NAMES[1]},
    {"id": "EMP-006", "name": "Бондаренко Д.О.", "position": "Електромонтер", "brigade": BRIGADE_NAMES[1]},
]

if "lms_test_attempts" not in st.session_state:
    _now_lms = datetime.datetime.now()
    st.session_state.lms_test_attempts = []
    _lms_seed = [
        ("EMP-001", 200, 90), ("EMP-002", 340, 85), ("EMP-003", 400, 82),
        ("EMP-004", 50, 100), ("EMP-006", 10, 90),
    ]
    _lms_id = 0
    for _emp_id, _days_ago, _score in _lms_seed:
        _lms_id += 1
        _emp = next(e for e in EMPLOYEE_ROSTER if e["id"] == _emp_id)
        _dt = _now_lms - datetime.timedelta(days=_days_ago)
        st.session_state.lms_test_attempts.append({
            "id": f"LMS-{_lms_id:04d}", "employee_id": _emp_id, "employee_name": _emp["name"],
            "brigade": _emp["brigade"], "topic": "Змішана (усі теми)",
            "Дата": _dt.strftime("%d.%m.%Y"), "_dt": _dt,
            "correct_count": round(_score / 100 * LMS_TEST_QUESTIONS_COUNT),
            "total_count": LMS_TEST_QUESTIONS_COUNT, "score_pct": _score,
            "passed": _score >= LMS_PASS_THRESHOLD_PCT,
        })
    # EMP-005 навмисно ніколи не проходив тестування — демонстраційний сценарій "🔴 Не атестований".
if "lms_test_counter" not in st.session_state:
    st.session_state.lms_test_counter = len(st.session_state.lms_test_attempts)
if "lms_current_test" not in st.session_state:
    st.session_state.lms_current_test = None

def get_latest_passed_attempt(employee_id):
    passed = [a for a in st.session_state.lms_test_attempts if a["employee_id"] == employee_id and a["passed"]]
    if not passed:
        return None
    return max(passed, key=lambda a: a["_dt"])

def get_certification_status(employee_id):
    latest = get_latest_passed_attempt(employee_id)
    if latest is None:
        return "🔴 Не атестований", "#ef4444", None
    days_left = (latest["_dt"].date() + datetime.timedelta(days=LMS_CERT_VALIDITY_DAYS) - datetime.date.today()).days
    if days_left < 0:
        return "🔴 Прострочено", "#ef4444", days_left
    if days_left <= 30:
        return "🟡 Термін спливає", "#f59e0b", days_left
    return "🟢 Атестований", "#22c55e", days_left


GIS_OBJECT_TYPES = ["Опора", "Підстанція", "Центр клієнтів"]
GIS_STATUS_OPTIONS = ["Нормальна", "Попередження", "АВАРІЯ"]
GIS_CRITICALITY_OPTIONS = ["Низька", "Середня", "Висока", "Критична"]

if "gis_pending_point" not in st.session_state:
    st.session_state.gis_pending_point = None
if "gis_object_counter" not in st.session_state:
    st.session_state.gis_object_counter = len(st.session_state.objects)
if "gis_edit_log" not in st.session_state:
    st.session_state.gis_edit_log = []

# ==========================================
# 📄 ДИСПЕТЧЕРСЬКА ДОКУМЕНТАЦІЯ (DOCUMENT MANAGEMENT) — ІНІЦІАЛІЗАЦІЯ ДАНИХ
# ==========================================
PERMIT_WORK_TYPES = [
    "Планове технічне обслуговування", "Аварійно-відновлювальні роботи",
    "Заміна обладнання", "Огляд / діагностика", "Земляні роботи поблизу мереж",
    "Роботи під напругою (ПУН)", "Роботи зі зняттям напруги",
]
PERMIT_STATUS_FLOW = ["Чернетка", "Погоджено диспетчером", "Видано бригаді", "У виконанні", "Закрито", "Скасовано"]
PERMIT_STATUS_COLORS = {
    "Чернетка": "#94a3b8", "Погоджено диспетчером": "#38bdf8", "Видано бригаді": "#a855f7",
    "У виконанні": "#f59e0b", "Закрито": "#22c55e", "Скасовано": "#ef4444",
}

def _next_permit_expiry_str(days=1):
    return (datetime.datetime.now() + datetime.timedelta(days=days)).strftime("%d.%m.%Y %H:%M")

if "permits" not in st.session_state:
    _rnd.seed(555)
    _now_p = datetime.datetime.now()
    st.session_state.permits = []
    _seed_permits = [
        # (об'єкт, вид робіт, статус, дата видачі (дні тому), бригада, керівник робіт, допускач, склад)
        ("ТП-Шаргород-100", "Планове технічне обслуговування", "У виконанні", 0,
         BRIGADE_NAMES[1], "Мельник Т.С.", "Диспетчер Коваленко О.В.",
         "Мельник Т.С., Коваль Р.І., Бондаренко Д.О."),
        ("ТП-245", "Аварійно-відновлювальні роботи", "Видано бригаді", 0,
         BRIGADE_NAMES[0], "Сидоренко В.П.", "Диспетчер Коваленко О.В.",
         "Сидоренко В.П., Іванов О.М."),
        ("Оп. №9", "Огляд / діагностика", "Закрито", 3,
         BRIGADE_NAMES[0], "Сидоренко В.П.", "Диспетчер Коваленко О.В.",
         "Сидоренко В.П., Петров С.В."),
    ]
    for i, (obj_name, wtype, status, days_ago, brigade, leader, admitter, crew) in enumerate(_seed_permits):
        st.session_state.permits.append({
            "id": f"PERMIT-{2026}{i+1:04d}",
            "Об'єкт": obj_name,
            "Вид робіт": wtype,
            "Зміст завдання": f"Виконання робіт: {wtype.lower()} на об'єкті «{obj_name}».",
            "Заходи безпеки": "Заземлення встановлено, знято напругу, вивішено плакати безпеки, огороджено робочу зону.",
            "Особливі умови": "—",
            "Відповідальний керівник робіт": leader,
            "Допускач": admitter,
            "Бригада": brigade,
            "Склад бригади": crew,
            "Дата видачі": (_now_p - datetime.timedelta(days=days_ago)).strftime("%d.%m.%Y %H:%M"),
            "Термін дії до": (_now_p - datetime.timedelta(days=days_ago) + datetime.timedelta(days=1)).strftime("%d.%m.%Y %H:%M"),
            "Статус": status,
            "Підпис допускача": True,
            "Підпис керівника робіт": status in ("Видано бригаді", "У виконанні", "Закрито"),
            "Підпис бригадира (отримання)": status in ("У виконанні", "Закрито"),
            "Дата закриття": (_now_p - datetime.timedelta(days=days_ago) + datetime.timedelta(hours=6)).strftime("%d.%m.%Y %H:%M") if status == "Закрито" else None,
            "Звіт про виконання": "Роботи виконано в повному обсязі, зауважень немає." if status == "Закрито" else "",
            "Створив": "Диспетчер Коваленко О.В.",
            "_created_dt": _now_p - datetime.timedelta(days=days_ago),
        })
if "permit_counter" not in st.session_state:
    st.session_state.permit_counter = len(st.session_state.permits)

def get_permit_status_color(status):
    return PERMIT_STATUS_COLORS.get(status, "#94a3b8")

# ── Бібліотека нормативної документації (ПУЕ / ПТЕ / ПТБ) ──
NORMATIVE_LIBRARY = [
    {"код": "ПУЕ", "розділ": "1.7", "назва": "Заземлення та захисні заходи електробезпеки",
     "текст": "Усі металеві неструмовідні частини електроустановок, які можуть опинитися під напругою, "
              "підлягають заземленню або занулюванню. Опір заземлювального пристрою в електроустановках "
              "напругою до 1000 В не повинен перевищувати 4 Ом (при потужності джерела до 100 кВА — 10 Ом).",
     "теги": ["заземлення", "електробезпека", "опір"]},
    {"код": "ПУЕ", "розділ": "2.4", "назва": "Повітряні лінії електропередачі напругою до 1 кВ",
     "текст": "Габарит повітряної лінії до поверхні землі в населеній місцевості повинен бути не менше 6 м, "
              "поза населеною місцевістю — не менше 5 м. Перетин з дорогами вимагає додаткового погодження "
              "з балансоутримувачем дороги.",
     "теги": ["ЛЕП", "габарити", "повітряні лінії"]},
    {"код": "ПУЕ", "розділ": "4.2", "назва": "Розподільчі пристрої та підстанції",
     "текст": "Розподільчі пристрої повинні мати огородження, що виключає доступ сторонніх осіб до "
              "струмовідних частин. Двері приміщень РП повинні відкриватися назовні та мати самозамикальні замки.",
     "теги": ["РП", "підстанція", "огородження"]},
    {"код": "ПТЕ", "розділ": "3.1", "назва": "Технічне обслуговування силових трансформаторів",
     "текст": "Планове технічне обслуговування силових трансформаторів проводиться не рідше одного разу "
              "на 6 місяців. Позачергове обслуговування призначається після спрацювання газового захисту "
              "або виявлення відхилень параметрів масла.",
     "теги": ["трансформатор", "ТО", "графік"]},
    {"код": "ПТЕ", "розділ": "3.4", "назва": "Експлуатація повітряних ліній електропередачі",
     "текст": "Огляди повітряних ліній без підйому на опори проводяться не рідше 1 разу на 6 місяців. "
              "Позачергові огляди призначаються після стихійних явищ (гроза, ожеледь, ураганний вітер).",
     "теги": ["ЛЕП", "огляд", "графік"]},
    {"код": "ПТЕ", "розділ": "5.2", "назва": "Оперативні перемикання в електроустановках",
     "текст": "Оперативні перемикання виконуються за розпорядженням або за бланком перемикань, "
              "складеним відповідно до затвердженої диспетчерської схеми. Самовільні перемикання без "
              "дозволу вищого оперативного персоналу забороняються.",
     "теги": ["перемикання", "диспетчер", "бланк перемикань"]},
    {"код": "ПТБ", "розділ": "2.1", "назва": "Порядок оформлення наряду-допуску",
     "текст": "Наряд-допуск оформлюється на бланку встановленого зразка, підписується особою, яка видає наряд "
              "(допускачем), відповідальним керівником робіт та виконавцем робіт. Термін дії наряду-допуску — "
              "не більше 15 календарних днів з можливістю продовження на один термін.",
     "теги": ["наряд-допуск", "оформлення", "термін дії"]},
    {"код": "ПТБ", "розділ": "2.3", "назва": "Обов'язки допускача перед початком робіт",
     "текст": "Допускач зобов'язаний перевірити виконання технічних заходів (відключення, заземлення, "
              "огородження, вивішування плакатів безпеки), провести цільовий інструктаж бригади та "
              "зробити запис у оперативному журналі про допуск бригади до роботи.",
     "теги": ["допускач", "інструктаж", "допуск"]},
    {"код": "ПТБ", "розділ": "3.5", "назва": "Мінімальний склад бригади",
     "текст": "Для робіт в діючих електроустановках напругою понад 1000 В мінімальний склад бригади — "
              "не менше 2 осіб: виробник робіт (спостерігач) та не менше одного члена бригади. При роботах "
              "під напругою (ПУН) склад бригади визначається окремою технологічною картою.",
     "теги": ["бригада", "склад", "ПУН"]},
    {"код": "ПТБ", "розділ": "4.2", "назва": "Засоби індивідуального захисту (ЗІЗ)",
     "текст": "Перед початком робіт бригада зобов'язана перевірити справність та термін дії засобів захисту: "
              "діелектричні рукавички (перевірка кожні 6 місяців), діелектричний килимок, ізолювальна штанга, "
              "покажчик напруги. Використання ЗІЗ з простроченим терміном випробувань категорично забороняється.",
     "теги": ["ЗІЗ", "рукавички", "перевірка"]},
    {"код": "ПТБ", "розділ": "5.1", "назва": "Порядок закриття наряду-допуску",
     "текст": "Наряд-допуск закривається після повного завершення робіт, зняття тимчасових огороджень і "
              "плакатів, виведення бригади з робочого місця. Закриття оформлюється підписом відповідального "
              "керівника робіт та фіксується допускачем в оперативному журналі із зазначенням часу закриття.",
     "теги": ["закриття наряду", "оперативний журнал"]},
    {"код": "ПТБ", "розділ": "6.2", "назва": "Дії при виявленні потерпілого від електроструму",
     "текст": "Перша дія — негайно знеструмити ділянку або звільнити потерпілого від дії струму, "
              "використовуючи ізолювальні засоби (суху дерев'яну палицю, одяг). Забороняється торкатися "
              "потерпілого голими руками, доки не знято напругу.",
     "теги": ["домедична допомога", "ураження струмом", "безпека"]},
]
NORMATIVE_CODES = sorted(set(d["код"] for d in NORMATIVE_LIBRARY))

incidents.init()
shared_store.sync()
# обраний об'єкт має посилатися на спільний список
st.session_state.selected_object = next(
    (o for o in st.session_state.objects if o["name"] == st.session_state.selected_object["name"]),
    st.session_state.objects[0],
)

# ==========================================
# ГОЛОВНЕ МЕНЮ
# ==========================================
TAB_DEFINITIONS = {
    "dispatcher_tabs": [
        ("🏠 Головна", "home"), ("📟 Табло", "board"), ("🚑 Аварії", "incidents"),
        ("🗺️ Диспетчер мапи", "map"),
        ("📦 Ресурси (Склад)", "assets"),
        ("📨 Заявки клієнтів", "requests"),
        ("🚨 Сповіщення", "notifications"),
        ("🦺 Охорона праці", "safety"),
        ("📄 Диспетчерська документація", "documents"),
        ("🎓 Навчання та Тестування", "lms"),
        ("⚡ Укренерго / ГПВ", "ukrenergo"),
        ("📱 Мобільний клієнт", "mobile"),
        ("🏛️ Структура компанії", "structure"), ("📊 Аналітика та KPI", "analytics"),
        ("🧠 Інтелектуальна діагностика", "diagnostics"),
        ("⚖️ Енергобаланс", "energy_balance"),
        ("📋 Журнал подій", "log"), ("📅 Планування ТО", "schedule"),
    ],
    "admin_tabs": [
        ("🏠 Головна", "home"), ("📟 Табло", "board"), ("🚑 Аварії", "incidents"),
        ("🗺️ Диспетчер мапи", "map"),
        ("📐 GIS Editor", "gis_editor"),
        ("📦 Ресурси (Склад)", "assets"),
        ("📨 Заявки клієнтів", "requests"),
        ("🚨 Сповіщення", "notifications"),
        ("🦺 Охорона праці", "safety"),
        ("📄 Диспетчерська документація", "documents"),
        ("🎓 Навчання та Тестування", "lms"),
        ("⚡ Укренерго / ГПВ", "ukrenergo"),
        ("📱 Мобільний клієнт", "mobile"),
        ("🏛️ Структура компанії", "structure"), ("📊 Аналітика та KPI", "analytics"),
        ("🧠 Інтелектуальна діагностика", "diagnostics"),
        ("⚖️ Енергобаланс", "energy_balance"),
        ("📋 Журнал подій", "log"), ("📅 Планування ТО", "schedule"),
        ("💰 CRM та Білінг", "crm"),
        ("💾 Data Центр", "data"), ("👥 Управління доступом", "users"),
    ],
    "crm_tabs": [
        ("🏠 Головна", "home"),
        ("📨 Заявки клієнтів", "requests"),
        ("💰 CRM та Білінг", "crm"),
        ("⚖️ Енергобаланс", "energy_balance"),
        ("⚡ Укренерго / ГПВ", "ukrenergo"),
    ],
    "brigade_tabs": [
        ("🚑 Аварії", "incidents"),
        ("🏠 Головна", "home"),
        ("📨 Заявки клієнтів", "requests"),
        ("🚨 Сповіщення", "notifications"),
        ("🦺 Охорона праці", "safety"),
        ("📄 Диспетчерська документація", "documents"),
        ("🎓 Навчання та Тестування", "lms"),
        ("📱 Мобільний клієнт", "mobile"),
    ],
}
ROLE_TO_TAB_SET = {
    "dispatcher": "dispatcher_tabs",
    "admin":      "admin_tabs",
    "brigade":    "brigade_tabs",
    "crm":        "crm_tabs",
}
active_tabs = TAB_DEFINITIONS[ROLE_TO_TAB_SET.get(user_role, "brigade_tabs")]
tab_labels = [t[0] for t in active_tabs]
tab_keys   = [t[1] for t in active_tabs]
rendered_tabs = st.tabs(tab_labels)
tab_map = dict(zip(tab_keys, rendered_tabs))

# ==========================================
# ДОПОМІЖНІ ФУНКЦІЇ ДЛЯ FOLIUM ГІС
# (усі користувацькі значення екрануються: tooltip/popup у Leaflet рендеряться як HTML)
# ==========================================
def get_marker_color(status):
    if "АВАРІЯ" in status:        return "red"
    if "Попередження" in status:  return "orange"
    return "green"

def get_marker_icon(obj_type):
    return {"Підстанція": "bolt", "Опора": "map-pin", "Центр клієнтів": "users"}.get(obj_type, "info")

def build_popup_html(obj):
    status = obj.get("status", "Нормальна")
    color_map = {"АВАРІЯ": "#ef4444", "Попередження": "#f59e0b", "Нормальна": "#10b981"}
    badge_color = next((v for k, v in color_map.items() if k in status), "#10b981")
    return f"""
    <div style="font-family:sans-serif;min-width:230px;padding:4px 2px">
      <b style="font-size:14px">{esc(str(obj['name']))}</b>
      <span style="float:right;background:{badge_color};color:#fff;border-radius:4px;
                   padding:1px 7px;font-size:11px">{esc(str(status))}</span>
      <hr style="margin:6px 0">
      <table style="width:100%;font-size:12px;border-collapse:collapse">
        <tr><td style="color:#666;padding:2px 0">Тип:</td><td><b>{esc(str(obj.get('type','—')))}</b></td></tr>
        <tr><td style="color:#666;padding:2px 0">Критичність:</td><td><b>{esc(str(obj.get('criticality','—')))}</b></td></tr>
        <tr><td style="color:#666;padding:2px 0">СО:</td><td>{esc(str(obj.get('subdivision','—')))}</td></tr>
        <tr><td style="color:#666;padding:2px 0;vertical-align:top">Опис:</td>
            <td style="color:#333">{esc(str(obj.get('desc','—')))}</td></tr>
        <tr><td style="color:#666;padding:2px 0">Координати:</td>
            <td>{obj.get('latitude',0):.4f}° N, {obj.get('longitude',0):.4f}° E</td></tr>
      </table>
    </div>"""

# Тайли без API-ключа. Раніше "CartoDB dark_matter" у folium >= 0.20 вимагає ключ (карта лишалась порожньою),
# тому беремо стандартні OpenStreetMap і затемнюємо їх CSS-фільтром (темна тема диспетчерської).
MAP_TILES_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
MAP_TILES_ATTR = "&copy; OpenStreetMap contributors"

def _new_dark_map(location, zoom):
    return folium.Map(location=location, zoom_start=zoom, control_scale=True,
                      tiles=MAP_TILES_URL, attr=MAP_TILES_ATTR)

def _finish_map(m):
    """Затемнює тайли та примусово перераховує розмір карти.
    У прихованій вкладці контейнер має нульовий розмір — без invalidateSize карта сіра/обрізана."""
    css = (".leaflet-container{background:#1b1f27;}"
           ".leaflet-tile-pane{filter:invert(1) hue-rotate(180deg) brightness(.92) contrast(.88);}")
    m.get_root().header.add_child(folium.Element(f"<style>{css}</style>"))
    js = ("(function(){function fix(){try{for(var k in window){var v=window[k];"
          "if(v&&window.L&&v instanceof window.L.Map){v.invalidateSize();}}}catch(e){}}"
          "window.addEventListener('load',function(){setTimeout(fix,150);setTimeout(fix,600);"
          "if(window.ResizeObserver){new ResizeObserver(fix).observe(document.body);}});})();")
    m.get_root().script.add_child(folium.Element(js))
    return m

def build_folium_map(objects, active_layers):
    fmap = _new_dark_map([49.0, 28.4], 8)
    if "Зони СО" in active_layers:
        SO_ZONES = [
            {"name": "СО «Вінницькі міські ЕМ»", "color": "#38bdf8",
             "coords": [[49.28,28.35],[49.28,28.58],[49.18,28.58],[49.18,28.35]]},
            {"name": "СО «Жмеринські ЕМ» (вкл. Шаргород)", "color": "#a855f7",
             "coords": [[48.85,27.75],[48.85,28.25],[48.60,28.25],[48.60,27.75]]},
            {"name": "СО «Хмільницькі ЕМ»", "color": "#f59e0b",
             "coords": [[49.60,28.35],[49.60,28.75],[49.35,28.75],[49.35,28.35]]},
            {"name": "СО «Гайсинські ЕМ»", "color": "#10b981",
             "coords": [[48.95,29.25],[48.95,29.75],[48.65,29.75],[48.65,29.25]]},
        ]
        zone_group = folium.FeatureGroup(name="🗺️ Зони обслуговування СО", show=True)
        for zone in SO_ZONES:
            folium.Polygon(locations=zone["coords"], color=zone["color"], fill=True,
                           fill_color=zone["color"], fill_opacity=0.10, weight=2,
                           dash_array="8 4", tooltip=folium.Tooltip(zone["name"], sticky=True),
                           popup=folium.Popup(f"<b>{zone['name']}</b>", max_width=200)).add_to(zone_group)
        zone_group.add_to(fmap)
    if "ЛЕП" in active_layers:
        lep_group = folium.FeatureGroup(name="⚡ Лінії ЛЕП", show=True)
        LEP_LINES = [
            {"coords":[[49.2331,28.4682],[49.2425,28.4810]],"color":"#facc15","weight":4,"dash":None,"label":"ЛЕП 110 кВ: ТП-12 → ТП-28"},
            {"coords":[[49.2425,28.4810],[49.2210,28.4422]],"color":"#fb923c","weight":3,"dash":"6 3","label":"ЛЕП 35 кВ: ТП-28 → ТП-245 (АВАРІЯ)"},
            {"coords":[[48.7364,28.0822],[48.7390,28.0805]],"color":"#4ade80","weight":2,"dash":"3 3","label":"КЛ 10 кВ: ТП-Шаргород-100 → ЦОК"},
            {"coords":[[49.2331,28.4682],[49.4410,28.5122]],"color":"#facc15","weight":4,"dash":None,"label":"ЛЕП 110 кВ: Вінниця → Калинів"},
            {"coords":[[49.2331,28.4682],[48.7364,28.0822]],"color":"#fb923c","weight":2,"dash":"8 4","label":"ЛЕП 35 кВ: Вінниця → Шаргород"},
        ]
        for lep in LEP_LINES:
            folium.PolyLine(locations=lep["coords"], color=lep["color"], weight=lep["weight"],
                            dash_array=lep.get("dash"), tooltip=folium.Tooltip(lep["label"], sticky=True),
                            opacity=0.85).add_to(lep_group)
        lep_group.add_to(fmap)
    if "Об'єкти" in active_layers:
        obj_group = folium.FeatureGroup(name="📍 Об'єкти мережі", show=True)
        for obj in objects:
            lat, lon = obj.get("latitude"), obj.get("longitude")
            if lat is None or lon is None:
                continue
            color = get_marker_color(obj.get("status","Нормальна"))
            icon  = get_marker_icon(obj.get("type",""))
            if "АВАРІЯ" in obj.get("status",""):
                folium.CircleMarker(location=[lat,lon], radius=18, color="#ef4444",
                                    fill=True, fill_color="#ef4444", fill_opacity=0.20, weight=2).add_to(obj_group)
            folium.Marker(location=[lat,lon],
                          tooltip=folium.Tooltip(f"<b>{esc(str(obj['name']))}</b><br>{esc(str(obj.get('type','')))}<br>Статус: {esc(str(obj.get('status','')))}", sticky=True),
                          popup=folium.Popup(build_popup_html(obj), max_width=300),
                          icon=folium.Icon(color=color, icon=icon, prefix="fa")).add_to(obj_group)
        obj_group.add_to(fmap)
    if "Небезпечні зони" in active_layers:
        zone_lock_group = folium.FeatureGroup(name="🔒 Небезпечні зони (LOTO)", show=True)
        for zone in st.session_state.get("danger_zones", []):
            if zone.get("Статус") != "Активна":
                continue
            zlat, zlon = zone.get("latitude"), zone.get("longitude")
            if zlat is None or zlon is None:
                continue
            zone_popup = f"""
            <div style="font-family:sans-serif;min-width:220px;padding:4px">
              <b style="color:#dc2626">🔒 ЗАБЛОКОВАНО (LOTO)</b><br>
              <b>{esc(str(zone.get("Об'єкт")))}</b><hr style="margin:6px 0">
              <table style="width:100%;font-size:12px">
                <tr><td style="color:#666">Бригада:</td><td><b>{esc(str(zone.get('Бригада')))}</b></td></tr>
                <tr><td style="color:#666">Причина:</td><td>{esc(str(zone.get('Причина')))}</td></tr>
                <tr><td style="color:#666">Початок:</td><td>{esc(str(zone.get('Початок')))}</td></tr>
              </table>
              <p style="color:#dc2626;font-weight:bold;margin-top:6px;">НЕ ПОДАВАТИ НАПРУГУ</p>
            </div>"""
            folium.Circle(
                location=[zlat, zlon], radius=180, color="#dc2626", weight=3,
                dash_array="8 5", fill=True, fill_color="#dc2626", fill_opacity=0.22,
                tooltip=folium.Tooltip(f"🔒 ЗАБЛОКОВАНО: {esc(str(zone.get('Бригада')))}", sticky=True),
                popup=folium.Popup(zone_popup, max_width=260),
            ).add_to(zone_lock_group)
        zone_lock_group.add_to(fmap)
    if "Аварійна броня" in active_layers:
        shield_group = folium.FeatureGroup(name="🏥 Аварійна броня (не відключати)", show=True)
        for fac in st.session_state.get("protected_facilities", []):
            flat, flon = fac.get("latitude"), fac.get("longitude")
            if flat is None or flon is None:
                continue
            fac_popup = f"""
            <div style="font-family:sans-serif;min-width:230px;padding:4px">
              <b style="color:#2563eb">🏥 АВАРІЙНА БРОНЯ</b><br>
              <b>{esc(str(fac['name']))}</b><hr style="margin:6px 0">
              <table style="width:100%;font-size:12px">
                <tr><td style="color:#666">Категорія:</td><td>{esc(str(fac['category']))}</td></tr>
                <tr><td style="color:#666">Адреса:</td><td>{esc(str(fac['address']))}</td></tr>
                <tr><td style="color:#666">Контакт:</td><td>{esc(str(fac['contact']))}</td></tr>
              </table>
              <p style="color:#2563eb;font-weight:bold;margin-top:6px;">НЕ ВКЛЮЧАТИ ДО ГРАФІКІВ ВІДКЛЮЧЕНЬ</p>
            </div>"""
            folium.Marker(
                location=[flat, flon],
                tooltip=folium.Tooltip(f"🏥 {esc(str(fac['name']))} — аварійна броня", sticky=True),
                popup=folium.Popup(fac_popup, max_width=280),
                icon=folium.Icon(color="blue", icon="plus", prefix="fa"),
            ).add_to(shield_group)
        shield_group.add_to(fmap)
    legend_html = """
    <div style="position:fixed;bottom:30px;left:30px;z-index:9999;background:#1e293b;color:#f1f5f9;
                padding:12px 16px;border-radius:8px;font-size:12px;border:1px solid #334155;
                box-shadow:0 2px 8px rgba(0,0,0,.5)">
      <b style="font-size:13px">Легенда</b><br>
      <span style="color:#ef4444">●</span> Аварія &nbsp;
      <span style="color:#f97316">●</span> Попередження &nbsp;
      <span style="color:#22c55e">●</span> Норма<br>
      <span style="color:#facc15">━━</span> ЛЕП 110 кВ &nbsp;
      <span style="color:#fb923c">╌╌</span> ЛЕП 35 кВ &nbsp;
      <span style="color:#4ade80">╌╌</span> КЛ 10 кВ<br>
      <span style="color:#dc2626">◌</span> Небезпечна зона (LOTO) — заборонено подавати напругу<br>
      <span style="color:#2563eb">✚</span> Аварійна броня — не відключати за жодних обставин
    </div>"""
    fmap.get_root().html.add_child(folium.Element(legend_html))
    folium.LayerControl(collapsed=False).add_to(fmap)
    return _finish_map(fmap)

# ==========================================
# 🧠 ІНТЕЛЕКТУАЛЬНА ДІАГНОСТИКА — НОРМИ ГОСТ ТА ДОПОМІЖНІ ФУНКЦІЇ
# ==========================================
GOST_NOMINAL_VOLTAGES = {"220 В (фазна)": 220, "380 В (лінійна)": 380}
GOST_NORMAL_PCT = 0.05   # ±5% — нормально допустиме відхилення (ГОСТ 13109-97 / ДСТУ EN 50160)
GOST_LIMIT_PCT = 0.10    # ±10% — гранично допустиме відхилення

def generate_demo_voltage_log(nominal=220, hours=24, seed=7):
    """Генерує демонстраційний журнал вимірювань напруги з навмисно вбудованими
    епізодами пере- та недонапруги для перевірки роботи детектора аномалій."""
    rng = np.random.default_rng(seed)
    points = hours * 12  # крок 5 хв
    timestamps = pd.date_range(
        end=datetime.datetime.now().replace(second=0, microsecond=0),
        periods=points, freq="5min"
    )
    values = nominal + rng.normal(0, nominal * 0.015, size=points)
    if points > 70:
        values[40:58] += nominal * 0.13   # епізод перенапруги
        values[150:172] -= nominal * 0.14  # епізод недонапруги (просадка)
    return pd.DataFrame({"Час": timestamps, "Напруга (В)": np.round(values, 1)})


if "home" in tab_map:
    with tab_map["home"]:
        st.markdown("""
        <div style="background:linear-gradient(135deg,#0f172a 0%,#1e3a5f 60%,#0f172a 100%);
                    border-radius:16px;padding:3rem 2.5rem 2.5rem;margin-bottom:2rem;
                    border:1px solid #1e3a5f;position:relative;overflow:hidden;">
            <div style="position:absolute;top:-40px;right:-40px;font-size:220px;opacity:0.04;line-height:1;">⚡</div>
            <div style="display:flex;align-items:center;gap:1rem;margin-bottom:0.8rem;">
                <span style="font-size:2.8rem;">⚡</span>
                <div>
                    <div style="color:#93c5fd;font-size:0.85rem;letter-spacing:3px;text-transform:uppercase;font-weight:600;">
                        АТ «ВІННИЦЯОБЛЕНЕРГО»
                    </div>
                    <h1 style="color:#f1f5f9;margin:0;font-size:2.1rem;line-height:1.2;">ГІС Диспетчерська Система</h1>
                    <div style="color:#60a5fa;font-size:1.1rem;margin-top:4px;">
                        Регіональних Електромереж&nbsp;&nbsp;
                        <span style="background:#1d4ed8;color:#fff;border-radius:6px;padding:2px 10px;font-size:0.8rem;vertical-align:middle;">v6.0</span>
                    </div>
                </div>
            </div>
            <p style="color:#94a3b8;font-size:1rem;max-width:700px;margin:1rem 0 0 0;line-height:1.7;">
                Єдина цифрова платформа оперативного управління, моніторингу, технічного обслуговування
                та комерційного обліку електричних мереж Вінницької області.
            </p>
        </div>
        """, unsafe_allow_html=True)

        s1, s2, s3, s4, s5, s6 = st.columns(6)
        def stat_card(col, icon, value, label, color="#38bdf8"):
            col.markdown(f"""
            <div style="background:#1e293b;border-radius:10px;padding:1rem 0.8rem;text-align:center;border:1px solid #334155;">
                <div style="font-size:1.6rem;">{icon}</div>
                <div style="color:{color};font-size:1.5rem;font-weight:700;line-height:1.2;">{value}</div>
                <div style="color:#64748b;font-size:0.75rem;margin-top:3px;">{label}</div>
            </div>""", unsafe_allow_html=True)
        n_so = len(st.session_state.org_structure)
        n_districts = sum(len(v["дільниці"]) for v in st.session_state.org_structure.values())
        n_accidents = sum("АВАРІЯ" in o.get("status", "") for o in st.session_state.objects)
        stat_card(s1,"🏭",str(n_so),"Структурних одиниць")
        stat_card(s2,"🔌",str(n_districts),"Дільниць обслуговування")
        stat_card(s3,"⚡","148.5 МВт","Потужність мережі","#a78bfa")
        total_consumers = sum(d["consumers_total"] for d in CRM_DISTRICTS)
        stat_card(s4,"👥",f"{total_consumers:,}".replace(",","ʼ"),"Споживачів (CRM)","#34d399")
        total_debt = sum(d["debt_uah"] for d in CRM_DISTRICTS)
        stat_card(s5,"💸",f"{total_debt/1_000_000:.1f} млн","Загальний борг, грн","#fb923c")
        stat_card(s6,"🚨",str(n_accidents),"Активних аварій","#f87171")

        st.markdown("<div style='margin-top:2rem'></div>", unsafe_allow_html=True)
        col_feat, col_tech = st.columns([1.1, 0.9])
        with col_feat:
            st.markdown("### 🧩 Функціональні модулі системи")
            modules = [
                ("🗺️","Диспетчер ГІС-мапи","Інтерактивна Folium-карта з шарами ЛЕП, зонами СО та кольоровими маркерами аварій."),
                ("📐","GIS Editor","Додавання нових об'єктів мережі (опор, ТП) прямо на мапі кліком, без звернення до ІТ-відділу."),
                ("🔌","Графік відключень (ГПВ)","Управління черговими графіками погодинних відключень за рівнями обмежень Укренерго, пошук черги за адресою, журнал виконання."),
                ("📱","Мобільний клієнт бригади","Цифровий наряд-допуск для виїзних бригад: чек-лист безпеки, звіт про виконану роботу."),
                ("📄","Диспетчерська документація","Електронний архів нарядів-допусків з погодженням та ЕЦП, бібліотека ПУЕ/ПТЕ/ПТБ з пошуком."),
                ("🌡️","SmartGrid AI — Аналітика","Симуляція навантаження залежно від температури (-20°C…+40°C), детекція аномалій напруги, Threshold Alerts."),
                ("💰","CRM та Білінг","Дашборд оплат, теплова карта боргів по дільницях, калькулятор тарифних зон (2/3-зонний лічильник)."),
                ("📋","Журнал подій","Повний аудит-лог з фільтрацією за типом події, критичністю та об'єктом."),
                ("📅","Планування ТО","Графік регламентного технічного обслуговування."),
                ("👥","Управління доступом","Рольова модель (Адмін / Диспетчер / Монтер / CRM). Тільки для адміністраторів."),
            ]
            for icon, title, desc in modules:
                with st.container(border=True):
                    st.markdown(f"**{icon} {title}**")
                    st.caption(desc)

        with col_tech:
            st.markdown("### 🛠️ Технічний стек")
            st.markdown("""
            <div style="background:#1e293b;border-radius:12px;padding:1.2rem 1.4rem;border:1px solid #334155;font-size:0.88rem;line-height:2;">
                <table style="width:100%;border-collapse:collapse;color:#cbd5e1;">
                    <tr><td style="color:#60a5fa;width:38%;padding:4px 0;">🐍 Мова</td><td>Python 3.11+</td></tr>
                    <tr><td style="color:#60a5fa;padding:4px 0;">🖥️ Фреймворк</td><td>Streamlit ≥ 1.37</td></tr>
                    <tr><td style="color:#60a5fa;padding:4px 0;">🗺️ Картографія</td><td>Folium + streamlit-folium</td></tr>
                    <tr><td style="color:#60a5fa;padding:4px 0;">🌡️ SmartGrid AI</td><td>Температурна модель + Anomaly Detection</td></tr>
                    <tr><td style="color:#60a5fa;padding:4px 0;">💰 CRM / Білінг</td><td>Теплова карта боргів, тарифний калькулятор</td></tr>
                    <tr><td style="color:#60a5fa;padding:4px 0;">📊 Аналітика</td><td>Pandas ≥ 2.1 + Matplotlib + Jinja2</td></tr>
                    <tr><td style="color:#60a5fa;padding:4px 0;">📦 Версія</td><td>v6.0 — травень 2026</td></tr>
                </table>
            </div>
            """, unsafe_allow_html=True)

            st.markdown("<div style='margin-top:1.2rem'></div>", unsafe_allow_html=True)
            st.markdown("### 🗂️ Охоплення мережі")
            coverage = {k: len(v["дільниці"]) for k, v in st.session_state.org_structure.items()}
            fig_h, ax_h = plt.subplots(figsize=(5, 3.2))
            fig_h.patch.set_facecolor("#1e293b")
            ax_h.set_facecolor("#1e293b")
            bars = ax_h.barh([k.replace("СО «","").replace("»","") for k in coverage.keys()],
                             list(coverage.values()), color="#3b82f6", height=0.55)
            ax_h.bar_label(bars, fmt="%d дільн.", color="#93c5fd", fontsize=8, padding=3)
            ax_h.tick_params(colors="#94a3b8", labelsize=8)
            ax_h.spines[:].set_color("#334155")
            ax_h.set_xlabel("Кількість дільниць", color="#64748b", fontsize=8)
            ax_h.set_xlim(0, 7)
            plt.tight_layout()
            st.pyplot(fig_h)
            plt.close(fig_h)

        st.markdown("""
        <div style="background:#0f172a;border:1px solid #1e3a5f;border-radius:10px;
                    padding:1rem 1.5rem;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.5rem;margin-top:1.5rem;">
            <span style="color:#475569;font-size:0.8rem;">© 2026 АТ «Вінницяобленерго» — ГІС ДС v6.0</span>
            <span style="color:#475569;font-size:0.8rem;">🔒 Конфіденційна інформація. Доступ суворо за ролями.</span>
            <span style="color:#475569;font-size:0.8rem;">ІТ-відділ: it@voe.com.ua</span>
        </div>
        """, unsafe_allow_html=True)
        home.render(current_user, user_role, list(NOTIFY_PRIORITIES)[0], NOTIFY_CHANNELS[0])

# ==========================================
# ВКЛАДКА: ДИСПЕТЧЕР МАПИ
# ==========================================
if "map" in tab_map:
    with tab_map["map"]:
        st.title("🗺️ Оперативний диспетчерський пульт ГІС")
        if not FOLIUM_AVAILABLE:
            st.warning("⚠️ Бібліотеки `folium` та `streamlit-folium` не встановлені. Виконайте: `pip install folium streamlit-folium`")
        col_map, col_side = st.columns([2.3, 1])
        with col_map:
            st.markdown("##### 🛠️ Активні шари карти:")
            layer_cols = st.columns(5)
            show_objects = layer_cols[0].checkbox("📍 Об'єкти мережі", value=True)
            show_lep     = layer_cols[1].checkbox("⚡ Лінії ЛЕП",      value=True)
            show_zones   = layer_cols[2].checkbox("🗺️ Зони СО",        value=False)
            show_loto    = layer_cols[3].checkbox("🔒 Небезпечні зони (LOTO)", value=True)
            show_shield  = layer_cols[4].checkbox("🏥 Аварійна броня", value=True)
            active_layers = []
            if show_objects: active_layers.append("Об'єкти")
            if show_lep:     active_layers.append("ЛЕП")
            if show_zones:   active_layers.append("Зони СО")
            if show_loto:    active_layers.append("Небезпечні зони")
            if show_shield:  active_layers.append("Аварійна броня")
            obj_names = [o["name"] for o in st.session_state.objects]
            # значення селектбокса живе в session_state (key), тому клік по мапі змінює його лише для НОВОГО кліка
            if obj_names and st.session_state.get("map_obj_select") not in obj_names:
                _cur = (st.session_state.get("selected_object") or {}).get("name")
                st.session_state.map_obj_select = _cur if _cur in obj_names else obj_names[0]
            if FOLIUM_AVAILABLE:
                fmap = build_folium_map(st.session_state.objects, active_layers)
                map_result = st_folium(fmap, use_container_width=True, height=520,
                                       returned_objects=["last_object_clicked"], key="dispatcher_map")
                clk = (map_result or {}).get("last_object_clicked")
                if clk and clk.get("lat") is not None and st.session_state.objects:
                    click_sig = (round(clk["lat"], 6), round(clk["lng"], 6))
                    if click_sig != st.session_state.get("map_click_sig"):  # ігноруємо «застарілий» клік після rerun
                        st.session_state.map_click_sig = click_sig
                        def _d2(o):
                            return (o["latitude"] - clk["lat"]) ** 2 + (o["longitude"] - clk["lng"]) ** 2
                        nearest = min(st.session_state.objects, key=_d2)
                        if _d2(nearest) < 1e-6:
                            st.session_state.map_obj_select = nearest["name"]
            else:
                map_df = pd.DataFrame(st.session_state.objects)
                st.map(map_df, latitude="latitude", longitude="longitude", size=40)
            st.markdown("##### 🔍 Вибір об'єкта для телеметрії:")
            selected_name = st.selectbox("Оберіть вузол:", obj_names, key="map_obj_select")
            for o in st.session_state.objects:
                if o["name"] == selected_name:
                    st.session_state.selected_object = o
        with col_side:
            obj = st.session_state.selected_object
            st.subheader("ℹ️ Телеметрія та Управління")
            st.markdown(f"### {obj.get('name', 'Невідомий об\'єкт')}")
            status = obj.get('status','Нормальна')
            if "АВАРІЯ" in status:          st.error(f"Статус: {status}")
            elif "Попередження" in status:  st.warning(f"Статус: {status}")
            else:                           st.success(f"Статус: {status}")
            criticality = obj.get('criticality','Середня')
            st.markdown(f"**Підпорядкування:** `{obj.get('subdivision','Центральний апарат')}`")
            st.markdown(f"**Важливість вузла:** `{criticality}`")
            st.markdown(f"**Координати:** `{obj.get('latitude',0.0):.4f}° N, {obj.get('longitude',0.0):.4f}° E`")
            st.markdown(f"**Технічні параметри:** {obj.get('desc','Немає опису')}")
            if "АВАРІЯ" in status:
                st.markdown("**📦 Забезпеченість складу для ліквідації аварії:**")
                render_stock_warnings(check_stock_warnings_for_object(obj))

            active_zone = get_active_danger_zone(obj.get("name"))
            if active_zone:
                st.error(
                    f"🔒 **ЗАБЛОКОВАНО (LOTO):** на об'єкті ведуться роботи — "
                    f"**{active_zone['Бригада']}** ({active_zone['Причина']}), з {active_zone['Початок']}. "
                    f"Подача напруги заборонена до зняття блокування на вкладці «🦺 Охорона праці»."
                )

            st.divider()
            st.markdown("🎛️ **Команди дистанційного керування:**")
            if st.button("⚡ Вимкнути фідер (SCADA)", use_container_width=True, disabled=bool(active_zone)):
                st.toast(f"🚨 Сигнал оперативної комутації надіслано на {obj.get('name')}!")
                st.session_state.log_data.insert(0, {
                    "Час": datetime.datetime.now().strftime("%d.%m %H:%M"), "Тип": "Ремонт",
                    "Об'єкт": obj.get('name'),
                    "Опис": f"Дистанційне оперативне керування. Оператор: {current_user['display_name']}",
                    "Критичність": "Висока"
                })
            if active_zone:
                st.caption("🔒 Кнопку дистанційного керування заблоковано системою LOTO, доки на об'єкті триває наряд-допуск.")
            if st.button("📲 Передати наряд черговому майстру дільниці", use_container_width=True):
                st.toast("📡 Дані надіслано в базу відповідної структурної одиниці ЕМ!")
            permit_text = (
                f"НАРЯД-ДОПУСК №{obj.get('name','ТП')}-2026\n"
                f"Об'єкт: {obj.get('name')} ({obj.get('type')})\n"
                f"Підрозділ: {obj.get('subdivision')}\nКритичність: {criticality}\n"
                f"Координати: {obj.get('latitude')}, {obj.get('longitude')}\n"
                f"Опис: {obj.get('desc')}\nВидав: {current_user['display_name']}\n"
                f"Згенеровано системою Вінницяобленерго."
            )
            st.download_button(label="📄 Завантажити Наряд-Допуск (.txt)",
                               data=permit_text, file_name=f"permit_{obj.get('name','TP')}.txt",
                               mime="text/plain", use_container_width=True)
            st.caption("ℹ️ Повноцінне оформлення, погодження та архівація нарядів-допусків — на вкладці «📄 Диспетчерська документація».")

# ==========================================
# 📐 ВКЛАДКА: GIS EDITOR (тільки Адмін)
# ==========================================
if "gis_editor" in tab_map:
    with tab_map["gis_editor"]:
        st.title("📐 Кабінет адміністратора ГІС — GIS Editor")
        st.markdown("""
        Раніше координати об'єктів мережі були жорстко «зашиті» в код застосунку — щоб додати
        нову опору чи ТП, потрібно було звертатись до розробника. Тепер диспетчер/адміністратор
        може **клікнути прямо на мапі**, і система сама підставить координати в форму створення
        нового об'єкта.
        """)
        st.info(
            "ℹ️ **Як це працює:** повноцінне контекстне меню по правому кліку браузери в iframe-картах "
            "(Folium/Leaflet у Streamlit) надійно не відкривають — тому тут використано рівноцінний і "
            "надійніший робочий процес **«клік → форма»**: клікніть по мапі в потрібній точці, "
            "координати автоматично підхоплюються нижче, і ви одразу заповнюєте картку нового об'єкта."
        )

        if st.session_state.gis_last_stock_check is not None:
            _check = st.session_state.gis_last_stock_check
            st.markdown(f"**📦 Перевірка складу для об'єкта «{_check['object_name']}»:**")
            render_stock_warnings(_check["warnings"], context_label=_check["object_name"])
            st.session_state.gis_last_stock_check = None

        if not FOLIUM_AVAILABLE:
            st.warning("⚠️ Бібліотеки `folium` та `streamlit-folium` не встановлені. Виконайте: `pip install folium streamlit-folium`")
        else:
            col_editor_map, col_editor_form = st.columns([1.6, 1])

            with col_editor_map:
                st.markdown("##### 🖱️ Клікніть на мапі, щоб обрати місце нового об'єкта")
                editor_map = build_folium_map(st.session_state.objects, ["Об'єкти", "ЛЕП", "Зони СО"])
                _pp = st.session_state.gis_pending_point
                if _pp:
                    folium.Marker([_pp["lat"], _pp["lon"]], tooltip="Нова точка",
                                  icon=folium.Icon(color="purple", icon="plus", prefix="fa")).add_to(editor_map)
                editor_result = st_folium(
                    editor_map, use_container_width=True, height=520,
                    returned_objects=["last_clicked"], key="gis_editor_map"
                )
                clicked = (editor_result or {}).get("last_clicked")
                if clicked and clicked.get("lat") is not None:
                    # st_folium повертає останній клік і після наступних rerun — обробляємо кожен клік один раз,
                    # інакше «Скинути точку» та додавання об'єкта миттєво скасовувались би старим кліком
                    gis_sig = (round(clicked["lat"], 6), round(clicked["lng"], 6))
                    if gis_sig != st.session_state.get("gis_click_sig"):
                        st.session_state.gis_click_sig = gis_sig
                        st.session_state.gis_pending_point = {
                            "lat": round(clicked["lat"], 5),
                            "lon": round(clicked["lng"], 5),
                        }
                        st.rerun()

                if st.session_state.gis_pending_point:
                    pt = st.session_state.gis_pending_point
                    st.success(f"📍 Обрано точку: **{pt['lat']:.5f}° N, {pt['lon']:.5f}° E** — заповніть картку праворуч.")
                else:
                    st.caption("Точку ще не обрано — клікніть будь-де на карті вище.")

            with col_editor_form:
                st.markdown("##### ➕ Створити новий об'єкт")
                pt = st.session_state.gis_pending_point
                with st.form("gis_new_object_form", clear_on_submit=False):
                    new_lat = st.number_input(
                        "Широта (N):", value=float(pt["lat"]) if pt else 49.2331,
                        format="%.5f", step=0.0001
                    )
                    new_lon = st.number_input(
                        "Довгота (E):", value=float(pt["lon"]) if pt else 28.4682,
                        format="%.5f", step=0.0001
                    )
                    new_type = st.selectbox("Тип об'єкта:", GIS_OBJECT_TYPES)
                    new_name = st.text_input(
                        "Назва об'єкта:",
                        placeholder="напр. Оп. №57 або ТП-301",
                    )
                    new_status = st.selectbox("Поточний статус:", GIS_STATUS_OPTIONS)
                    new_criticality = st.selectbox("Критичність вузла:", GIS_CRITICALITY_OPTIONS, index=1)
                    new_subdivision = st.selectbox(
                        "Підпорядкування (СО):", list(st.session_state.org_structure.keys())
                    )
                    new_desc = st.text_area("Опис / технічні параметри:", height=90,
                                             placeholder="напр. ВН-10 кВ, встановлено 2026 р.")
                    col_submit, col_clear = st.columns(2)
                    submitted_new_obj = col_submit.form_submit_button(
                        "✅ Додати об'єкт на мапу", type="primary", use_container_width=True
                    )
                    cleared_point = col_clear.form_submit_button(
                        "🗑️ Скинути обрану точку", use_container_width=True
                    )

                if cleared_point:
                    st.session_state.gis_pending_point = None
                    st.rerun()

                if submitted_new_obj:
                    if not new_name.strip():
                        st.error("❌ Вкажіть назву об'єкта.")
                    elif any(o["name"].strip().lower() == new_name.strip().lower() for o in st.session_state.objects):
                        st.error("❌ Об'єкт з такою назвою вже існує. Оберіть іншу назву.")
                    else:
                        new_object = {
                            "name": new_name.strip(),
                            "type": new_type,
                            "status": new_status,
                            "desc": new_desc.strip() or "Опис не вказано.",
                            "latitude": round(float(new_lat), 5),
                            "longitude": round(float(new_lon), 5),
                            "criticality": new_criticality,
                            "subdivision": new_subdivision,
                        }
                        st.session_state.objects.append(new_object)
                        st.session_state.gis_object_counter += 1
                        st.session_state.gis_pending_point = None

                        if new_object["status"] == "АВАРІЯ":
                            st.session_state.gis_last_stock_check = {
                                "object_name": new_object["name"],
                                "warnings": check_stock_warnings_for_object(new_object),
                            }

                        now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                        st.session_state.log_data.insert(0, {
                            "Час": now_str, "Тип": "Інспекція",
                            "Об'єкт": new_object["name"],
                            "Опис": f"[{current_user['display_name']}] 📐 GIS Editor: створено новий об'єкт «{new_object['name']}» ({new_object['type']}) на координатах {new_object['latitude']:.5f}° N, {new_object['longitude']:.5f}° E.",
                            "Критичність": new_criticality
                        })
                        st.session_state.gis_edit_log.insert(0, {
                            "Час": now_str,
                            "Дія": "Створення",
                            "Об'єкт": new_object["name"],
                            "Тип": new_object["type"],
                            "Координати": f"{new_object['latitude']:.5f}, {new_object['longitude']:.5f}",
                            "Автор": current_user["display_name"],
                        })
                        st.success(f"✅ Об'єкт «{new_object['name']}» додано на мапу!")
                        st.rerun()

        st.markdown("---")
        st.markdown("##### 🔄 Змінити статус існуючого об'єкта")
        with st.form("gis_status_change_form", clear_on_submit=False):
            sc1, sc2, sc3 = st.columns([2, 1.5, 1])
            sc_obj = sc1.selectbox("Об'єкт:", [o["name"] for o in st.session_state.objects], key="gis_sc_obj")
            sc_status = sc2.selectbox("Новий статус:", GIS_STATUS_OPTIONS, key="gis_sc_status")
            sc_submit = sc3.form_submit_button("💾 Застосувати", use_container_width=True)
        if sc_submit:
            target_obj = next((o for o in st.session_state.objects if o["name"] == sc_obj), None)
            if target_obj and target_obj["status"] != sc_status:
                old_status = target_obj["status"]
                target_obj["status"] = sc_status
                now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                st.session_state.log_data.insert(0, {
                    "Час": now_str, "Тип": "Аварія" if sc_status == "АВАРІЯ" else "Інспекція",
                    "Об'єкт": target_obj["name"],
                    "Опис": f"[{current_user['display_name']}] Статус змінено: {old_status} → {sc_status}.",
                    "Критичність": target_obj.get("criticality", "Середня") if sc_status == "АВАРІЯ" else "Низька",
                })
                st.session_state.gis_edit_log.insert(0, {
                    "Час": now_str, "Дія": f"Статус: {old_status} → {sc_status}",
                    "Об'єкт": target_obj["name"], "Тип": target_obj["type"],
                    "Координати": f"{target_obj['latitude']:.5f}, {target_obj['longitude']:.5f}",
                    "Автор": current_user["display_name"],
                })
                if sc_status == "АВАРІЯ":
                    st.session_state.gis_last_stock_check = {
                        "object_name": target_obj["name"],
                        "warnings": check_stock_warnings_for_object(target_obj),
                    }
                st.rerun()
            else:
                st.info("Статус не змінено.")

        col_list, col_audit = st.columns([1.3, 1])

        with col_list:
            st.markdown("##### 📋 Усі об'єкти мережі (видалення)")
            for idx, o in enumerate(st.session_state.objects):
                with st.container(border=True):
                    hc1, hc2, hc3 = st.columns([2, 1, 0.6])
                    hc1.markdown(f"**{o['name']}** · {o['type']}")
                    hc2.caption(f"{o['latitude']:.4f}° N, {o['longitude']:.4f}° E")
                    if hc3.button("🗑️", key=f"gis_del_{idx}_{o['name']}", help="Видалити об'єкт"):
                        removed = st.session_state.objects.pop(idx)
                        if st.session_state.selected_object is removed and st.session_state.objects:
                            st.session_state.selected_object = st.session_state.objects[0]
                        now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                        st.session_state.gis_edit_log.insert(0, {
                            "Час": now_str, "Дія": "Видалення",
                            "Об'єкт": removed["name"], "Тип": removed["type"],
                            "Координати": f"{removed['latitude']:.5f}, {removed['longitude']:.5f}",
                            "Автор": current_user["display_name"],
                        })
                        st.toast(f"🗑️ Об'єкт «{removed['name']}» видалено.")
                        st.rerun()

        with col_audit:
            st.markdown("##### 🕓 Журнал редагувань GIS")
            if st.session_state.gis_edit_log:
                st.dataframe(pd.DataFrame(st.session_state.gis_edit_log),
                             use_container_width=True, hide_index=True, height=340)
                st.download_button("📥 Завантажити журнал GIS (.csv)",
                                   data=to_csv_bytes(pd.DataFrame(st.session_state.gis_edit_log)),
                                   file_name="gis_editor_log.csv", mime="text/csv", use_container_width=True)
            else:
                st.caption("Ще немає жодної зміни в цій сесії.")

# ==========================================
# 📦 ВКЛАДКА: РЕСУРСНИЙ МЕНЕДЖМЕНТ (ASSET & INVENTORY)
# ==========================================
if "assets" in tab_map:
    with tab_map["assets"]:
        st.title("📦 Ресурсний менеджмент — облік складських запасів")
        st.caption(
            "Складський облік запчастин по кожній структурній одиниці (СО). При реєстрації аварії "
            "система автоматично звіряє наявність ключових запчастин на відповідному складі."
        )

        can_manage_assets = user_role in ("dispatcher", "admin")

        inv_all = st.session_state.inventory
        inv_rows = []
        for i in inv_all:
            label, color = get_stock_status(i["Кількість"], i["Мін. запас"])
            inv_rows.append({**i, "Статус": label, "_color": color})

        critical_items = [i for i in inv_rows if i["Статус"] == "🔴 Немає в наявності"]
        low_items = [i for i in inv_rows if i["Статус"] == "🟡 Низький запас"]

        ak1, ak2, ak3, ak4 = st.columns(4)
        ak1.metric("📦 Позицій на обліку", len(inv_all))
        ak2.metric("🏭 Складів (СО)", len(st.session_state.org_structure))
        ak3.metric("🔴 Немає в наявності", len(critical_items), delta_color="inverse")
        ak4.metric("🟡 Низький запас", len(low_items), delta_color="inverse")

        if critical_items:
            crit_names = sorted(set(
                f"«{i['Найменування']}» ({i['СО'].replace('СО «','').replace(' ЕМ»','')})"
                for i in critical_items
            ))
            st.error("🚨 Критичний дефіцит на складах: " + ", ".join(crit_names[:6]) + (" …" if len(crit_names) > 6 else ""))
        elif low_items:
            st.warning(f"⚠️ Є {len(low_items)} позицій з низьким запасом — перегляньте таблицю нижче.")
        else:
            st.success("✅ Усі склади забезпечені запчастинами вище мінімального рівня.")

        st.markdown("---")

        # ── Фільтри ──────────────────────────────────────────
        flt_a1, flt_a2, flt_a3 = st.columns(3)
        f_asset_so = flt_a1.selectbox("Структурна одиниця:", ["Усі"] + list(st.session_state.org_structure.keys()), key="f_asset_so")
        f_asset_status = flt_a2.selectbox("Статус запасу:", ["Усі", "🔴 Немає в наявності", "🟡 Низький запас", "🟢 Норма"], key="f_asset_status")
        f_asset_search = flt_a3.text_input("🔍 Пошук за назвою:", key="f_asset_search")

        filtered_inv = inv_rows
        if f_asset_so != "Усі":
            filtered_inv = [i for i in filtered_inv if i["СО"] == f_asset_so]
        if f_asset_status != "Усі":
            filtered_inv = [i for i in filtered_inv if i["Статус"] == f_asset_status]
        if f_asset_search.strip():
            q = f_asset_search.strip().lower()
            filtered_inv = [i for i in filtered_inv if q in i["Найменування"].lower()]

        st.caption(f"Знайдено: {len(filtered_inv)} із {len(inv_all)} позицій")

        inv_display_df = pd.DataFrame([{
            "СО": i["СО"].replace("СО «", "").replace("»", ""),
            "Найменування": i["Найменування"],
            "Кількість": i["Кількість"],
            "Одиниця": i["Одиниця"],
            "Мін. запас": i["Мін. запас"],
            "Статус": i["Статус"],
        } for i in filtered_inv])

        def _color_asset_status(val):
            colors = {"🔴 Немає в наявності": "#ef4444", "🟡 Низький запас": "#f59e0b", "🟢 Норма": "#22c55e"}
            return f"color: {colors.get(val, '#94a3b8')}; font-weight: bold"

        if not inv_display_df.empty:
            st.dataframe(style_map(inv_display_df.style, _color_asset_status, ["Статус"]),
                         use_container_width=True, hide_index=True, height=380)
        else:
            st.info("Немає позицій за обраними фільтрами.")

        st.markdown("#### 📊 Дефіцитні позиції по структурних одиницях")
        deficit_by_so = {}
        for so_name in st.session_state.org_structure.keys():
            cnt = sum(1 for i in inv_all if i["СО"] == so_name and get_stock_status(i["Кількість"], i["Мін. запас"])[0] != "🟢 Норма")
            deficit_by_so[so_name.replace("СО «", "").replace("»", "")] = cnt
        fig_def, ax_def = plt.subplots(figsize=(9, 3.2))
        fig_def.patch.set_facecolor("#0f172a")
        ax_def.set_facecolor("#1e293b")
        bar_colors_def = ["#ef4444" if v >= 3 else ("#f59e0b" if v >= 1 else "#22c55e") for v in deficit_by_so.values()]
        bars_def = ax_def.bar(list(deficit_by_so.keys()), list(deficit_by_so.values()), color=bar_colors_def, width=0.6, edgecolor="#0f172a")
        ax_def.bar_label(bars_def, color="#e2e8f0", fontsize=8, padding=3)
        ax_def.tick_params(colors="#94a3b8", labelsize=7.5, axis="x", rotation=20)
        ax_def.tick_params(colors="#94a3b8", labelsize=8, axis="y")
        ax_def.set_ylabel("Позицій з дефіцитом", color="#64748b", fontsize=8)
        ax_def.spines[:].set_color("#334155")
        ax_def.grid(True, alpha=0.1, color="#334155", axis="y")
        plt.tight_layout()
        st.pyplot(fig_def)
        plt.close(fig_def)

        if can_manage_assets:
            st.markdown("---")
            col_update, col_add = st.columns(2)

            with col_update:
                st.markdown("#### ✏️ Оновити залишок на складі")
                with st.form("update_stock_form"):
                    upd_so = st.selectbox("Структурна одиниця:", list(st.session_state.org_structure.keys()), key="upd_so")
                    upd_items_for_so = [i["Найменування"] for i in st.session_state.inventory if i["СО"] == upd_so]
                    upd_item = st.selectbox("Позиція:", upd_items_for_so, key="upd_item")
                    upd_qty = st.number_input("Нова кількість:", min_value=0, value=0, step=1, key="upd_qty")
                    upd_submitted = st.form_submit_button("💾 Зберегти залишок", use_container_width=True)
                    if upd_submitted:
                        for i in st.session_state.inventory:
                            if i["СО"] == upd_so and i["Найменування"] == upd_item:
                                old_qty = i["Кількість"]
                                i["Кількість"] = int(upd_qty)
                                now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                                st.session_state.log_data.insert(0, {
                                    "Час": now_str, "Тип": "Інспекція",
                                    "Об'єкт": f"Склад: {upd_so}",
                                    "Опис": f"[{current_user['display_name']}] 📦 Оновлено залишок «{upd_item}»: {old_qty} → {upd_qty} {i['Одиниця']}.",
                                    "Критичність": "Низька"
                                })
                                break
                        st.success(f"✅ Залишок «{upd_item}» на складі {upd_so} оновлено: {upd_qty}.")
                        st.rerun()

            with col_add:
                st.markdown("#### ➕ Додати нову позицію на склад")
                with st.form("add_stock_form", clear_on_submit=True):
                    add_so = st.selectbox("Структурна одиниця:", list(st.session_state.org_structure.keys()), key="add_so")
                    add_name = st.text_input("Найменування:", placeholder="напр. Розрядники ОПН-10")
                    add_unit = st.selectbox("Одиниця виміру:", ["шт", "м", "компл.", "кг"], key="add_unit")
                    add_qty = st.number_input("Початкова кількість:", min_value=0, value=10, step=1, key="add_qty")
                    add_min = st.number_input("Мінімальний запас:", min_value=0, value=5, step=1, key="add_min")
                    add_submitted = st.form_submit_button("➕ Додати на облік", use_container_width=True)
                    if add_submitted:
                        if not add_name.strip():
                            st.error("❌ Вкажіть найменування.")
                        else:
                            st.session_state.inventory_counter += 1
                            st.session_state.inventory.append({
                                "id": f"INV-{st.session_state.inventory_counter:04d}",
                                "СО": add_so, "Найменування": add_name.strip(), "Одиниця": add_unit,
                                "Кількість": int(add_qty), "Мін. запас": int(add_min),
                            })
                            st.success(f"✅ Позицію «{add_name.strip()}» додано на склад {add_so}.")
                            st.rerun()

            st.markdown("---")
            st.download_button("📥 Завантажити повний звіт складу (.csv)",
                               data=to_csv_bytes(pd.DataFrame(st.session_state.inventory)),
                               file_name="inventory_report.csv", mime="text/csv")
        else:
            st.caption("ℹ️ Редагування складу доступне диспетчеру та адміністратору.")

# ==========================================
# 📨 ВКЛАДКА: ЗАЯВКИ КЛІЄНТІВ
# ==========================================
if "requests" in tab_map:
    with tab_map["requests"]:
        st.title("📨 Заявки та звернення клієнтів")
        st.caption("Прийом, обробка та призначення бригад за зверненнями споживачів електроенергії.")

        can_manage_requests = user_role in ("dispatcher", "admin", "crm")
        is_brigade = user_role == "brigade"

        def _sla_status(req):
            sla_h = REQUEST_PRIORITY_SLA_HOURS.get(req["Пріоритет"], 72)
            elapsed = (datetime.datetime.now() - req["_created_dt"]).total_seconds() / 3600
            if req["Статус"] in ("Виконано", "Відхилено"):
                return "✅ Закрито", "#64748b"
            if elapsed > sla_h:
                return f"🔴 Прострочено ({elapsed - sla_h:.0f} год)", "#ef4444"
            remaining = sla_h - elapsed
            if remaining < sla_h * 0.25:
                return f"🟡 {remaining:.0f} год до SLA", "#f59e0b"
            return f"🟢 {remaining:.0f} год до SLA", "#22c55e"

        # ── KPI ──────────────────────────────────────────────
        all_reqs = st.session_state.client_requests
        new_cnt = sum(1 for r in all_reqs if r["Статус"] == "Нова")
        progress_cnt = sum(1 for r in all_reqs if r["Статус"] in ("В роботі", "Передано бригаді"))
        done_cnt = sum(1 for r in all_reqs if r["Статус"] == "Виконано")
        overdue_cnt = sum(1 for r in all_reqs if _sla_status(r)[0].startswith("🔴"))

        k1, k2, k3, k4 = st.columns(4)
        k1.metric("🆕 Нових заявок", new_cnt)
        k2.metric("⏳ В обробці", progress_cnt)
        k3.metric("✅ Виконано", done_cnt)
        k4.metric("🚨 Прострочено SLA", overdue_cnt, delta_color="inverse")

        st.markdown("---")

        # ── Форма створення нової заявки ────────────────────
        with st.expander("➕ Зареєструвати нове звернення", expanded=False):
            with st.form("new_request_form", clear_on_submit=True):
                fc1, fc2, fc3 = st.columns(3)
                req_name = fc1.text_input("ПІБ / Організація:")
                req_phone = fc2.text_input("Телефон:", placeholder="+380...")
                req_addr = fc3.text_input("Адреса:")
                fc4, fc5 = st.columns([1, 2])
                req_type = fc4.selectbox("Тип звернення:", REQUEST_TYPES)
                req_priority = fc4.selectbox("Пріоритет:", list(REQUEST_PRIORITY_SLA_HOURS.keys()))
                req_desc = fc5.text_area("Опис звернення:", height=110)
                submitted = st.form_submit_button("📨 Зареєструвати заявку", type="primary", use_container_width=True)
                if submitted:
                    if req_name.strip() and req_phone.strip() and req_desc.strip():
                        st.session_state.request_counter += 1
                        st.session_state.client_requests.insert(0, {
                            "id": f"REQ-{st.session_state.request_counter}",
                            "Створено": datetime.datetime.now().strftime("%d.%m.%Y %H:%M"),
                            "_created_dt": datetime.datetime.now(),
                            "ПІБ / Організація": req_name.strip(),
                            "Телефон": req_phone.strip(),
                            "Адреса": req_addr.strip(),
                            "Тип звернення": req_type,
                            "Опис": req_desc.strip(),
                            "Пріоритет": req_priority,
                            "Статус": "Нова",
                            "Бригада": None,
                            "Коментар диспетчера": "",
                        })
                        st.success("✅ Заявку зареєстровано!")
                        st.rerun()
                    else:
                        st.error("❌ Заповніть ПІБ, телефон та опис звернення.")

        # ── Фільтри ──────────────────────────────────────────
        st.markdown("#### 📋 Реєстр звернень")
        flt1, flt2, flt3, flt4 = st.columns(4)
        f_status = flt1.selectbox("Статус:", ["Усі", "Нова", "В роботі", "Передано бригаді", "Виконано", "Відхилено"])
        f_type = flt2.selectbox("Тип:", ["Усі типи"] + REQUEST_TYPES)
        f_priority = flt3.selectbox("Пріоритет:", ["Усі"] + list(REQUEST_PRIORITY_SLA_HOURS.keys()))
        f_search = flt4.text_input("🔍 Пошук (ПІБ/адреса):")

        brigade_names = BRIGADE_NAMES

        filtered = all_reqs
        if is_brigade:
            filtered = [r for r in filtered if r["Бригада"] == current_user["subdivision"]]
        if f_status != "Усі":
            filtered = [r for r in filtered if r["Статус"] == f_status]
        if f_type != "Усі типи":
            filtered = [r for r in filtered if r["Тип звернення"] == f_type]
        if f_priority != "Усі":
            filtered = [r for r in filtered if r["Пріоритет"] == f_priority]
        if f_search.strip():
            q = f_search.strip().lower()
            filtered = [r for r in filtered if q in r["ПІБ / Організація"].lower() or q in r["Адреса"].lower()]

        st.caption(f"Знайдено: {len(filtered)} із {len(all_reqs)} звернень")

        for req in filtered:
            sla_label, sla_color = _sla_status(req)
            status_colors = {"Нова": "#38bdf8", "В роботі": "#f59e0b", "Передано бригаді": "#a855f7",
                              "Виконано": "#22c55e", "Відхилено": "#64748b"}
            with st.container(border=True):
                hcol1, hcol2, hcol3 = st.columns([2.2, 1, 1])
                hcol1.markdown(f"**{req['id']} — {req['ПІБ / Організація']}** · {req['Телефон']}")
                hcol2.markdown(f"<span style='color:{status_colors.get(req['Статус'],'#64748b')};font-weight:700'>{esc(req['Статус'])}</span>", unsafe_allow_html=True)
                hcol3.markdown(f"<span style='color:{sla_color};font-size:0.85rem'>{sla_label}</span>", unsafe_allow_html=True)
                st.caption(f"📍 {req['Адреса'] or '—'} · 🏷️ {req['Тип звернення']} · ⚡ Пріоритет: {req['Пріоритет']} · 🕐 {req['Створено']}")
                st.write(req["Опис"])
                if req["Бригада"]:
                    st.markdown(f"🪖 Призначено: **{req['Бригада']}**")
                if req["Коментар диспетчера"]:
                    st.info(f"💬 {req['Коментар диспетчера']}")

                if can_manage_requests and req["Статус"] not in ("Виконано", "Відхилено"):
                    ac1, ac2, ac3, ac4 = st.columns([1.3, 1, 1, 1])
                    new_brigade = ac1.selectbox("Призначити бригаду:", ["—"] + brigade_names,
                                                 index=(["—"] + brigade_names).index(req["Бригада"]) if req["Бригада"] in brigade_names else 0,
                                                 key=f"brig_{req['id']}", label_visibility="collapsed")
                    if ac2.button("📲 Передати бригаді", key=f"assign_{req['id']}", use_container_width=True):
                        if new_brigade != "—":
                            req["Бригада"] = new_brigade
                            req["Статус"] = "Передано бригаді"
                            st.toast(f"✅ Заявку {req['id']} передано: {new_brigade}")
                            st.rerun()
                        else:
                            st.warning("Оберіть бригаду перед призначенням.")
                    if ac3.button("✅ Закрити (виконано)", key=f"done_{req['id']}", use_container_width=True):
                        req["Статус"] = "Виконано"
                        st.rerun()
                    if ac4.button("⛔ Відхилити", key=f"reject_{req['id']}", use_container_width=True):
                        req["Статус"] = "Відхилено"
                        st.rerun()
                    comment_val = st.text_input("Коментар диспетчера:", value=req["Коментар диспетчера"],
                                                 key=f"comment_{req['id']}")
                    if comment_val != req["Коментар диспетчера"]:
                        req["Коментар диспетчера"] = comment_val
                elif is_brigade and req["Статус"] == "Передано бригаді":
                    if st.button("✅ Підтвердити виконання", key=f"bdone_{req['id']}", use_container_width=True):
                        req["Статус"] = "Виконано"
                        st.toast("✅ Звернення позначено виконаним!")
                        st.rerun()

        # ── Експорт ──────────────────────────────────────────
        if can_manage_requests:
            st.markdown("---")
            export_df = pd.DataFrame([{k: v for k, v in r.items() if k != "_created_dt"} for r in all_reqs])
            st.download_button("📥 Завантажити реєстр заявок (.csv)",
                                data=to_csv_bytes(export_df),
                                file_name="client_requests.csv", mime="text/csv")

# ==========================================
# 🚨 ВКЛАДКА: ОПЕРАТИВНИЙ ЧАТ / ЦЕНТР СПОВІЩЕНЬ
# ==========================================
def _apply_notif_template():
    """Підставляє обраний шаблон у текст повідомлення (виконується до перемальовування форми)."""
    t = st.session_state.get("notif_template", NOTIFY_TEMPLATES[0])
    if t != NOTIFY_TEMPLATES[0]:
        st.session_state.notif_message = t

if "notifications" in tab_map:
    with tab_map["notifications"]:
        st.title("🚨 Оперативний чат / Центр сповіщень")
        st.caption("Швидкий канал зв'язку «диспетчер → бригада»: push-сповіщення та SMS про термінові зміни в обстановці.")

        can_send_notif = user_role in ("dispatcher", "admin")
        is_brigade_notif = user_role == "brigade"

        def _notif_visible_to_current_user(n):
            if can_send_notif:
                return True
            if is_brigade_notif:
                return n["Отримувач"] in ("Усі бригади", current_user["subdivision"])
            return False

        all_notifs = st.session_state.notifications
        visible_notifs = [n for n in all_notifs if _notif_visible_to_current_user(n)]

        # ── KPI ──────────────────────────────────────────────
        if can_send_notif:
            total_sent = len(all_notifs)
            urgent_cnt = sum(1 for n in all_notifs if n["Пріоритет"] == "🔴 Термінове")
            unread_cnt = sum(1 for n in all_notifs if n["Статус"] == "Доставлено")
            read_cnt = total_sent - unread_cnt
            nk1, nk2, nk3, nk4 = st.columns(4)
            nk1.metric("📤 Всього надіслано", total_sent)
            nk2.metric("🔴 Термінових", urgent_cnt)
            nk3.metric("📬 Доставлено (очікує)", unread_cnt)
            nk4.metric("✅ Прочитано", read_cnt)
        else:
            unread_for_me = sum(
                1 for n in visible_notifs if current_user["login"] not in n["Прочитано_ким"]
            )
            urgent_for_me = sum(
                1 for n in visible_notifs
                if n["Пріоритет"] == "🔴 Термінове" and current_user["login"] not in n["Прочитано_ким"]
            )
            nk1, nk2, nk3 = st.columns(3)
            nk1.metric("📥 Отримано повідомлень", len(visible_notifs))
            nk2.metric("🆕 Непрочитаних", unread_for_me)
            nk3.metric("🔴 Термінових непрочитаних", urgent_for_me, delta_color="inverse")

        st.markdown("---")

        # ── Форма надсилання (лише диспетчер / адмін) ─────────
        if can_send_notif:
            with st.expander("➕ Надіслати нове сповіщення бригаді", expanded=True):
                # скидання шаблону після успішного надсилання (до створення віджета)
                if st.session_state.pop("_notif_tpl_reset", False):
                    st.session_state.notif_template = NOTIFY_TEMPLATES[0]
                # шаблон — ПОЗА формою, щоб його вибір одразу підставляв текст у поле повідомлення
                st.selectbox("📋 Швидкий шаблон (необов'язково):", NOTIFY_TEMPLATES,
                             key="notif_template", on_change=_apply_notif_template)
                with st.form("send_notification_form", clear_on_submit=True):
                    fn1, fn2, fn3 = st.columns(3)
                    notif_recipient = fn1.selectbox("Отримувач:", NOTIFY_RECIPIENTS)
                    notif_priority = fn2.selectbox("Пріоритет:", list(NOTIFY_PRIORITIES.keys()))
                    notif_channel = fn3.selectbox("Канал доставки:", NOTIFY_CHANNELS)

                    notif_subject = st.text_input("Тема:", placeholder="напр. Зміна погодних умов")
                    notif_message = st.text_area("Текст повідомлення:", key="notif_message", height=100,
                                                  placeholder="Опишіть термінове оновлення для бригади...")

                    notif_submitted = st.form_submit_button("🚨 Надіслати сповіщення", type="primary", use_container_width=True)
                    if notif_submitted:
                        if not notif_message.strip():
                            st.error("❌ Введіть текст повідомлення.")
                        else:
                            st.session_state.notification_counter += 1
                            now_dt = datetime.datetime.now()
                            st.session_state.notifications.insert(0, {
                                "id": f"NOTICE-{st.session_state.notification_counter}",
                                "Час": now_dt.strftime("%d.%m.%Y %H:%M"),
                                "_dt": now_dt,
                                "Відправник": current_user["display_name"],
                                "Отримувач": notif_recipient,
                                "Пріоритет": notif_priority,
                                "Канал": notif_channel,
                                "Тема": notif_subject.strip() or "Без теми",
                                "Повідомлення": notif_message.strip(),
                                "Статус": "Доставлено",
                                "Прочитано_ким": [],
                            })
                            st.session_state.log_data.insert(0, {
                                "Час": now_dt.strftime("%d.%m %H:%M"), "Тип": "Інспекція",
                                "Об'єкт": notif_recipient,
                                "Опис": f"[{current_user['display_name']}] 🚨 Сповіщення ({notif_priority}) через {notif_channel}: «{notif_subject.strip() or 'Без теми'}» — {notif_message.strip()}",
                                "Критичність": "Критична" if notif_priority == "🔴 Термінове" else "Висока"
                            })
                            st.session_state["_notif_tpl_reset"] = True
                            st.toast(f"🚨 Сповіщення надіслано: {notif_recipient}")
                            st.success(f"✅ Сповіщення «{notif_subject.strip() or 'Без теми'}» надіслано ({notif_channel}).")
                            st.rerun()

        st.markdown("---")

        # ── Фільтри ──────────────────────────────────────────
        st.markdown("#### 📋 " + ("Реєстр надісланих сповіщень" if can_send_notif else "Мої сповіщення"))
        flt_n1, flt_n2, flt_n3 = st.columns(3)
        f_notif_priority = flt_n1.selectbox("Пріоритет:", ["Усі"] + list(NOTIFY_PRIORITIES.keys()), key="f_notif_priority")
        if can_send_notif:
            f_notif_recipient = flt_n2.selectbox("Отримувач:", ["Усі"] + NOTIFY_RECIPIENTS, key="f_notif_recipient")
        else:
            f_notif_recipient = "Усі"
        f_notif_status = flt_n3.selectbox("Статус:", ["Усі", "Доставлено", "Прочитано"], key="f_notif_status")

        filtered_notifs = visible_notifs
        if f_notif_priority != "Усі":
            filtered_notifs = [n for n in filtered_notifs if n["Пріоритет"] == f_notif_priority]
        if f_notif_recipient != "Усі":
            filtered_notifs = [n for n in filtered_notifs if n["Отримувач"] == f_notif_recipient]
        if f_notif_status != "Усі":
            filtered_notifs = [n for n in filtered_notifs if n["Статус"] == f_notif_status]

        st.caption(f"Знайдено: {len(filtered_notifs)} із {len(visible_notifs)} повідомлень")

        for n in filtered_notifs:
            prio_color = NOTIFY_PRIORITIES.get(n["Пріоритет"], "#64748b")
            already_read_by_me = current_user["login"] in n["Прочитано_ким"]
            with st.container(border=True):
                hn1, hn2, hn3 = st.columns([2.2, 1, 1])
                hn1.markdown(f"<span style='color:{prio_color};font-weight:700'>{esc(n['Пріоритет'])}</span> — <b>{esc(str(n['Тема']))}</b>", unsafe_allow_html=True)
                status_disp = "✅ Прочитано" if n["Статус"] == "Прочитано" else "📬 Доставлено"
                hn2.caption(status_disp)
                hn3.caption(n["Канал"])
                st.caption(f"👤 Від: {n['Відправник']} · 📍 Кому: {n['Отримувач']} · 🕐 {n['Час']}")
                st.write(n["Повідомлення"])

                if is_brigade_notif and not already_read_by_me:
                    if st.button("✅ Підтвердити отримання", key=f"ack_{n['id']}", use_container_width=True):
                        n["Прочитано_ким"].append(current_user["login"])
                        n["Статус"] = "Прочитано"
                        st.toast("✅ Отримання підтверджено диспетчеру.")
                        st.rerun()
                elif is_brigade_notif and already_read_by_me:
                    st.caption("☑️ Ви підтвердили отримання цього повідомлення.")
                elif can_send_notif and n["Прочитано_ким"]:
                    st.caption(f"👁️ Підтвердили отримання: {', '.join(n['Прочитано_ким'])}")

        # ── Експорт (для диспетчера/адміна) ───────────────────
        if can_send_notif and all_notifs:
            st.markdown("---")
            notif_export_df = pd.DataFrame([{k: v for k, v in n.items() if k not in ("_dt", "Прочитано_ким")} for n in all_notifs])
            st.download_button("📥 Завантажити журнал сповіщень (.csv)",
                                data=to_csv_bytes(notif_export_df),
                                file_name="notifications_log.csv", mime="text/csv")

# ==========================================
# 🦺 ВКЛАДКА: ОХОРОНА ПРАЦІ ТА БЕЗПЕКА (SAFETY & COMPLIANCE)
# ==========================================
if "safety" in tab_map:
    with tab_map["safety"]:
        st.title("🦺 Охорона праці та безпека — Safety & Compliance")
        st.caption(
            "Журнал інструктажів, моніторинг термінів перевірки засобів захисту (ЗІЗ) та карта "
            "небезпечних зон із системою блокувань (LOTO) — щоб напруга не подавалась туди, де працює бригада."
        )

        can_manage_safety = user_role in ("dispatcher", "admin")
        is_brigade_user = user_role == "brigade"

        safety_tab1, safety_tab2, safety_tab3 = st.tabs([
            "📋 Журнал інструктажів", "🧤 Моніторинг ЗІЗ", "🗺️ Карта небезпечних зон (LOTO)",
        ])

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 1: Журнал інструктажів
        # ─────────────────────────────────────────────────────
        with safety_tab1:
            st.markdown("### 📋 Журнал інструктажів (ПТБ / ПЕЕ)")

            today_str = datetime.date.today().strftime("%d.%m.%Y")
            briefing_kpi_cols = st.columns(len(BRIGADE_NAMES) + 1)
            briefed_today_count = 0
            for i, b_name in enumerate(BRIGADE_NAMES):
                last_brief = get_last_briefing(b_name)
                briefed_today = bool(last_brief and last_brief["Дата"] == today_str)
                if briefed_today:
                    briefed_today_count += 1
                with briefing_kpi_cols[i]:
                    if last_brief is None:
                        st.error(f"**{b_name}**\n\n❌ Інструктажів немає")
                    elif briefed_today:
                        st.success(f"**{b_name}**\n\n✅ Пройдено сьогодні о {last_brief['Час']}")
                    else:
                        st.warning(f"**{b_name}**\n\n⚠️ Востаннє: {last_brief['Дата']} {last_brief['Час']}")
            briefing_kpi_cols[-1].metric("Бригад проінструктовано сьогодні", f"{briefed_today_count}/{len(BRIGADE_NAMES)}")

            if briefed_today_count < len(BRIGADE_NAMES):
                st.warning("⚠️ Не всі бригади пройшли цільовий інструктаж перед сьогоднішньою зміною.")

            st.markdown("---")
            st.markdown("#### ➕ Зафіксувати проведення інструктажу")
            with st.form("safety_briefing_form", clear_on_submit=True):
                bf1, bf2 = st.columns(2)
                if is_brigade_user:
                    briefing_brigade = bf1.selectbox(
                        "Бригада:", BRIGADE_NAMES,
                        index=BRIGADE_NAMES.index(current_user["subdivision"]) if current_user["subdivision"] in BRIGADE_NAMES else 0
                    )
                else:
                    briefing_brigade = bf1.selectbox("Бригада:", BRIGADE_NAMES)
                briefing_type = bf2.selectbox("Тип інструктажу:", BRIEFING_TYPES)
                bf3, bf4 = st.columns(2)
                briefing_topic = bf3.selectbox("Тема:", BRIEFING_TOPICS)
                briefing_conductor = bf4.text_input("Хто провів:", value=current_user["display_name"])
                briefing_signed = st.checkbox("✅ Підтверджую проведення інструктажу (електронний підпис)")
                briefing_submitted = st.form_submit_button("📋 Зафіксувати в журналі", type="primary", use_container_width=True)
                if briefing_submitted:
                    if not briefing_signed:
                        st.error("❌ Підтвердіть проведення інструктажу підписом перед фіксацією.")
                    else:
                        st.session_state.safety_briefing_counter += 1
                        now_dt = datetime.datetime.now()
                        st.session_state.safety_briefings.insert(0, {
                            "id": f"BRF-{st.session_state.safety_briefing_counter:04d}",
                            "Дата": now_dt.strftime("%d.%m.%Y"), "Час": now_dt.strftime("%H:%M"),
                            "_dt": now_dt,
                            "Бригада": briefing_brigade,
                            "Тип інструктажу": briefing_type,
                            "Тема": briefing_topic,
                            "Провів": briefing_conductor.strip() or current_user["display_name"],
                            "Підпис підтверджено": True,
                        })
                        st.session_state.log_data.insert(0, {
                            "Час": now_dt.strftime("%d.%m %H:%M"), "Тип": "Інспекція",
                            "Об'єкт": f"Бригада: {briefing_brigade}",
                            "Опис": f"[{current_user['display_name']}] 🦺 Проведено інструктаж «{briefing_topic}» ({briefing_type}).",
                            "Критичність": "Низька",
                        })
                        st.success(f"✅ Інструктаж для «{briefing_brigade}» зафіксовано в журналі.")
                        st.rerun()

            st.markdown("#### 🗂️ Реєстр проведених інструктажів")
            flt_b1, flt_b2 = st.columns(2)
            f_brief_brigade = flt_b1.selectbox("Фільтр за бригадою:", ["Усі"] + BRIGADE_NAMES, key="f_brief_brigade")
            f_brief_topic = flt_b2.selectbox("Фільтр за темою:", ["Усі"] + BRIEFING_TOPICS, key="f_brief_topic")
            briefs_filtered = st.session_state.safety_briefings
            if is_brigade_user:
                briefs_filtered = [b for b in briefs_filtered if b["Бригада"] == current_user["subdivision"]]
            if f_brief_brigade != "Усі":
                briefs_filtered = [b for b in briefs_filtered if b["Бригада"] == f_brief_brigade]
            if f_brief_topic != "Усі":
                briefs_filtered = [b for b in briefs_filtered if b["Тема"] == f_brief_topic]

            if briefs_filtered:
                briefs_df = pd.DataFrame([{k: v for k, v in b.items() if k not in ("id", "_dt")} for b in briefs_filtered])
                st.dataframe(briefs_df, use_container_width=True, hide_index=True)
                st.download_button("📥 Завантажити журнал інструктажів (.csv)",
                                   data=to_csv_bytes(briefs_df),
                                   file_name="safety_briefings_log.csv", mime="text/csv")
            else:
                st.caption("Записів не знайдено за обраними фільтрами.")

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 2: Моніторинг ЗІЗ
        # ─────────────────────────────────────────────────────
        with safety_tab2:
            st.markdown("### 🧤 Моніторинг засобів індивідуального захисту (ЗІЗ)")

            ppe_rows = []
            for item in st.session_state.ppe_inventory:
                label, color, days_left = get_ppe_status(item)
                ppe_rows.append({**item, "Статус": label, "_color": color, "Днів до перевірки": days_left,
                                  "Наступна перевірка": get_ppe_next_test_date(item).strftime("%d.%m.%Y")})

            expired_ppe = [i for i in ppe_rows if i["Статус"] == "🔴 Прострочено"]
            upcoming_ppe = [i for i in ppe_rows if i["Статус"] == "🟡 Плановий огляд"]

            pk1, pk2, pk3 = st.columns(3)
            pk1.metric("🧰 Позицій ЗІЗ на обліку", len(ppe_rows))
            pk2.metric("🔴 Прострочено", len(expired_ppe), delta_color="inverse")
            pk3.metric("🟡 Плановий огляд (30 днів)", len(upcoming_ppe), delta_color="inverse")

            if expired_ppe:
                blocked_brigades = sorted(set(i["Бригада"] for i in expired_ppe))
                for b in blocked_brigades:
                    b_expired = [i["Тип ЗІЗ"] for i in expired_ppe if i["Бригада"] == b]
                    st.error(
                        f"🚫 **{b}**: заборонено виконувати роботи під напругою — прострочено перевірку: "
                        + ", ".join(f"«{x}»" for x in b_expired) + "."
                    )
            elif upcoming_ppe:
                st.warning(f"⚠️ {len(upcoming_ppe)} позицій ЗІЗ потребують планового огляду протягом 30 днів.")
            else:
                st.success("✅ Усі засоби захисту в межах терміну дії.")

            st.markdown("---")
            flt_p1, flt_p2, flt_p3 = st.columns(3)
            f_ppe_brigade = flt_p1.selectbox("Бригада:", ["Усі"] + BRIGADE_NAMES, key="f_ppe_brigade")
            f_ppe_type = flt_p2.selectbox("Тип ЗІЗ:", ["Усі"] + list(PPE_TYPES_PERIODICITY_MONTHS.keys()), key="f_ppe_type")
            f_ppe_status = flt_p3.selectbox("Статус:", ["Усі", "🔴 Прострочено", "🟡 Плановий огляд", "🟢 Дійсний"], key="f_ppe_status")

            ppe_filtered = ppe_rows
            if is_brigade_user:
                ppe_filtered = [i for i in ppe_filtered if i["Бригада"] == current_user["subdivision"]]
            if f_ppe_brigade != "Усі":
                ppe_filtered = [i for i in ppe_filtered if i["Бригада"] == f_ppe_brigade]
            if f_ppe_type != "Усі":
                ppe_filtered = [i for i in ppe_filtered if i["Тип ЗІЗ"] == f_ppe_type]
            if f_ppe_status != "Усі":
                ppe_filtered = [i for i in ppe_filtered if i["Статус"] == f_ppe_status]

            ppe_display_df = pd.DataFrame([{
                "Бригада": i["Бригада"], "Тип ЗІЗ": i["Тип ЗІЗ"], "Інв. №": i["Інв. №"],
                "Остання перевірка": i["_last_test"].strftime("%d.%m.%Y"),
                "Наступна перевірка": i["Наступна перевірка"],
                "Днів до перевірки": i["Днів до перевірки"], "Статус": i["Статус"],
            } for i in ppe_filtered])

            def _color_ppe_status(val):
                colors = {"🔴 Прострочено": "#ef4444", "🟡 Плановий огляд": "#f59e0b", "🟢 Дійсний": "#22c55e"}
                return f"color: {colors.get(val, '#94a3b8')}; font-weight: bold"

            if not ppe_display_df.empty:
                st.dataframe(style_map(ppe_display_df.style, _color_ppe_status, ["Статус"]),
                             use_container_width=True, hide_index=True, height=340)
            else:
                st.info("Немає позицій за обраними фільтрами.")

            if can_manage_safety:
                st.markdown("#### 🔬 Зареєструвати проходження перевірки / випробування")
                # бригада — ПОЗА формою, щоб список позицій ЗІЗ оновлювався одразу після зміни бригади
                test_brigade = st.selectbox("Бригада:", BRIGADE_NAMES, key="ppe_test_brigade")
                ppe_options_for_brigade = [
                    f"{i['Тип ЗІЗ']} ({i['Інв. №']})" for i in st.session_state.ppe_inventory if i["Бригада"] == test_brigade
                ]
                with st.form("ppe_test_form"):
                    pt1, pt2 = st.columns(2)
                    test_item_label = pt1.selectbox("Позиція ЗІЗ:", ppe_options_for_brigade, key=f"ppe_test_item_{test_brigade}")
                    test_date = pt2.date_input("Дата проходження перевірки:", datetime.date.today(), key="ppe_test_date")
                    ppe_test_submitted = st.form_submit_button("✅ Зареєструвати перевірку", use_container_width=True)
                    if ppe_test_submitted:
                        for i in st.session_state.ppe_inventory:
                            if i["Бригада"] == test_brigade and f"{i['Тип ЗІЗ']} ({i['Інв. №']})" == test_item_label:
                                i["_last_test"] = test_date
                                now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                                st.session_state.log_data.insert(0, {
                                    "Час": now_str, "Тип": "Інспекція",
                                    "Об'єкт": f"ЗІЗ: {test_brigade}",
                                    "Опис": f"[{current_user['display_name']}] 🧤 Пройдено перевірку «{i['Тип ЗІЗ']}» (інв. №{i['Інв. №']}). Дата: {test_date.strftime('%d.%m.%Y')}.",
                                    "Критичність": "Низька",
                                })
                                break
                        st.success("✅ Перевірку зафіксовано. Наступна дата перерахована автоматично.")
                        st.rerun()

                st.markdown("---")
                st.download_button("📥 Завантажити звіт по ЗІЗ (.csv)", data=to_csv_bytes(ppe_display_df),
                                   file_name="ppe_monitoring_report.csv", mime="text/csv")
            else:
                st.caption("ℹ️ Реєстрація проходження перевірок ЗІЗ доступна диспетчеру та адміністратору.")

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 3: Карта небезпечних зон (LOTO)
        # ─────────────────────────────────────────────────────
        with safety_tab3:
            st.markdown("### 🗺️ Карта небезпечних зон — система блокувань (LOTO)")
            st.caption(
                "Lock-Out / Tag-Out: місця, де тривають роботи бригад, підсвічуються на мапі та автоматично "
                "блокують дистанційну подачу напруги на вкладці «Диспетчер мапи», доки роботи не завершено."
            )

            active_zones_all = [z for z in st.session_state.danger_zones if z["Статус"] == "Активна"]

            zk1, zk2 = st.columns(2)
            zk1.metric("🔒 Активних небезпечних зон", len(active_zones_all))
            zk2.metric("📋 Всього зон за весь час", len(st.session_state.danger_zones))

            if FOLIUM_AVAILABLE:
                loto_map = build_folium_map(st.session_state.objects, ["Об'єкти", "Небезпечні зони"])
                st_folium(loto_map, use_container_width=True, height=460, returned_objects=[], key="safety_loto_map")
            else:
                st.warning("⚠️ Бібліотеки `folium` та `streamlit-folium` не встановлені.")

            if can_manage_safety:
                st.markdown("---")
                st.markdown("#### 🔒 Створити нову небезпечну зону (наряд-допуск)")
                with st.form("new_danger_zone_form", clear_on_submit=True):
                    dz1, dz2 = st.columns(2)
                    dz_object = dz1.selectbox("Об'єкт мережі:", [o["name"] for o in st.session_state.objects], key="dz_object")
                    dz_brigade = dz2.selectbox("Бригада, що виконує роботи:", BRIGADE_NAMES, key="dz_brigade")
                    dz_reason = st.selectbox("Причина / вид робіт:", DANGER_ZONE_REASONS, key="dz_reason")
                    dz_submitted = st.form_submit_button("🔒 Заблокувати зону (почати роботи)", type="primary", use_container_width=True)
                    if dz_submitted:
                        if get_active_danger_zone(dz_object):
                            st.error(f"❌ На об'єкті «{dz_object}» вже є активна небезпечна зона.")
                        else:
                            obj_data = next(o for o in st.session_state.objects if o["name"] == dz_object)
                            st.session_state.danger_zone_counter += 1
                            now_dt = datetime.datetime.now()
                            st.session_state.danger_zones.insert(0, {
                                "id": f"DZ-{st.session_state.danger_zone_counter:04d}",
                                "Об'єкт": dz_object,
                                "latitude": obj_data["latitude"], "longitude": obj_data["longitude"],
                                "Бригада": dz_brigade, "Причина": dz_reason,
                                "Початок": now_dt.strftime("%d.%m.%Y %H:%M"), "Кінець": None,
                                "Статус": "Активна", "Створив": current_user["display_name"],
                            })
                            st.session_state.log_data.insert(0, {
                                "Час": now_dt.strftime("%d.%m %H:%M"), "Тип": "Ремонт",
                                "Об'єкт": dz_object,
                                "Опис": f"[{current_user['display_name']}] 🔒 Створено небезпечну зону (LOTO): {dz_reason}, бригада {dz_brigade}. Подача напруги заблокована.",
                                "Критичність": "Висока",
                            })
                            st.success(f"✅ Зону на об'єкті «{dz_object}» заблоковано. Подача напруги неможлива до зняття блокування.")
                            st.rerun()

            st.markdown("#### 📋 Активні небезпечні зони")
            if active_zones_all:
                for zone in active_zones_all:
                    with st.container(border=True):
                        zc1, zc2, zc3 = st.columns([2, 1.3, 1])
                        _zone_obj_name = zone["Об'єкт"]
                        zc1.markdown(f"🔒 **{_zone_obj_name}** — {zone['Причина']}")
                        zc2.caption(f"Бригада: {zone['Бригада']}\n\nПочаток: {zone['Початок']}")
                        if can_manage_safety:
                            if zc3.button("🔓 Зняти блокування", key=f"unlock_{zone['id']}", use_container_width=True):
                                zone["Статус"] = "Знята"
                                zone["Кінець"] = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
                                now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                                st.session_state.log_data.insert(0, {
                                    "Час": now_str, "Тип": "Ремонт",
                                    "Об'єкт": zone["Об'єкт"],
                                    "Опис": f"[{current_user['display_name']}] 🔓 Знято блокування (LOTO) — роботи бригади {zone['Бригада']} завершено. Подачу напруги дозволено.",
                                    "Критичність": "Висока",
                                })
                                st.success(f"✅ Блокування на «{_zone_obj_name}» знято.")
                                st.rerun()
            else:
                st.caption("Активних небезпечних зон немає — всі об'єкти доступні для подачі напруги.")

            st.markdown("#### 🕓 Історія небезпечних зон")
            if st.session_state.danger_zones:
                zones_hist_df = pd.DataFrame([{
                    "Об'єкт": z["Об'єкт"], "Бригада": z["Бригада"], "Причина": z["Причина"],
                    "Початок": z["Початок"], "Кінець": z["Кінець"] or "—", "Статус": z["Статус"],
                } for z in st.session_state.danger_zones])
                st.dataframe(zones_hist_df, use_container_width=True, hide_index=True)
                st.download_button("📥 Завантажити історію зон (.csv)",
                                   data=to_csv_bytes(zones_hist_df),
                                   file_name="danger_zones_history.csv", mime="text/csv")
            else:
                st.caption("Історія порожня.")

# ==========================================
# 📄 ВКЛАДКА: ДИСПЕТЧЕРСЬКА ДОКУМЕНТАЦІЯ (DOCUMENT MANAGEMENT)
# ==========================================
if "documents" in tab_map:
    with tab_map["documents"]:
        st.title("📄 Диспетчерська документація")
        st.caption(
            "Електронний архів нарядів-допусків з погодженням та цифровим підписом (вимога "
            "Держпраці), а також вбудована бібліотека нормативної документації (ПУЕ / ПТЕ / ПТБ) "
            "для швидкого пошуку диспетчером під час прийняття рішень."
        )

        can_issue_permits = user_role in ("dispatcher", "admin")
        is_brigade_doc = user_role == "brigade"

        doc_tab1, doc_tab2 = st.tabs([
            "📋 Архів нарядів-допусків", "📚 Бібліотека нормативної документації",
        ])

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 1: Архів нарядів-допусків
        # ─────────────────────────────────────────────────────
        with doc_tab1:
            st.markdown("### 📋 Електронний архів нарядів-допусків")
            st.caption(
                "Життєвий цикл наряду: Чернетка → Погоджено диспетчером → Видано бригаді → "
                "У виконанні → Закрито. Кожен перехід супроводжується електронним підписом "
                "відповідальної особи та фіксується в оперативному журналі."
            )

            all_permits = st.session_state.permits
            visible_permits = all_permits
            if is_brigade_doc:
                visible_permits = [p for p in all_permits if p["Бригада"] == current_user["subdivision"]]

            active_permits = [p for p in visible_permits if p["Статус"] not in ("Закрито", "Скасовано")]
            closed_permits = [p for p in visible_permits if p["Статус"] == "Закрито"]
            overdue_permits = [
                p for p in active_permits
                if datetime.datetime.strptime(p["Термін дії до"], "%d.%m.%Y %H:%M") < datetime.datetime.now()
            ]

            pk1, pk2, pk3, pk4 = st.columns(4)
            pk1.metric("📄 Всього нарядів в архіві", len(visible_permits))
            pk2.metric("🟡 Активних (не закрито)", len(active_permits))
            pk3.metric("✅ Закрито", len(closed_permits))
            pk4.metric("🚨 Прострочено термін дії", len(overdue_permits), delta_color="inverse")

            if overdue_permits:
                st.error(
                    "🚨 Прострочено термін дії наряду-допуску на об'єктах: "
                    + ", ".join(sorted(set(p["Об'єкт"] for p in overdue_permits)))
                    + ". Наряд необхідно негайно продовжити або закрити."
                )

            st.markdown("---")

            # ── Форма створення нового наряду-допуску (диспетчер/адмін) ──
            if can_issue_permits:
                with st.expander("➕ Оформити новий наряд-допуск", expanded=False):
                    # бригада — ПОЗА формою: склад та керівник залежать від неї й мають оновлюватись одразу
                    permit_brigade = st.selectbox("Бригада-виконавець:", BRIGADE_NAMES, key="permit_brigade")
                    roster_for_brigade = [e for e in EMPLOYEE_ROSTER if e["brigade"] == permit_brigade]
                    with st.form("new_permit_form", clear_on_submit=True):
                        pf1, pf2 = st.columns(2)
                        permit_object = pf1.selectbox("Об'єкт мережі:", [o["name"] for o in st.session_state.objects], key="permit_object")
                        permit_worktype = pf2.selectbox("Вид робіт:", PERMIT_WORK_TYPES, key="permit_worktype")

                        pf4, pf5 = st.columns(2)
                        leader_options = [e["name"] for e in roster_for_brigade] or [""]
                        permit_leader = pf4.selectbox("Відповідальний керівник робіт:", leader_options,
                                                       key=f"permit_leader_{permit_brigade}")
                        permit_admitter = pf5.text_input("Допускач (видає наряд):", value=current_user["display_name"], key="permit_admitter")

                        permit_crew = st.multiselect(
                            "Склад бригади:", [e["name"] for e in roster_for_brigade],
                            default=[e["name"] for e in roster_for_brigade], key=f"permit_crew_{permit_brigade}"
                        )
                        permit_task = st.text_area("Зміст завдання:", height=80,
                                                    placeholder="напр. Планове ТО силового трансформатора, заміна ізоляторів...")
                        permit_safety_measures = st.text_area(
                            "Заходи безпеки перед початком робіт:", height=80,
                            value="Заземлення встановлено, знято напругу, вивішено плакати безпеки, огороджено робочу зону.",
                        )
                        permit_special = st.text_input("Особливі умови (необов'язково):", value="—")

                        pf6, pf7 = st.columns(2)
                        permit_validity_days = pf6.number_input("Термін дії наряду, днів:", min_value=1, max_value=15, value=1, key="permit_validity")
                        permit_signed_by_admitter = pf7.checkbox("✅ Допускач підписує наряд (ЕЦП)", value=True)

                        permit_submitted = st.form_submit_button("📄 Оформити та погодити наряд-допуск", type="primary", use_container_width=True)

                        if permit_submitted:
                            if not permit_task.strip():
                                st.error("❌ Вкажіть зміст завдання.")
                            elif not permit_crew:
                                st.error("❌ Вкажіть склад бригади.")
                            elif not permit_signed_by_admitter:
                                st.error("❌ Наряд не може бути оформлений без підпису допускача.")
                            else:
                                st.session_state.permit_counter += 1
                                now_dt = datetime.datetime.now()
                                new_permit = {
                                    "id": f"PERMIT-{now_dt.year}{st.session_state.permit_counter:04d}",
                                    "Об'єкт": permit_object,
                                    "Вид робіт": permit_worktype,
                                    "Зміст завдання": permit_task.strip(),
                                    "Заходи безпеки": permit_safety_measures.strip(),
                                    "Особливі умови": permit_special.strip() or "—",
                                    "Відповідальний керівник робіт": permit_leader,
                                    "Допускач": permit_admitter.strip() or current_user["display_name"],
                                    "Бригада": permit_brigade,
                                    "Склад бригади": ", ".join(permit_crew),
                                    "Дата видачі": now_dt.strftime("%d.%m.%Y %H:%M"),
                                    "Термін дії до": (now_dt + datetime.timedelta(days=int(permit_validity_days))).strftime("%d.%m.%Y %H:%M"),
                                    "Статус": "Погоджено диспетчером",
                                    "Підпис допускача": True,
                                    "Підпис керівника робіт": False,
                                    "Підпис бригадира (отримання)": False,
                                    "Дата закриття": None,
                                    "Звіт про виконання": "",
                                    "Створив": current_user["display_name"],
                                    "_created_dt": now_dt,
                                }
                                st.session_state.permits.insert(0, new_permit)
                                st.session_state.log_data.insert(0, {
                                    "Час": now_dt.strftime("%d.%m %H:%M"), "Тип": "Інспекція",
                                    "Об'єкт": permit_object,
                                    "Опис": f"[{current_user['display_name']}] 📄 Оформлено наряд-допуск {new_permit['id']} ({permit_worktype}) для {permit_brigade}. Погоджено, підпис допускача проставлено.",
                                    "Критичність": "Висока",
                                })
                                st.success(f"✅ Наряд-допуск {new_permit['id']} оформлено та погоджено!")
                                st.rerun()

            st.markdown("#### 📂 Реєстр нарядів-допусків")
            flt_pm1, flt_pm2, flt_pm3 = st.columns(3)
            f_permit_status = flt_pm1.selectbox("Статус:", ["Усі"] + PERMIT_STATUS_FLOW, key="f_permit_status")
            f_permit_brigade = flt_pm2.selectbox("Бригада:", ["Усі"] + BRIGADE_NAMES, key="f_permit_brigade")
            f_permit_search = flt_pm3.text_input("🔍 Пошук за об'єктом:", key="f_permit_search")

            permits_filtered = visible_permits
            if f_permit_status != "Усі":
                permits_filtered = [p for p in permits_filtered if p["Статус"] == f_permit_status]
            if f_permit_brigade != "Усі":
                permits_filtered = [p for p in permits_filtered if p["Бригада"] == f_permit_brigade]
            if f_permit_search.strip():
                q = f_permit_search.strip().lower()
                permits_filtered = [p for p in permits_filtered if q in p["Об'єкт"].lower()]

            st.caption(f"Знайдено: {len(permits_filtered)} із {len(visible_permits)} нарядів")

            for permit in permits_filtered:
                status_color = get_permit_status_color(permit["Статус"])
                is_overdue = (
                    permit["Статус"] not in ("Закрито", "Скасовано")
                    and datetime.datetime.strptime(permit["Термін дії до"], "%d.%m.%Y %H:%M") < datetime.datetime.now()
                )
                with st.container(border=True):
                    hp1, hp2, hp3 = st.columns([2.2, 1.2, 1])
                    _permit_obj_name = permit["Об'єкт"]
                    hp1.markdown(f"**{permit['id']} — {_permit_obj_name}** · {permit['Вид робіт']}")
                    hp2.markdown(f"<span style='color:{status_color};font-weight:700'>{esc(permit['Статус'])}</span>", unsafe_allow_html=True)
                    if is_overdue:
                        hp3.markdown("<span style='color:#ef4444;font-weight:700'>🚨 Прострочено</span>", unsafe_allow_html=True)
                    else:
                        hp3.caption(f"До: {permit['Термін дії до']}")

                    st.caption(
                        f"🪖 Бригада: {permit['Бригада']} · 👷 Керівник робіт: {permit['Відповідальний керівник робіт']} · "
                        f"✍️ Допускач: {permit['Допускач']} · 🕐 Видано: {permit['Дата видачі']}"
                    )
                    st.write(f"**Зміст завдання:** {permit['Зміст завдання']}")
                    st.caption(f"🦺 Заходи безпеки: {permit['Заходи безпеки']}")
                    if permit["Особливі умови"] and permit["Особливі умови"] != "—":
                        st.caption(f"⚠️ Особливі умови: {permit['Особливі умови']}")
                    st.caption(f"👥 Склад бригади: {permit['Склад бригади']}")

                    # ── Індикатори підписів ──
                    sig1, sig2, sig3 = st.columns(3)
                    sig1.markdown(f"{'✅' if permit['Підпис допускача'] else '⬜'} Підпис допускача")
                    sig2.markdown(f"{'✅' if permit['Підпис керівника робіт'] else '⬜'} Підпис керівника робіт")
                    sig3.markdown(f"{'✅' if permit['Підпис бригадира (отримання)'] else '⬜'} Підпис бригадира (отримання)")

                    if permit["Статус"] == "Закрито":
                        st.success(f"✅ Закрито {permit['Дата закриття']}. Звіт: {permit['Звіт про виконання']}")

                    # ── Дії за станом workflow ──
                    if can_issue_permits and permit["Статус"] == "Погоджено диспетчером":
                        ac1, ac2 = st.columns(2)
                        if ac1.button("📲 Видати бригаді (підпис керівника робіт)", key=f"issue_{permit['id']}", use_container_width=True):
                            permit["Статус"] = "Видано бригаді"
                            permit["Підпис керівника робіт"] = True
                            now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                            st.session_state.log_data.insert(0, {
                                "Час": now_str, "Тип": "Інспекція", "Об'єкт": permit["Об'єкт"],
                                "Опис": f"[{current_user['display_name']}] 📄 Наряд-допуск {permit['id']} видано бригаді {permit['Бригада']}. Підпис керівника робіт проставлено.",
                                "Критичність": "Висока",
                            })
                            st.toast(f"✅ Наряд {permit['id']} видано бригаді.")
                            st.rerun()
                        if ac2.button("⛔ Скасувати наряд", key=f"cancel_{permit['id']}", use_container_width=True):
                            permit["Статус"] = "Скасовано"
                            st.rerun()

                    elif permit["Статус"] == "Видано бригаді":
                        if is_brigade_doc and permit["Бригада"] == current_user["subdivision"]:
                            if st.button("✍️ Прийняти наряд (підпис бригадира про отримання)", key=f"accept_{permit['id']}", use_container_width=True):
                                permit["Статус"] = "У виконанні"
                                permit["Підпис бригадира (отримання)"] = True
                                now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                                st.session_state.log_data.insert(0, {
                                    "Час": now_str, "Тип": "Інспекція", "Об'єкт": permit["Об'єкт"],
                                    "Опис": f"[{current_user['display_name']}] 📄 Бригада {permit['Бригада']} прийняла наряд-допуск {permit['id']} до виконання (допуск на робоче місце).",
                                    "Критичність": "Висока",
                                })
                                st.toast(f"✅ Наряд {permit['id']} прийнято бригадою.")
                                st.rerun()
                        elif can_issue_permits:
                            st.caption("⏳ Очікує підтвердження допуску бригадиром на робочому місці.")

                    elif permit["Статус"] == "У виконанні":
                        if (is_brigade_doc and permit["Бригада"] == current_user["subdivision"]) or can_issue_permits:
                            with st.form(f"close_permit_form_{permit['id']}"):
                                close_report = st.text_area(
                                    "Звіт про виконання робіт:", height=70,
                                    placeholder="Роботи виконано в повному обсязі, зауважень немає...",
                                    key=f"close_report_{permit['id']}"
                                )
                                close_confirm = st.checkbox(
                                    "✅ Підтверджую завершення робіт, зняття огороджень і плакатів, виведення бригади (закриття наряду)",
                                    key=f"close_confirm_{permit['id']}"
                                )
                                close_submitted = st.form_submit_button("🔒 Закрити наряд-допуск", type="primary", use_container_width=True)
                                if close_submitted:
                                    if not close_confirm:
                                        st.error("❌ Підтвердіть завершення робіт перед закриттям наряду.")
                                    elif not close_report.strip():
                                        st.error("❌ Введіть звіт про виконані роботи.")
                                    else:
                                        now_dt2 = datetime.datetime.now()
                                        permit["Статус"] = "Закрито"
                                        permit["Дата закриття"] = now_dt2.strftime("%d.%m.%Y %H:%M")
                                        permit["Звіт про виконання"] = close_report.strip()
                                        st.session_state.log_data.insert(0, {
                                            "Час": now_dt2.strftime("%d.%m %H:%M"), "Тип": "Планове ТО" if "Планове" in permit["Вид робіт"] else "Ремонт",
                                            "Об'єкт": permit["Об'єкт"],
                                            "Опис": f"[{current_user['display_name']}] 🔒 Наряд-допуск {permit['id']} закрито. Звіт: {close_report.strip()}",
                                            "Критичність": "Низька",
                                        })
                                        st.success(f"✅ Наряд-допуск {permit['id']} закрито та заархівовано.")
                                        st.rerun()

                    # ── Друк / архівний PDF-подібний текстовий бланк ──
                    _permit_obj_name = permit["Об'єкт"]
                    permit_doc_text = (
                        f"НАРЯД-ДОПУСК № {permit['id']}\n"
                        f"на проведення робіт в електроустановках (форма відповідно до вимог Держпраці)\n"
                        f"{'='*60}\n"
                        f"Об'єкт: {_permit_obj_name}\n"
                        f"Вид робіт: {permit['Вид робіт']}\n"
                        f"Зміст завдання: {permit['Зміст завдання']}\n"
                        f"Заходи безпеки: {permit['Заходи безпеки']}\n"
                        f"Особливі умови: {permit['Особливі умови']}\n"
                        f"{'-'*60}\n"
                        f"Відповідальний керівник робіт: {permit['Відповідальний керівник робіт']}\n"
                        f"Допускач (видав наряд): {permit['Допускач']}\n"
                        f"Бригада-виконавець: {permit['Бригада']}\n"
                        f"Склад бригади: {permit['Склад бригади']}\n"
                        f"{'-'*60}\n"
                        f"Дата видачі: {permit['Дата видачі']}\n"
                        f"Термін дії до: {permit['Термін дії до']}\n"
                        f"Статус: {permit['Статус']}\n"
                        f"Підпис допускача: {'ПІДПИСАНО' if permit['Підпис допускача'] else 'не підписано'}\n"
                        f"Підпис керівника робіт: {'ПІДПИСАНО' if permit['Підпис керівника робіт'] else 'не підписано'}\n"
                        f"Підпис бригадира (отримання): {'ПІДПИСАНО' if permit['Підпис бригадира (отримання)'] else 'не підписано'}\n"
                        + (f"Дата закриття: {permit['Дата закриття']}\nЗвіт про виконання: {permit['Звіт про виконання']}\n" if permit["Дата закриття"] else "")
                        + f"{'='*60}\n"
                        f"Створив у системі: {permit['Створив']}\n"
                        f"Згенеровано електронним архівом ГІС ДС АТ «Вінницяобленерго».\n"
                    )
                    st.download_button(
                        "📄 Завантажити бланк наряду (.txt)", data=permit_doc_text,
                        file_name=f"{permit['id']}.txt", mime="text/plain",
                        key=f"dl_permit_{permit['id']}", use_container_width=True
                    )

            # ── Експорт повного реєстру ──
            if can_issue_permits and visible_permits:
                st.markdown("---")
                permits_export_df = pd.DataFrame([{k: v for k, v in p.items() if k != "_created_dt"} for p in visible_permits])
                st.download_button(
                    "📥 Завантажити повний реєстр нарядів-допусків (.csv)",
                    data=to_csv_bytes(permits_export_df),
                    file_name="permits_archive.csv", mime="text/csv"
                )

            with st.expander("ℹ️ Про життєвий цикл наряду-допуску"):
                st.markdown("""
                * **Чернетка → Погоджено диспетчером:** наряд оформлюється диспетчером/адміністратором
                  та одразу підписується допускачем (ЕЦП).
                * **Погоджено → Видано бригаді:** відповідальний керівник робіт підписує наряд, підтверджуючи
                  готовність технічних заходів (заземлення, огородження, плакати безпеки).
                * **Видано бригаді → У виконанні:** бригадир на місці підписує допуск до роботи —
                  фіксується фактичний початок робіт під наглядом.
                * **У виконанні → Закрито:** після завершення робіт складається звіт, знімаються огородження,
                  і наряд закривається — з цього моменту він переходить в архів (незмінний запис).
                * Прострочення терміну дії наряду (за замовчуванням — до 15 днів, типово 1 добу) підсвічується
                  системою червоним кольором і потребує негайного продовження або закриття.
                """)

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 2: Бібліотека нормативної документації
        # ─────────────────────────────────────────────────────
        with doc_tab2:
            st.markdown("### 📚 Бібліотека нормативної документації (ПУЕ / ПТЕ / ПТБ)")
            st.caption(
                "Вбудована довідкова база ключових положень правил улаштування електроустановок (ПУЕ), "
                "правил технічної експлуатації (ПТЕ) та правил технічної безпеки (ПТБ) — для швидкого "
                "пошуку диспетчером під час прийняття оперативних рішень."
            )

            lib_col1, lib_col2, lib_col3 = st.columns([1, 1, 2])
            f_lib_code = lib_col1.selectbox("Документ:", ["Усі"] + NORMATIVE_CODES, key="f_lib_code")
            all_tags = sorted(set(tag for d in NORMATIVE_LIBRARY for tag in d["теги"]))
            f_lib_tag = lib_col2.selectbox("Тема:", ["Усі"] + all_tags, key="f_lib_tag")
            f_lib_search = lib_col3.text_input("🔍 Пошук за ключовим словом (розділ, назва, текст):", key="f_lib_search")

            lib_filtered = NORMATIVE_LIBRARY
            if f_lib_code != "Усі":
                lib_filtered = [d for d in lib_filtered if d["код"] == f_lib_code]
            if f_lib_tag != "Усі":
                lib_filtered = [d for d in lib_filtered if f_lib_tag in d["теги"]]
            if f_lib_search.strip():
                q = f_lib_search.strip().lower()
                lib_filtered = [
                    d for d in lib_filtered
                    if q in d["назва"].lower() or q in d["текст"].lower() or q in d["розділ"].lower()
                    or any(q in t.lower() for t in d["теги"])
                ]

            st.caption(f"Знайдено: {len(lib_filtered)} із {len(NORMATIVE_LIBRARY)} положень")

            doc_badge_colors = {"ПУЕ": "#38bdf8", "ПТЕ": "#a855f7", "ПТБ": "#ef4444"}
            if lib_filtered:
                for item in lib_filtered:
                    badge_color = doc_badge_colors.get(item["код"], "#64748b")
                    with st.container(border=True):
                        st.markdown(
                            f"<span style='background:{badge_color};color:#fff;border-radius:4px;"
                            f"padding:2px 9px;font-size:0.78rem;font-weight:700;'>{item['код']} · п. {item['розділ']}</span>"
                            f"&nbsp;&nbsp;**{item['назва']}**",
                            unsafe_allow_html=True
                        )
                        st.write(item["текст"])
                        st.caption("🏷️ " + ", ".join(item["теги"]))
            else:
                st.info("За вказаними умовами пошуку положень не знайдено. Спробуйте змінити фільтри.")

            st.markdown("---")
            lib_export_df = pd.DataFrame([{
                "Документ": d["код"], "Розділ": d["розділ"], "Назва": d["назва"],
                "Текст": d["текст"], "Теги": ", ".join(d["теги"]),
            } for d in NORMATIVE_LIBRARY])
            st.download_button(
                "📥 Завантажити повну бібліотеку НД (.csv)",
                data=to_csv_bytes(lib_export_df),
                file_name="normative_library.csv", mime="text/csv"
            )

            with st.expander("ℹ️ Про бібліотеку нормативної документації"):
                st.markdown("""
                * Бібліотека містить витяги ключових положень **ПУЕ** (Правила улаштування електроустановок),
                  **ПТЕ** (Правила технічної експлуатації електроустановок споживачів) та **ПТБ**
                  (Правила технічної безпеки під час експлуатації електроустановок).
                * Використовуйте пошук за документом, темою (тегом) або довільним ключовим словом —
                  система шукає одночасно по розділу, назві, тексту та тегах положення.
                * Це довідковий інструмент для швидкої орієнтації диспетчера; для остаточного застосування
                  норм слід звертатися до чинної редакції офіційних текстів правил.
                """)

# ==========================================
# ⚡ ВКЛАДКА: ВЗАЄМОДІЯ З УКРЕНЕРГО (СИСТЕМНИЙ ОПЕРАТОР)
# ==========================================
if "ukrenergo" in tab_map:
    with tab_map["ukrenergo"]:
        st.title("⚡ Взаємодія з Укренерго — системний оператор")
        st.caption(
            "Диспетчерські команди вищого рівня: графіки погодинних відключень (ГПВ) від НЕК «Укренерго» "
            "та перелік об'єктів аварійної броні, які не підлягають відключенню за жодних обставин."
        )

        can_manage_ukrenergo = user_role in ("dispatcher", "admin")

        ukr_tab1, ukr_tab2 = st.tabs(["📅 Графіки погодинних відключень (ГПВ)", "🏥 Аварійна броня"])

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 1: ГПВ
        # ─────────────────────────────────────────────────────
        with ukr_tab1:
            st.markdown("### 📅 Графік погодинних відключень (ГПВ)")

            gk1, gk2, gk3 = st.columns(3)
            gk1.metric("⚠️ Поточний рівень обмеження", st.session_state.gpv_current_level)
            gk2.metric("🕐 Востаннє оновлено", st.session_state.gpv_last_update["Час"])
            gk3.metric("✍️ Ким внесено", st.session_state.gpv_last_update["Ким внесено"])

            if st.session_state.gpv_current_level == "Рівень не застосовується":
                st.success("✅ Обмежень немає — графік погодинних відключень наразі не застосовується.")
            else:
                st.warning(
                    f"⚠️ Діє **{st.session_state.gpv_current_level}** обмеження споживання за розпорядженням "
                    "НЕК «Укренерго». Черги вимикаються згідно з графіком нижче."
                )

            if can_manage_ukrenergo:
                st.markdown("---")
                st.markdown("#### 📥 Завантажити новий графік від Укренерго")
                with st.form("gpv_upload_form"):
                    ug1, ug2 = st.columns(2)
                    new_level = ug1.selectbox("Рівень обмеження (розпорядження Укренерго):", GPV_RESTRICTION_LEVELS,
                                               index=GPV_RESTRICTION_LEVELS.index(st.session_state.gpv_current_level))
                    gpv_file = ug2.file_uploader("Файл ГПВ від Укренерго (довідково, .csv/.pdf):", type=["csv", "pdf"], key="gpv_file")
                    gpv_submitted = st.form_submit_button("📥 Застосувати графік", type="primary", use_container_width=True)
                    if gpv_submitted:
                        st.session_state.gpv_current_level = new_level
                        st.session_state.gpv_schedule = generate_gpv_schedule(GPV_RESTRICTION_LEVELS.index(new_level))
                        now_dt = datetime.datetime.now()
                        update_entry = {
                            "Час": now_dt.strftime("%d.%m.%Y %H:%M"),
                            "Джерело": "НЕК «Укренерго» — офіційне диспетчерське розпорядження"
                                       + (f" (файл: {gpv_file.name})" if gpv_file is not None else ""),
                            "Ким внесено": current_user["display_name"],
                        }
                        st.session_state.gpv_last_update = update_entry
                        st.session_state.gpv_update_log.insert(0, dict(update_entry, Рівень=new_level))
                        st.session_state.log_data.insert(0, {
                            "Час": now_dt.strftime("%d.%m %H:%M"), "Тип": "Інспекція",
                            "Об'єкт": "ГПВ (Укренерго)",
                            "Опис": f"[{current_user['display_name']}] ⚡ Застосовано новий графік ГПВ від Укренерго: {new_level}.",
                            "Критичність": "Висока" if new_level != "Рівень не застосовується" else "Низька",
                        })
                        st.session_state.notification_counter += 1
                        st.session_state.notifications.insert(0, {
                            "id": f"NOTICE-{st.session_state.notification_counter}",
                            "Час": now_dt.strftime("%d.%m.%Y %H:%M"),
                            "_dt": now_dt,
                            "Відправник": current_user["display_name"],
                            "Отримувач": "Усі бригади",
                            "Пріоритет": "🔴 Термінове",
                            "Канал": "📲✉️ Push + SMS",
                            "Тема": "Зміна графіка ГПВ (Укренерго)",
                            "Повідомлення": f"Укренерго ввело «{new_level}» обмеження. Перевірте актуальний графік ГПВ перед виїздом на об'єкти.",
                            "Статус": "Доставлено",
                            "Прочитано_ким": [],
                        })
                        st.success(f"✅ Графік ГПВ оновлено: {new_level}. Дані розіслано бригадам.")
                        st.rerun()
                st.caption("ℹ️ Графік генерується за обраним рівнем обмеження; завантажений файл лише фіксується в історії (автоматичний розбір файлу не реалізовано).")

            st.markdown("#### 🗓️ Матриця відключень по чергах (сьогодні)")
            hours_labels = [f"{h:02d}" for h in range(24)]
            matrix_rows = []
            for q in GPV_QUEUES:
                sched = st.session_state.gpv_schedule[q]
                matrix_rows.append({"Черга": q, **{hours_labels[h]: ("🟢" if sched[h] else "🔴") for h in range(24)}})
            matrix_df = pd.DataFrame(matrix_rows).set_index("Черга")
            st.dataframe(matrix_df, use_container_width=True)
            st.caption("🟢 — напруга є · 🔴 — відключення за графіком. Кожна колонка — година доби (00–23).")

            st.markdown("---")
            st.markdown("#### 🔍 Пошук черги відключення за адресою споживача")
            addr_query = st.text_input("Адреса або назва вулиці:", placeholder="напр. вул. Соборна")
            if addr_query.strip():
                found_queue = get_queue_for_address(addr_query)
                if found_queue:
                    off_hours = get_off_hours_for_queue(found_queue)
                    off_ranges = ", ".join(f"{h:02d}:00–{(h+1)%24:02d}:00" for h in off_hours) if off_hours else "немає відключень"
                    st.success(f"📍 Адреса належить до **черги {found_queue}**.")
                    st.info(f"⏱️ Сьогоднішні відключення для черги {found_queue}: **{off_ranges}**.")
                    notify_text = (
                        f"Шановний споживачу! За розпорядженням НЕК «Укренерго» діє {st.session_state.gpv_current_level}. "
                        f"Ваша адреса належить до черги {found_queue}. Заплановані відключення сьогодні: {off_ranges}. "
                        f"АТ «Вінницяобленерго»."
                    )
                    st.markdown("**📨 Текст SMS/push-повідомлення для споживача:**")
                    st.code(notify_text, language=None)
                else:
                    st.warning("⚠️ Адресу не знайдено в демонстраційній базі прив'язки до черг ГПВ. Спробуйте іншу вулицю (напр. Київська, Соборна, Замостянська, Героїв Майдану, Центральна, Шевченка, Незалежності, Миру).")

            with st.expander("🕓 Історія оновлень графіків ГПВ"):
                if st.session_state.gpv_update_log:
                    st.dataframe(pd.DataFrame(st.session_state.gpv_update_log), use_container_width=True, hide_index=True)
                else:
                    st.caption("Історія порожня.")

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 2: Аварійна броня
        # ─────────────────────────────────────────────────────
        with ukr_tab2:
            st.markdown("### 🏥 Аварійна броня — об'єкти критичної інфраструктури")
            st.caption(
                "Лікарні, водоканали та інші об'єкти життєзабезпечення, які НЕ підлягають відключенню "
                "за жодних обставин — незалежно від рівня обмеження ГПВ чи аварійної ситуації."
            )

            facilities = st.session_state.protected_facilities
            fk1, fk2, fk3 = st.columns(3)
            fk1.metric("🏥 Об'єктів аварійної броні", len(facilities))
            fk2.metric("🩺 1 категорія (життєзабезпечення)", sum(1 for f in facilities if f["category"] == PROTECTED_FACILITY_CATEGORIES[0]))
            fk3.metric("🏛️ 2 категорія (соц. важливі)", sum(1 for f in facilities if f["category"] == PROTECTED_FACILITY_CATEGORIES[1]))

            st.error("❗ Об'єкти нижче ЗАБОРОНЕНО включати до жодної черги ГПВ та відключати дистанційно без спеціального дозволу керівництва.")

            if FOLIUM_AVAILABLE:
                shield_map = build_folium_map(st.session_state.objects, ["Об'єкти", "Аварійна броня"])
                st_folium(shield_map, use_container_width=True, height=460, returned_objects=[], key="shield_map")
            else:
                st.warning("⚠️ Бібліотеки `folium` та `streamlit-folium` не встановлені.")

            st.markdown("#### 📋 Реєстр об'єктів аварійної броні")
            f_cat = st.selectbox("Фільтр за категорією:", ["Усі"] + PROTECTED_FACILITY_CATEGORIES, key="f_shield_cat")
            facilities_filtered = facilities if f_cat == "Усі" else [f for f in facilities if f["category"] == f_cat]
            facilities_df = pd.DataFrame([{
                "Назва": f["name"], "Категорія": f["category"], "Адреса": f["address"],
                "СО": f["subdivision"], "Контакт": f["contact"],
            } for f in facilities_filtered])
            st.dataframe(facilities_df, use_container_width=True, hide_index=True)
            st.download_button("📥 Завантажити реєстр аварійної броні (.csv)",
                               data=to_csv_bytes(facilities_df),
                               file_name="protected_facilities.csv", mime="text/csv")

            if can_manage_ukrenergo:
                st.markdown("---")
                st.markdown("#### ➕ Додати об'єкт до аварійної броні")
                with st.form("add_protected_facility_form", clear_on_submit=True):
                    pf1, pf2 = st.columns(2)
                    pf_name = pf1.text_input("Назва об'єкта:", placeholder="напр. Міська поліклініка №3")
                    pf_category = pf2.selectbox("Категорія:", PROTECTED_FACILITY_CATEGORIES)
                    pf3, pf4 = st.columns(2)
                    pf_address = pf3.text_input("Адреса:")
                    pf_subdivision = pf4.selectbox("Структурна одиниця (СО):", list(st.session_state.org_structure.keys()))
                    pf5, pf6, pf7 = st.columns(3)
                    pf_contact = pf5.text_input("Контактний телефон:", placeholder="+380...")
                    pf_lat = pf6.number_input("Широта (N):", value=49.2331, format="%.5f", step=0.0001)
                    pf_lon = pf7.number_input("Довгота (E):", value=28.4682, format="%.5f", step=0.0001)
                    pf_submitted = st.form_submit_button("➕ Додати до аварійної броні", type="primary", use_container_width=True)
                    if pf_submitted:
                        if not pf_name.strip():
                            st.error("❌ Вкажіть назву об'єкта.")
                        else:
                            st.session_state.protected_facility_counter += 1
                            st.session_state.protected_facilities.append({
                                "id": f"PF-{st.session_state.protected_facility_counter:04d}",
                                "name": pf_name.strip(), "category": pf_category,
                                "address": pf_address.strip() or "Не вказано", "subdivision": pf_subdivision,
                                "contact": pf_contact.strip() or "Не вказано",
                                "latitude": round(float(pf_lat), 5), "longitude": round(float(pf_lon), 5),
                            })
                            now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                            st.session_state.log_data.insert(0, {
                                "Час": now_str, "Тип": "Інспекція",
                                "Об'єкт": pf_name.strip(),
                                "Опис": f"[{current_user['display_name']}] 🏥 Об'єкт «{pf_name.strip()}» внесено до аварійної броні ({pf_category}). Відключення заборонено.",
                                "Критичність": "Висока",
                            })
                            st.success(f"✅ Об'єкт «{pf_name.strip()}» додано до аварійної броні.")
                            st.rerun()

# ==========================================
# 🎓 ВКЛАДКА: НАВЧАННЯ ТА ТЕСТУВАННЯ (LMS)
# ==========================================
def _clear_lms_answers():
    """Скидає збережені відповіді радіо-кнопок, щоб новий тест не показував відповіді попереднього."""
    for k in [k for k in st.session_state.keys() if str(k).startswith("lms_answer_")]:
        st.session_state.pop(k, None)

if "lms" in tab_map:
    with tab_map["lms"]:
        st.title("🎓 Навчання та Тестування — LMS")
        st.caption(
            "Щорічна перевірка знань працівників бригад з ПТБ, ПЕЕ, пожежної безпеки та домедичної "
            f"допомоги. Прохідний бал — {LMS_PASS_THRESHOLD_PCT}%. Атестація дійсна "
            f"{LMS_CERT_VALIDITY_DAYS // 365} рік із дати успішного складання."
        )

        lms_tab1, lms_tab2 = st.tabs(["📝 Пройти тест", "📊 Результати та атестація"])

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 1: Пройти тест
        # ─────────────────────────────────────────────────────
        with lms_tab1:
            st.markdown("### 📝 Тестування знань з охорони праці")

            if st.session_state.lms_current_test is None:
                if user_role == "brigade":
                    roster_options = [e for e in EMPLOYEE_ROSTER if e["brigade"] == current_user["subdivision"]]
                else:
                    roster_options = EMPLOYEE_ROSTER

                if not roster_options:
                    st.info("Немає працівників, доступних для тестування у вашому підрозділі.")
                else:
                    ts1, ts2 = st.columns(2)
                    emp_labels = [f"{e['name']} ({e['position']}, {e['brigade']})" for e in roster_options]
                    emp_choice = ts1.selectbox("Працівник:", emp_labels, key="lms_emp_choice")
                    selected_emp = roster_options[emp_labels.index(emp_choice)]
                    topic_choice = ts2.selectbox("Тема тесту:", ["Змішана (усі теми)"] + LMS_TOPICS, key="lms_topic_choice")

                    cert_label, cert_color, cert_days = get_certification_status(selected_emp["id"])
                    days_suffix = f" (залишилось {cert_days} дн.)" if cert_days is not None and cert_days >= 0 else (
                        f" (прострочено на {abs(cert_days)} дн.)" if cert_days is not None else ""
                    )
                    st.markdown(
                        f"**Поточний статус атестації:** "
                        f"<span style='color:{cert_color};font-weight:bold'>{esc(cert_label)}</span>{days_suffix}",
                        unsafe_allow_html=True
                    )

                    if st.button("🎯 Розпочати тест", type="primary", use_container_width=True):
                        pool = LMS_QUESTION_BANK if topic_choice == "Змішана (усі теми)" else [
                            q for q in LMS_QUESTION_BANK if q["topic"] == topic_choice
                        ]
                        n = min(LMS_TEST_QUESTIONS_COUNT, len(pool))
                        selected_questions = []
                        for q in _sys_rnd.sample(pool, n):
                            # перемішуємо варіанти, щоб правильна відповідь не стояла завжди на одному місці
                            opts = list(q["options"])
                            correct_text = opts[q["correct"]]
                            _sys_rnd.shuffle(opts)
                            selected_questions.append({**q, "options": opts, "correct": opts.index(correct_text)})
                        _clear_lms_answers()
                        st.session_state.lms_current_test = {
                            "employee_id": selected_emp["id"], "employee_name": selected_emp["name"],
                            "brigade": selected_emp["brigade"], "topic": topic_choice,
                            "questions": selected_questions,
                        }
                        st.rerun()
            else:
                test = st.session_state.lms_current_test
                st.info(
                    f"🧑‍🔧 Працівник: **{test['employee_name']}** ({test['brigade']}) · "
                    f"Тема: **{test['topic']}** · Питань: {len(test['questions'])}"
                )
                with st.form("lms_test_form"):
                    answers = {}
                    for i, q in enumerate(test["questions"]):
                        st.markdown(f"**{i + 1}. {q['question']}**")
                        answers[q["id"]] = st.radio(
                            f"Варіант відповіді на питання {i + 1}:", q["options"],
                            key=f"lms_answer_{q['id']}", label_visibility="collapsed", index=None
                        )
                        st.markdown("")
                    col_submit, col_cancel = st.columns(2)
                    test_submitted = col_submit.form_submit_button(
                        "✅ Завершити тест і надіслати відповіді", type="primary", use_container_width=True
                    )
                    test_cancelled = col_cancel.form_submit_button("❌ Скасувати тест", use_container_width=True)

                if test_cancelled:
                    _clear_lms_answers()
                    st.session_state.lms_current_test = None
                    st.rerun()

                if test_submitted:
                    unanswered = [i + 1 for i, q in enumerate(test["questions"]) if answers[q["id"]] is None]
                    if unanswered:
                        st.error(
                            "❌ Дайте відповідь на всі питання перед завершенням тесту "
                            f"(не відповіли на: {', '.join(map(str, unanswered))})."
                        )
                    else:
                        correct_count = sum(
                            1 for q in test["questions"]
                            if q["options"].index(answers[q["id"]]) == q["correct"]
                        )
                        total = len(test["questions"])
                        score_pct = round(correct_count / total * 100)
                        passed = score_pct >= LMS_PASS_THRESHOLD_PCT

                        st.session_state.lms_test_counter += 1
                        now_dt = datetime.datetime.now()
                        st.session_state.lms_test_attempts.insert(0, {
                            "id": f"LMS-{st.session_state.lms_test_counter:04d}",
                            "employee_id": test["employee_id"], "employee_name": test["employee_name"],
                            "brigade": test["brigade"], "topic": test["topic"],
                            "Дата": now_dt.strftime("%d.%m.%Y"), "_dt": now_dt,
                            "correct_count": correct_count, "total_count": total,
                            "score_pct": score_pct, "passed": passed,
                        })
                        st.session_state.log_data.insert(0, {
                            "Час": now_dt.strftime("%d.%m %H:%M"), "Тип": "Інспекція",
                            "Об'єкт": f"Атестація: {test['employee_name']}",
                            "Опис": (
                                f"[{current_user['display_name']}] 🎓 {test['employee_name']} ({test['brigade']}) "
                                f"пройшов тест «{test['topic']}»: {correct_count}/{total} ({score_pct}%) — "
                                f"{'СКЛАДЕНО' if passed else 'НЕ СКЛАДЕНО'}."
                            ),
                            "Критичність": "Низька" if passed else "Висока",
                        })
                        _clear_lms_answers()
                        st.session_state.lms_current_test = None

                        if passed:
                            st.success(
                                f"🎉 Тест складено! Результат: {correct_count}/{total} ({score_pct}%). "
                                f"Атестація дійсна {LMS_CERT_VALIDITY_DAYS} днів від сьогодні."
                            )
                            st.balloons()
                        else:
                            st.error(
                                f"❌ Тест не складено. Результат: {correct_count}/{total} ({score_pct}%). "
                                f"Потрібно набрати щонайменше {LMS_PASS_THRESHOLD_PCT}%. Спробуйте ще раз."
                            )

        # ─────────────────────────────────────────────────────
        # ПІДВКЛАДКА 2: Результати та атестація
        # ─────────────────────────────────────────────────────
        with lms_tab2:
            st.markdown("### 📊 Результати тестування та статус атестації")

            cert_rows = []
            for emp in EMPLOYEE_ROSTER:
                label, color, days_left = get_certification_status(emp["id"])
                latest = get_latest_passed_attempt(emp["id"])
                cert_rows.append({
                    "ПІБ": emp["name"], "Посада": emp["position"], "Бригада": emp["brigade"],
                    "Останній успішний тест": latest["Дата"] if latest else "—",
                    "Результат, %": latest["score_pct"] if latest else "—",
                    "Днів до переатестації": days_left if days_left is not None else "—",
                    "Статус": label,
                })

            atestated = sum(1 for r in cert_rows if r["Статус"] == "🟢 Атестований")
            expiring = sum(1 for r in cert_rows if r["Статус"] == "🟡 Термін спливає")
            overdue = sum(1 for r in cert_rows if r["Статус"] in ("🔴 Прострочено", "🔴 Не атестований"))

            lk1, lk2, lk3, lk4 = st.columns(4)
            lk1.metric("👷 Працівників на обліку", len(cert_rows))
            lk2.metric("🟢 Атестовано", atestated)
            lk3.metric("🟡 Термін спливає", expiring)
            lk4.metric("🔴 Не атестовано / прострочено", overdue, delta_color="inverse")

            if overdue:
                overdue_names = ", ".join(r["ПІБ"] for r in cert_rows if r["Статус"] in ("🔴 Прострочено", "🔴 Не атестований"))
                st.error(
                    f"🚨 Потребують негайного тестування: **{overdue_names}**. Допуск до самостійних робіт "
                    "під напругою без чинної атестації заборонено."
                )
            elif expiring:
                st.warning(f"⚠️ {expiring} працівник(ів) мають незабаром прострочену атестацію.")
            else:
                st.success("✅ Усі працівники атестовані.")

            def _color_cert_status(val):
                colors = {"🟢 Атестований": "#22c55e", "🟡 Термін спливає": "#f59e0b",
                          "🔴 Прострочено": "#ef4444", "🔴 Не атестований": "#ef4444"}
                return f"color: {colors.get(val, '#94a3b8')}; font-weight: bold"

            st.dataframe(style_map(pd.DataFrame(cert_rows).style, _color_cert_status, ["Статус"]),
                         use_container_width=True, hide_index=True)

            st.markdown("---")
            st.markdown("#### 📈 Середній бал за темами")
            topic_scores = {}
            for t in LMS_TOPICS + ["Змішана (усі теми)"]:
                attempts_t = [a["score_pct"] for a in st.session_state.lms_test_attempts if a["topic"] == t]
                if attempts_t:
                    topic_scores[t] = sum(attempts_t) / len(attempts_t)

            if topic_scores:
                fig_lms, ax_lms = plt.subplots(figsize=(8, 3.2))
                fig_lms.patch.set_facecolor("#0f172a")
                ax_lms.set_facecolor("#1e293b")
                bar_colors_lms = ["#22c55e" if v >= LMS_PASS_THRESHOLD_PCT else "#ef4444" for v in topic_scores.values()]
                bars_lms = ax_lms.bar(list(topic_scores.keys()), list(topic_scores.values()), color=bar_colors_lms, width=0.5, edgecolor="#0f172a")
                ax_lms.bar_label(bars_lms, fmt="%.0f%%", color="#e2e8f0", fontsize=9, padding=3)
                ax_lms.axhline(y=LMS_PASS_THRESHOLD_PCT, color="#94a3b8", linestyle="--", linewidth=1,
                               label=f"Поріг складання {LMS_PASS_THRESHOLD_PCT}%")
                ax_lms.set_ylabel("Середній бал, %", color="#64748b", fontsize=8)
                ax_lms.tick_params(colors="#94a3b8", labelsize=8)
                ax_lms.spines[:].set_color("#334155")
                ax_lms.legend(fontsize=7.5, facecolor="#1e293b", edgecolor="#334155", labelcolor="#cbd5e1")
                ax_lms.grid(True, alpha=0.1, color="#334155", axis="y")
                ax_lms.set_ylim(0, 105)
                plt.tight_layout()
                st.pyplot(fig_lms)
                plt.close(fig_lms)
            else:
                st.caption("Ще немає результатів тестування.")

            with st.expander("🕓 Історія всіх спроб тестування"):
                if st.session_state.lms_test_attempts:
                    hist_df = pd.DataFrame([{
                        "Працівник": a["employee_name"], "Бригада": a["brigade"], "Тема": a["topic"],
                        "Дата": a["Дата"], "Результат": f"{a['correct_count']}/{a['total_count']}",
                        "%": a["score_pct"], "Статус": "✅ Складено" if a["passed"] else "❌ Не складено",
                    } for a in st.session_state.lms_test_attempts])
                    st.dataframe(hist_df, use_container_width=True, hide_index=True)
                    st.download_button("📥 Завантажити історію тестування (.csv)",
                                       data=to_csv_bytes(hist_df),
                                       file_name="lms_test_history.csv", mime="text/csv")
                else:
                    st.caption("Історія порожня.")


if "geo_arrived" not in st.session_state:
    st.session_state.geo_arrived = False
if "geo_lat" not in st.session_state:
    st.session_state.geo_lat = None
if "geo_lon" not in st.session_state:
    st.session_state.geo_lon = None
if "geo_time" not in st.session_state:
    st.session_state.geo_time = ""
if "voice_transcript" not in st.session_state:
    st.session_state.voice_transcript = ""
if "uploaded_photos" not in st.session_state:
    st.session_state.uploaded_photos = []
if "camera_shots" not in st.session_state:
    st.session_state.camera_shots = []
if "photo_input_mode" not in st.session_state:
    st.session_state.photo_input_mode = "auto"

TP_TARGET = {"name": "ТП-Шаргород-100", "lat": 48.7364, "lon": 28.0822}

def haversine_km(lat1, lon1, lat2, lon2):
    import math
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat/2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

if "mobile" in tab_map:
    with tab_map["mobile"]:
        st.title("📱 Цифровий кабінет лінійної бригади")
        hdr1, hdr2, hdr3 = st.columns(3)
        hdr1.markdown(f"""
        <div style="background:#1e293b;border-radius:8px;padding:0.7rem 1rem;border:1px solid #334155;">
            <div style="color:#64748b;font-size:0.75rem;">👷 Оператор</div>
            <div style="color:#f1f5f9;font-weight:600;font-size:0.9rem;">{esc(current_user['display_name'])}</div>
            <div style="color:#94a3b8;font-size:0.75rem;">{esc(current_user['subdivision'])}</div>
        </div>""", unsafe_allow_html=True)
        geo_status_color = "#22c55e" if st.session_state.geo_arrived else "#f59e0b"
        geo_status_label = "📍 Прибуття зафіксовано" if st.session_state.geo_arrived else "⏳ Очікування прибуття"
        hdr2.markdown(f"""
        <div style="background:#1e293b;border-radius:8px;padding:0.7rem 1rem;border:1px solid #334155;">
            <div style="color:#64748b;font-size:0.75rem;">🛰️ GPS-статус</div>
            <div style="color:{geo_status_color};font-weight:600;font-size:0.9rem;">{geo_status_label}</div>
            <div style="color:#94a3b8;font-size:0.75rem;">{"%.4f° N, %.4f° E" % (st.session_state.geo_lat, st.session_state.geo_lon) if st.session_state.geo_lat else "Координати не визначено"}</div>
        </div>""", unsafe_allow_html=True)
        _hdr_photo_count = len(st.session_state.camera_shots) + len(st.session_state.uploaded_photos)
        hdr3.markdown(f"""
        <div style="background:#1e293b;border-radius:8px;padding:0.7rem 1rem;border:1px solid #334155;">
            <div style="color:#64748b;font-size:0.75rem;">📸 Фотозвіт</div>
            <div style="color:#60a5fa;font-weight:600;font-size:0.9rem;">{_hdr_photo_count} фото прикріплено</div>
            <div style="color:#94a3b8;font-size:0.75rem;">{"✅ Готово до відправки" if _hdr_photo_count > 0 else "Фото не додано"}</div>
        </div>""", unsafe_allow_html=True)
        st.markdown("<div style='margin-top:1rem'></div>", unsafe_allow_html=True)
        st.markdown("""
        <div style="background:#1e3a5f;border-radius:10px;padding:0.9rem 1.2rem;
                    border:1px solid #1e4f8a;margin-bottom:1rem;">
            <div style="color:#93c5fd;font-size:0.78rem;font-weight:600;letter-spacing:2px;text-transform:uppercase;">
                📋 Активний наряд-допуск
            </div>
            <div style="color:#f1f5f9;font-weight:700;font-size:1.05rem;margin-top:4px;">
                ТП-Шаргород-100 — Планова діагностика шин
            </div>
            <div style="display:flex;gap:1.5rem;margin-top:6px;flex-wrap:wrap;">
                <span style="color:#94a3b8;font-size:0.82rem;">🏢 СО «Жмеринські ЕМ» / Шаргородська дільниця</span>
                <span style="color:#94a3b8;font-size:0.82rem;">📍 48.7364° N, 28.0822° E</span>
                <span style="color:#fbbf24;font-size:0.82rem;">⚡ Критичність: Висока</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

        if st.session_state.task_closed:
            st.success("🎉 Наряд успішно закрито, підписано ЕЦП та відправлено до диспетчерського центру!")
            col_reopen, _ = st.columns([1, 2])
            with col_reopen:
                if st.button("🔄 Нове завдання"):
                    st.session_state.task_closed = False
                    st.session_state.geo_arrived = False
                    st.session_state.geo_lat = None
                    st.session_state.geo_lon = None
                    st.session_state.voice_transcript = ""
                    st.session_state.uploaded_photos = []
                    st.session_state.camera_shots = []
                    st.rerun()
        else:
            col_left, col_right = st.columns([1, 1], gap="medium")
            with col_left:
                with st.container(border=True):
                    st.markdown("### 🛰️ Геолокація — «Я на місці»")
                    st.caption("Натисніть кнопку після прибуття до об'єкта.")
                    if st.session_state.geo_arrived:
                        dist = haversine_km(st.session_state.geo_lat, st.session_state.geo_lon, TP_TARGET["lat"], TP_TARGET["lon"])
                        if dist < 0.5:
                            st.success(f"✅ Прибуття підтверджено! Відстань: **{dist*1000:.0f} м**")
                        else:
                            st.warning(f"⚠️ Далеко від об'єкта: **{dist:.2f} км**")
                        st.markdown(f"""
                        <div style="background:#0f172a;border-radius:8px;padding:0.6rem 0.9rem;font-size:0.82rem;color:#94a3b8;margin-top:0.5rem;">
                            🕐 Час: <b style="color:#f1f5f9">{st.session_state.geo_time}</b><br>
                            📍 Координати: <b style="color:#60a5fa">{st.session_state.geo_lat:.4f}° N, {st.session_state.geo_lon:.4f}° E</b>
                        </div>""", unsafe_allow_html=True)
                        if st.button("🔄 Оновити геопозицію", use_container_width=True):
                            st.session_state.geo_arrived = False
                            st.rerun()
                    else:
                        geo_mode = st.radio("Режим:", ["📡 Симуляція (поблизу ТП)", "📝 Ввести вручну"], horizontal=True, label_visibility="collapsed")
                        if geo_mode == "📝 Ввести вручну":
                            g1, g2 = st.columns(2)
                            manual_lat = g1.number_input("Широта (N)", value=48.7364, format="%.4f")
                            manual_lon = g2.number_input("Довгота (E)", value=28.0822, format="%.4f")
                        else:
                            manual_lat = TP_TARGET["lat"] + _sys_rnd.uniform(-0.002, 0.002)
                            manual_lon = TP_TARGET["lon"] + _sys_rnd.uniform(-0.002, 0.002)
                        if st.button("📍 Я на місці — зафіксувати прибуття", use_container_width=True, type="primary"):
                            now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                            st.session_state.geo_lat   = round(manual_lat, 4)
                            st.session_state.geo_lon   = round(manual_lon, 4)
                            st.session_state.geo_time  = now_str
                            st.session_state.geo_arrived = True
                            dist = haversine_km(manual_lat, manual_lon, TP_TARGET["lat"], TP_TARGET["lon"])
                            st.session_state.log_data.insert(0, {
                                "Час": now_str, "Тип": "Інспекція", "Об'єкт": TP_TARGET["name"],
                                "Опис": f"[{current_user['display_name']}] 📍 ПРИБУТТЯ. Координати: {manual_lat:.4f}° N, {manual_lon:.4f}° E. Відстань: {dist*1000:.0f} м.",
                                "Критичність": "Висока"
                            })
                            st.rerun()

                with st.container(border=True):
                    st.markdown("### ✅ Чек-лист безпеки (ПУЕ)")
                    tb_1 = st.checkbox("⚡ Заземлення встановлено на всіх фазах")
                    tb_2 = st.checkbox("🪧 Плакати з техніки безпеки розвішано")
                    tb_3 = st.checkbox("🔒 Комутаційні апарати заблоковано")
                    tb_4 = st.checkbox("👷 Склад бригади проінструктовано")
                    safety_ok = tb_1 and tb_2 and tb_3 and tb_4
                    if safety_ok:
                        st.success("✅ Чек-лист повністю виконано")
                    else:
                        remaining = sum(1 for x in [tb_1, tb_2, tb_3, tb_4] if not x)
                        st.warning(f"⚠️ Залишилось пунктів: {remaining}")

            with col_right:
                with st.container(border=True):
                    st.markdown("### 📸 Фотозвіт (до та після робіт)")
                    try:
                        ua = st.context.headers.get("user-agent", "").lower()
                    except Exception:
                        ua = ""
                    is_mobile = any(kw in ua for kw in ["android", "iphone", "ipad", "mobile", "ipod"])
                    mode_labels = {
                        "auto":   f"🤖 Авто ({'📱 Камера' if is_mobile else '🖥️ Файл'})",
                        "camera": "📷 Камера",
                        "upload": "🗂️ Файл / Галерея",
                    }
                    chosen_mode = st.radio("Режим:", options=list(mode_labels.keys()),
                                          format_func=lambda k: mode_labels[k], horizontal=True,
                                          key="photo_mode_radio", label_visibility="collapsed")
                    st.session_state.photo_input_mode = chosen_mode
                    effective = ("camera" if is_mobile else "upload") if chosen_mode == "auto" else chosen_mode

                    if effective == "camera":
                        new_shot = st.camera_input("Зробіть знімок:", key="cam_shot")
                        if new_shot is not None:
                            new_bytes = new_shot.getvalue()
                            already = any(s.get("bytes") == new_bytes for s in st.session_state.camera_shots)
                            if not already:
                                ts = datetime.datetime.now().strftime("%H:%M:%S")
                                st.session_state.camera_shots.append({"name": f"Знімок_{ts}.jpg", "bytes": new_bytes, "source": "camera", "ts": ts})
                                st.toast(f"📸 Знімок {len(st.session_state.camera_shots)} додано!")
                        if st.session_state.camera_shots:
                            n = len(st.session_state.camera_shots)
                            st.success(f"✅ У фотозвіті: **{n} знімків**")
                    else:
                        uploaded_files = st.file_uploader("Оберіть фото:", type=["jpg","jpeg","png","webp","heic"],
                                                          accept_multiple_files=True, key="photo_uploader")
                        if uploaded_files:
                            st.session_state.uploaded_photos = [{"name": f.name, "bytes": f.getvalue(), "source": "upload"} for f in uploaded_files]
                            st.success(f"✅ Прикріплено {len(uploaded_files)} фото")
                        else:
                            st.session_state.uploaded_photos = []  # файли видалено з завантажувача — не рахуємо застарілі

                    photo_count = len(st.session_state.camera_shots) + len(st.session_state.uploaded_photos)

                with st.container(border=True):
                    st.markdown("### 🎙️ Звіт про виконану роботу")
                    report_mode = st.radio("Спосіб:", ["⌨️ Текстовий", "🎙️ Голосова замітка"], horizontal=True, label_visibility="collapsed")
                    if report_mode == "🎙️ Голосова замітка":
                        voice_input = st.text_input("🎤 Диктуйте:", placeholder="Роботи виконано...", key="voice_raw_input")
                        v1, v2 = st.columns([1, 1])
                        with v1:
                            if st.button("🎙️ Транскрибувати", use_container_width=True):
                                if voice_input.strip():
                                    ts = datetime.datetime.now().strftime("%H:%M")
                                    st.session_state.voice_transcript = f"[🎙️ {ts}]: {voice_input.strip()}"
                                    st.toast("✅ Транскрипцію завершено!")
                        with v2:
                            quick_templates = st.selectbox("📝 Шаблон:", ["— оберіть —","Роботи виконано в повному обсязі","Замінено ізолятор, пошкоджень не виявлено","Виявлено корозію кріплення","Вимикач перевірено, контакти в нормі"], label_visibility="collapsed")
                            if quick_templates != "— оберіть —":
                                st.session_state.voice_transcript = quick_templates
                        comment = st.session_state.voice_transcript
                    else:
                        comment = st.text_area("Текстовий звіт:", placeholder="Опишіть виконані роботи...", height=120, key="text_comment")

            st.markdown("<div style='margin-top:0.5rem'></div>", unsafe_allow_html=True)
            all_checks = tb_1 and tb_2 and tb_3 and tb_4
            has_comment = bool(comment and comment.strip())
            has_geo = st.session_state.geo_arrived
            readiness = sum([all_checks, has_comment, has_geo, photo_count > 0])
            readiness_pct = int(readiness / 4 * 100)
            readiness_colors = {0:"#ef4444",1:"#f59e0b",2:"#fbbf24",3:"#a3e635",4:"#22c55e"}
            readiness_color = readiness_colors.get(readiness, "#64748b")
            st.markdown(f"""
            <div style="background:#1e293b;border-radius:10px;padding:0.8rem 1.2rem;border:1px solid #334155;margin-bottom:0.8rem;">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                    <span style="color:#94a3b8;font-size:0.82rem;font-weight:600;">📊 Готовність наряду до закриття</span>
                    <span style="color:{readiness_color};font-weight:700;">{readiness_pct}%</span>
                </div>
                <div style="background:#0f172a;border-radius:6px;height:8px;overflow:hidden;">
                    <div style="background:{readiness_color};width:{readiness_pct}%;height:100%;border-radius:6px;"></div>
                </div>
                <div style="display:flex;gap:1rem;margin-top:8px;font-size:0.75rem;flex-wrap:wrap;">
                    <span style="color:{'#22c55e' if all_checks else '#475569'};">{'✅' if all_checks else '⬜'} Чек-лист</span>
                    <span style="color:{'#22c55e' if has_geo else '#475569'};">{'✅' if has_geo else '⬜'} GPS</span>
                    <span style="color:{'#22c55e' if has_comment else '#475569'};">{'✅' if has_comment else '⬜'} Звіт</span>
                    <span style="color:{'#22c55e' if photo_count > 0 else '#475569'};">{'✅' if photo_count > 0 else '⬜'} Фото ({photo_count})</span>
                </div>
            </div>
            """, unsafe_allow_html=True)
            btn_label = "🚀 Закрити наряд-допуск та відправити звіт" if readiness == 4 else f"🚀 Закрити наряд ({readiness_pct}% готовності)"
            if st.button(btn_label, use_container_width=True, type="primary"):
                if not all_checks:
                    st.error("❌ Заповніть усі пункти чек-листа безпеки!")
                elif not has_comment:
                    st.error("❌ Введіть звіт про виконану роботу!")
                else:
                    now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                    geo_info = f" | GPS: {st.session_state.geo_lat:.4f}° N, {st.session_state.geo_lon:.4f}° E" if has_geo else ""
                    photo_info = f" | Фото: {photo_count} шт." if photo_count > 0 else ""
                    st.session_state.log_data.insert(0, {
                        "Час": now_str, "Тип": "Планове ТО", "Об'єкт": "ТП-Шаргород-100",
                        "Опис": f"[{current_user['display_name']}]{geo_info}{photo_info}: {comment.strip()}",
                        "Критичність": "Висока"
                    })
                    st.session_state.task_closed = True
                    st.rerun()
        st.markdown("---")

# ==========================================
# ВКЛАДКА: СТРУКТУРА КОМПАНІЇ
# ==========================================
if "structure" in tab_map:
    with tab_map["structure"]:
        st.title("🏛️ Організаційна структура та зони обслуговування АТ «Вінницяобленерго»")
        st.markdown("Розподіл компанії за напрямками на базі адміністративних районів області:")
        col_str, col_shargorod = st.columns([1.8, 1.2])
        with col_str:
            st.subheader("📁 Структурні Одиниці (СО)")
            for em, info in st.session_state.org_structure.items():
                with st.expander(f"📌 {em} (База: {info['база']})"):
                    st.markdown("**Зона обслуговування:**")
                    for sub in info["дільниці"]:
                        st.write(f"• {sub} дільниця")
        with col_shargorod:
            st.subheader("📍 Шаргородський регіон")
            st.info("ℹ️ Шаргородська дільниця входить до складу СО «Жмеринські електричні мережі».")
            box_sh = st.container(border=True)
            box_sh.markdown("### 🏢 У місті Шаргород діють:")
            box_sh.markdown("""
            * **🔧 Шаргородська дільниця** — технічне обслуговування мереж.
            * **👥 Центр обслуговування клієнтів (ЦОК)** — прийом споживачів.
            """)
            if FOLIUM_AVAILABLE:
                sh_map = _new_dark_map([48.7377, 28.0813], 15)
                sh_objects = [
                    {"name":"ТП-Шаргород-100","latitude":48.7364,"longitude":28.0822,"type":"Підстанція","status":"Нормальна","criticality":"Висока","subdivision":"СО «Жмеринські ЕМ»","desc":"ВН-35/10 кВ."},
                    {"name":"ЦОК Шаргород","latitude":48.7390,"longitude":28.0805,"type":"Центр клієнтів","status":"Нормальна","criticality":"Низька","subdivision":"СО «Жмеринські ЕМ»","desc":"Прийом споживачів."},
                ]
                for o in sh_objects:
                    folium.Marker(location=[o["latitude"],o["longitude"]], tooltip=esc(o["name"]),
                                  popup=folium.Popup(build_popup_html(o), max_width=280),
                                  icon=folium.Icon(color=get_marker_color(o["status"]), icon=get_marker_icon(o["type"]), prefix="fa")).add_to(sh_map)
                folium.PolyLine([[48.7364,28.0822],[48.7390,28.0805]], color="#4ade80", weight=2, dash_array="4 3").add_to(sh_map)
                _finish_map(sh_map)
                st_folium(sh_map, use_container_width=True, height=300, returned_objects=[], key="structure_map")

# ==========================================
# ВКЛАДКА: АНАЛІТИКА ТА KPI
# ==========================================
if "analytics" in tab_map:
    with tab_map["analytics"]:
        st.title("📊 SmartGrid AI — Інтелектуальна аналітика мережі")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Індекс надійності SAIDI", "42.5 хв/рік", "-3.2 хв від плану", delta_color="inverse")
        m2.metric("Індекс частоти вимкнень SAIFI", "1.14 од/рік", "+0.02", delta_color="inverse")
        m3.metric("Загальна потужність", "148.5 МВт", "Норма")
        m4.metric("КВВ", "94.2%", "+0.5%")
        st.markdown("---")
        st.markdown("### 🌡️ SmartGrid AI — Симуляція навантаження")
        col_ctrl, col_info = st.columns([2, 1])
        with col_ctrl:
            temperature = st.slider("🌡️ Температура (°C)", min_value=-20, max_value=40, value=15, step=1)
        with col_info:
            if temperature <= -10: season_label, season_color = "❄️ Сильні морози", "#60a5fa"
            elif temperature <= 0: season_label, season_color = "🌨️ Зима", "#93c5fd"
            elif temperature <= 10: season_label, season_color = "🌤️ Прохолодна погода", "#6ee7b7"
            elif temperature <= 20: season_label, season_color = "🌿 Весна / Осінь", "#34d399"
            elif temperature <= 30: season_label, season_color = "☀️ Тепло", "#fbbf24"
            else: season_label, season_color = "🔥 Спека", "#f87171"
            st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:0.9rem 1.1rem;border-left:4px solid {season_color};margin-top:0.4rem;">
                <div style="color:{season_color};font-weight:700;">{season_label}</div>
                <div style="color:#94a3b8;font-size:0.82rem;margin-top:4px;">t°: <b style="color:#f1f5f9">{temperature}°C</b></div>
            </div>""", unsafe_allow_html=True)
        BASE_LOAD = [65, 50, 85, 110, 140, 148, 90]
        hours = [f"{i}:00" for i in range(0, 25, 4)]
        LOAD_THRESHOLD_HIGH = 160.0; LOAD_THRESHOLD_LOW = 35.0
        def compute_load_for_temp(base_load, temp):
            # безперервна модель: 0 °C → 1.225; мінімум близько +15…+20 °C; зростання в спеку (кондиціонери)
            if temp < 0: factor = 1.225 + 0.04 * abs(temp)
            elif temp <= 20: factor = 1.0 - 0.015 * (temp - 15)
            else: factor = 0.925 + 0.025 * (temp - 20)
            return [round(v * factor, 1) for v in base_load]
        predicted_load = compute_load_for_temp(BASE_LOAD, temperature)
        actual_load = [v + (i % 3 - 1) * 2.5 for i, v in enumerate(predicted_load)]
        overload_hours = [hours[i] for i, v in enumerate(predicted_load) if v > LOAD_THRESHOLD_HIGH]
        underload_hours = [hours[i] for i, v in enumerate(predicted_load) if v < LOAD_THRESHOLD_LOW]
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.2))
        fig.patch.set_facecolor("#0f172a")
        ax1.set_facecolor("#1e293b")
        ax1.plot(hours, actual_load, label="Фактичне навантаження (МВт)", color="#38bdf8", marker="o", linewidth=2.5, markersize=6)
        ax1.plot(hours, predicted_load, label=f"Прогноз SmartGrid AI ({temperature}°C)", color="#a855f7", linestyle="--", linewidth=2)
        ax1.axhline(y=LOAD_THRESHOLD_HIGH, color="#ef4444", linestyle=":", linewidth=1.5)
        ax1.axhline(y=LOAD_THRESHOLD_LOW, color="#f59e0b", linestyle=":", linewidth=1.5)
        ax1.set_xticks(range(len(hours))); ax1.set_xticklabels(hours, color="#94a3b8", fontsize=8)
        ax1.set_title(f"Прогноз навантаження при {temperature}°C", color="#f1f5f9", fontsize=10)
        ax1.legend(fontsize=7, facecolor="#1e293b", edgecolor="#334155", labelcolor="#cbd5e1")
        ax1.grid(True, alpha=0.15, color="#334155"); ax1.tick_params(colors="#64748b"); ax1.spines[:].set_color("#334155")
        ax1.set_ylabel("МВт", color="#64748b", fontsize=9)
        ax1.set_ylim(0, max(200, max(max(predicted_load), max(actual_load)) * 1.1))
        ax2.set_facecolor("#1e293b")
        current_logs_df = pd.DataFrame(st.session_state.log_data)
        types_distribution = current_logs_df["Тип"].value_counts()
        wedge_colors = ["#ef4444","#f59e0b","#10b981","#38bdf8","#bc5090"]
        wedges, texts, autotexts = ax2.pie(types_distribution.values, labels=types_distribution.index, colors=wedge_colors[:len(types_distribution)], autopct="%1.1f%%", startangle=90, wedgeprops=dict(edgecolor="#0f172a", linewidth=2))
        for t in texts: t.set_color("#94a3b8"); t.set_fontsize(8)
        for at in autotexts: at.set_color("#f1f5f9"); at.set_fontsize(8)
        ax2.set_title("Розподіл подій у журналі", color="#f1f5f9", fontsize=10)
        plt.tight_layout(pad=2.0); st.pyplot(fig); plt.close(fig)
        if overload_hours:
            st.error(f"🚨 Прогнозується перевантаження в: **{', '.join(overload_hours)}**")
        else:
            st.success(f"✅ Прогнозоване навантаження при {temperature}°C в межах норми. Пік: **{max(predicted_load)} МВт**.")

# ==========================================
# 🧠 ВКЛАДКА: ІНТЕЛЕКТУАЛЬНА ДІАГНОСТИКА (AI/ML ANOMALY DETECTION)
# ==========================================
if "diagnostics" in tab_map:
    with tab_map["diagnostics"]:
        st.title("🧠 Інтелектуальна діагностика — Детектор відхилень напруги")
        st.caption(
            "Завантажте журнал вимірювань напруги (CSV) — система автоматично підсвітить епізоди "
            "виходу за межі ГОСТ 13109-97 / ДСТУ EN 50160 (220/380 В) і допоможе зупинити аварію "
            "ще до виходу трансформатора з ладу."
        )

        col_upload, col_settings = st.columns([1.4, 1])
        with col_upload:
            uploaded_log = st.file_uploader("📤 Завантажити CSV з логом напруги:", type=["csv"], key="diag_uploader")
            if uploaded_log is None:
                st.info("Файл не завантажено. Можна протестувати детектор на демо-логу з вбудованими аномаліями.")
                if st.button("🧪 Згенерувати демо-лог з аномаліями", use_container_width=True):
                    st.session_state.diag_demo_requested = True
        with col_settings:
            nominal_label = st.selectbox("Номінальна напруга мережі:", list(GOST_NOMINAL_VOLTAGES.keys()), key="diag_nominal")
            nominal = GOST_NOMINAL_VOLTAGES[nominal_label]
            linked_object = st.selectbox(
                "Прив'язати до об'єкта мережі (необов'язково):",
                ["— не прив'язувати —"] + [o["name"] for o in st.session_state.objects],
                key="diag_linked_object"
            )

        raw_df = None
        if uploaded_log is not None:
            try:
                raw_df = pd.read_csv(uploaded_log)
                st.session_state.diag_demo_requested = False
            except Exception as e:
                st.error(f"❌ Не вдалося прочитати файл: {e}")
        elif st.session_state.get("diag_demo_requested"):
            raw_df = generate_demo_voltage_log(nominal=nominal)
            st.caption("ℹ️ Наразі показано згенерований демо-лог (без реального файлу).")

        if raw_df is not None and not raw_df.empty:
            cols = list(raw_df.columns)
            c1, c2 = st.columns(2)
            time_col_guess = next((c for c in cols if any(k in c.lower() for k in ["час", "time", "дата", "date"])), cols[0])
            volt_col_guess = next((c for c in cols if any(k in c.lower() for k in ["напруг", "volt", "u,"])), cols[-1])
            time_col = c1.selectbox("Колонка часу:", cols, index=cols.index(time_col_guess), key="diag_time_col")
            volt_col = c2.selectbox("Колонка напруги (В):", cols, index=cols.index(volt_col_guess), key="diag_volt_col")

            work_df = raw_df[[time_col, volt_col]].copy()
            work_df.columns = ["Час", "Напруга"]
            work_df["Напруга"] = pd.to_numeric(work_df["Напруга"], errors="coerce")
            work_df = work_df.dropna(subset=["Напруга"])
            try:
                work_df["Час"] = pd.to_datetime(work_df["Час"])
                work_df = work_df.sort_values("Час")
            except Exception:
                work_df["Час"] = range(len(work_df))
            work_df = work_df.reset_index(drop=True)

            if work_df.empty:
                st.warning("⚠️ Не вдалося розпізнати числові значення напруги у вибраній колонці.")
            else:
                normal_low, normal_high = nominal * (1 - GOST_NORMAL_PCT), nominal * (1 + GOST_NORMAL_PCT)
                limit_low, limit_high = nominal * (1 - GOST_LIMIT_PCT), nominal * (1 + GOST_LIMIT_PCT)

                def _classify_voltage(v):
                    if v < limit_low or v > limit_high:
                        return "🔴 Критичне відхилення (поза ГОСТ)"
                    if v < normal_low or v > normal_high:
                        return "🟡 Попередження (межа допуску)"
                    return "🟢 Норма"

                work_df["Статус"] = work_df["Напруга"].apply(_classify_voltage)
                work_df["Відхилення, %"] = ((work_df["Напруга"] - nominal) / nominal * 100).round(2)

                total_n = len(work_df)
                crit_n = int((work_df["Статус"] == "🔴 Критичне відхилення (поза ГОСТ)").sum())
                warn_n = int((work_df["Статус"] == "🟡 Попередження (межа допуску)").sum())
                norm_pct = round((total_n - crit_n - warn_n) / total_n * 100, 1)

                dk1, dk2, dk3, dk4 = st.columns(4)
                dk1.metric("📈 Записів проаналізовано", total_n)
                dk2.metric("🟢 У нормі", f"{norm_pct}%")
                dk3.metric("🟡 Попереджень", warn_n)
                dk4.metric("🔴 Критичних відхилень", crit_n, delta_color="inverse")

                if crit_n > 0:
                    st.error(
                        f"🚨 Виявлено {crit_n} вимірювань за межами ГОСТ ±10% "
                        f"({limit_low:.0f}–{limit_high:.0f} В). Рекомендовано позапланову діагностику обладнання."
                    )
                elif warn_n > 0:
                    st.warning(f"⚠️ {warn_n} вимірювань у зоні підвищеної уваги (±5–10% від номіналу). Рекомендовано моніторинг.")
                else:
                    st.success("✅ Усі виміряні значення напруги в межах норми ГОСТ.")

                # ── Графік з підсвіченими відхиленнями ──────────
                fig_v, ax_v = plt.subplots(figsize=(11, 4))
                fig_v.patch.set_facecolor("#0f172a")
                ax_v.set_facecolor("#1e293b")
                x_vals = work_df["Час"]
                ax_v.plot(x_vals, work_df["Напруга"], color="#38bdf8", linewidth=1.2, zorder=2, label="Виміряна напруга")
                for status_label, color in [("🟡 Попередження (межа допуску)", "#f59e0b"),
                                             ("🔴 Критичне відхилення (поза ГОСТ)", "#ef4444")]:
                    mask = work_df["Статус"] == status_label
                    if mask.any():
                        ax_v.scatter(x_vals[mask], work_df.loc[mask, "Напруга"], color=color, s=20, zorder=3, label=status_label)
                ax_v.axhline(nominal, color="#94a3b8", linewidth=1, alpha=0.6, label=f"Номінал {nominal} В")
                ax_v.axhline(normal_high, color="#fbbf24", linestyle="--", linewidth=1, alpha=0.7)
                ax_v.axhline(normal_low, color="#fbbf24", linestyle="--", linewidth=1, alpha=0.7, label="±5% (норм. допустиме)")
                ax_v.axhline(limit_high, color="#ef4444", linestyle=":", linewidth=1.3, alpha=0.8)
                ax_v.axhline(limit_low, color="#ef4444", linestyle=":", linewidth=1.3, alpha=0.8, label="±10% (гранично допустиме, ГОСТ)")
                ax_v.fill_between(x_vals, normal_low, normal_high, color="#22c55e", alpha=0.05)
                ax_v.set_ylabel("Напруга, В", color="#64748b", fontsize=9)
                ax_v.tick_params(colors="#94a3b8", labelsize=8)
                ax_v.spines[:].set_color("#334155")
                ax_v.legend(fontsize=7.2, facecolor="#1e293b", edgecolor="#334155", labelcolor="#cbd5e1", loc="upper right", ncol=2)
                ax_v.grid(True, alpha=0.12, color="#334155")
                fig_v.autofmt_xdate()
                plt.tight_layout()
                st.pyplot(fig_v)
                plt.close(fig_v)

                # ── Виявлені епізоди відхилень (суцільні відрізки поза нормою) ──
                st.markdown("#### 📋 Виявлені епізоди відхилень")
                episodes = []
                in_episode = False
                ep_start_idx = None
                ep_worst = None
                for idx, row in work_df.iterrows():
                    is_anomaly = row["Статус"] != "🟢 Норма"
                    if is_anomaly and not in_episode:
                        in_episode, ep_start_idx, ep_worst = True, idx, row["Статус"]
                    elif is_anomaly and in_episode:
                        if row["Статус"] == "🔴 Критичне відхилення (поза ГОСТ)":
                            ep_worst = "🔴 Критичне відхилення (поза ГОСТ)"
                    elif not is_anomaly and in_episode:
                        ep_slice = work_df.loc[ep_start_idx:idx - 1]
                        episodes.append({
                            "Початок": ep_slice["Час"].iloc[0], "Кінець": ep_slice["Час"].iloc[-1],
                            "Найгірший статус": ep_worst,
                            "Макс. відхилення, %": ep_slice["Відхилення, %"].abs().max(),
                            "Записів": len(ep_slice),
                        })
                        in_episode = False
                if in_episode:
                    ep_slice = work_df.loc[ep_start_idx:]
                    episodes.append({
                        "Початок": ep_slice["Час"].iloc[0], "Кінець": ep_slice["Час"].iloc[-1],
                        "Найгірший статус": ep_worst,
                        "Макс. відхилення, %": ep_slice["Відхилення, %"].abs().max(),
                        "Записів": len(ep_slice),
                    })

                if episodes:
                    def _color_episode_status(val):
                        colors = {"🔴 Критичне відхилення (поза ГОСТ)": "#ef4444", "🟡 Попередження (межа допуску)": "#f59e0b"}
                        return f"color: {colors.get(val, '#94a3b8')}; font-weight: bold"
                    st.dataframe(style_map(pd.DataFrame(episodes).style, _color_episode_status, ["Найгірший статус"]),
                                 use_container_width=True, hide_index=True)
                else:
                    st.caption("Епізодів відхилень не виявлено.")

                # ── Проактивна рекомендація + інтеграція з журналом та складом ──
                if crit_n > 0 or warn_n > 0:
                    st.markdown("---")
                    st.markdown("#### 🛠️ Проактивне обслуговування")
                    obj_suffix = f" на об'єкті {linked_object}" if linked_object != "— не прив'язувати —" else ""
                    rec_text = (
                        f"AI-детектор виявив {crit_n} критичних та {warn_n} попереджувальних відхилень напруги "
                        f"від номіналу {nominal} В за проаналізований період. Рекомендовано позапланову "
                        f"діагностику обладнання{obj_suffix} до виходу трансформатора з ладу."
                    )
                    st.info(rec_text)

                    linked_obj_data = next((o for o in st.session_state.objects if o["name"] == linked_object), None)
                    if linked_obj_data:
                        st.markdown("**📦 Пов'язана перевірка складу (на випадок заміни обладнання):**")
                        render_stock_warnings(check_stock_warnings_for_object(linked_obj_data), context_label=linked_object)

                    if user_role in ("dispatcher", "admin"):
                        if st.button("📋 Зареєструвати рекомендацію в журналі подій", use_container_width=True, type="primary"):
                            now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                            st.session_state.log_data.insert(0, {
                                "Час": now_str, "Тип": "Інспекція",
                                "Об'єкт": linked_object if linked_object != "— не прив'язувати —" else "Не вказано",
                                "Опис": f"[{current_user['display_name']}] 🧠 AI-детектор аномалій напруги: {rec_text}",
                                "Критичність": "Критична" if crit_n > 0 else "Висока"
                            })
                            st.success("✅ Рекомендацію додано до журналу подій.")
                            st.rerun()

                with st.expander("📄 Переглянути повну таблицю вимірювань"):
                    def _color_row_status(val):
                        colors = {"🔴 Критичне відхилення (поза ГОСТ)": "#ef4444",
                                  "🟡 Попередження (межа допуску)": "#f59e0b", "🟢 Норма": "#22c55e"}
                        return f"color: {colors.get(val, '#94a3b8')}; font-weight: bold"
                    st.dataframe(style_map(work_df.style, _color_row_status, ["Статус"]),
                                 use_container_width=True, hide_index=True, height=300)
                    st.download_button("📥 Завантажити оброблений лог (.csv)",
                                       data=to_csv_bytes(work_df),
                                       file_name="voltage_anomaly_report.csv", mime="text/csv")
        else:
            st.caption("Завантажте CSV-файл або згенеруйте демо-лог, щоб почати аналіз.")

        with st.expander("ℹ️ Довідка: норми ГОСТ 13109-97 / ДСТУ EN 50160"):
            st.markdown("""
            * **Номінальна напруга:** 220 В (фазна) / 380 В (лінійна).
            * **Нормально допустиме відхилення:** ± 5% від номіналу.
            * **Гранично допустиме відхилення:** ± 10% від номіналу — перевищення цієї межі є порушенням
              стандарту і потенційним фактором пошкодження обладнання (перегрів, вихід з ладу трансформатора).
            * Формат CSV — довільний: детектор дозволяє вручну вказати, яка колонка містить час, а яка — напругу.
            """)

# ==========================================
# 💰 ВКЛАДКА: CRM ТА БІЛІНГ
# ==========================================
if "crm" in tab_map:
    with tab_map["crm"]:
        st.title("💰 CRM та Комерційний облік — АТ «Вінницяобленерго»")

        # ── KPI рядок ───────────────────────────────────────────────────
        total_consumers = sum(d["consumers_total"] for d in CRM_DISTRICTS)
        total_paid      = sum(d["consumers_paid"]   for d in CRM_DISTRICTS)
        total_debt      = sum(d["debt_uah"]          for d in CRM_DISTRICTS)
        total_kwh       = sum(d["consumption_kwh"]   for d in CRM_DISTRICTS)
        avg_pay_pct     = round(total_paid / total_consumers * 100, 1)
        total_revenue   = round(total_kwh * TARIFF_SINGLE / 1_000_000, 2)

        kc1, kc2, kc3, kc4, kc5 = st.columns(5)
        def crm_kpi(col, icon, value, label, delta=None, delta_color="#22c55e"):
            delta_html = f'<div style="color:{delta_color};font-size:0.75rem;margin-top:2px;">{delta}</div>' if delta else ""
            col.markdown(f"""
            <div style="background:#1e293b;border-radius:10px;padding:0.9rem 0.7rem;text-align:center;border:1px solid #334155;">
                <div style="font-size:1.5rem;">{icon}</div>
                <div style="color:#f1f5f9;font-size:1.3rem;font-weight:700;line-height:1.2;">{value}</div>
                <div style="color:#64748b;font-size:0.72rem;margin-top:3px;">{label}</div>
                {delta_html}
            </div>""", unsafe_allow_html=True)

        crm_kpi(kc1, "👥", f"{total_consumers:,}".replace(",","ʼ"), "Всього споживачів")
        crm_kpi(kc2, "✅", f"{avg_pay_pct}%", "Рівень оплати (поточний місяць)",
                delta=f"{'↑' if avg_pay_pct >= 85 else '↓'} {'В нормі' if avg_pay_pct >= 85 else 'Нижче цілі 85%'}",
                delta_color="#22c55e" if avg_pay_pct >= 85 else "#f87171")
        crm_kpi(kc3, "💸", f"{total_debt/1_000_000:.1f} млн", "Загальна заборгованість, грн",
                delta="⚠️ Потребує контролю", delta_color="#f59e0b")
        crm_kpi(kc4, "⚡", f"{total_kwh/1_000_000:.1f} млн", "Споживання, кВт·год / міс")
        crm_kpi(kc5, "🏦", f"{total_revenue} млн", "Нарахований дохід, грн",
                delta=f"Тариф: {TARIFF_SINGLE} грн/кВт·год", delta_color="#60a5fa")

        st.markdown("<div style='margin-top:1.5rem'></div>", unsafe_allow_html=True)

        # ── Три підвкладки ───────────────────────────────────────────────
        crm_tab1, crm_tab2, crm_tab3 = st.tabs([
            "📊 Дашборд оплат по дільницях",
            "🗺️ Теплова карта заборгованостей",
            "🧮 Тарифний калькулятор",
        ])

        # ─────────────────────────────────────────────────────────────────
        # ПІДВКЛАДКА 1: Дашборд оплат
        # ─────────────────────────────────────────────────────────────────
        with crm_tab1:
            st.markdown("### 📊 Рівень розрахунків по структурних одиницях")

            # Поточний місяць
            pay_data = []
            for d in CRM_DISTRICTS:
                pct = round(d["consumers_paid"] / d["consumers_total"] * 100, 1)
                paid_uah = round(d["consumption_kwh"] * TARIFF_SINGLE * pct / 100 / 1_000_000, 2)
                pay_data.append({
                    "Дільниця": d["name"],
                    "СО": d["so"].replace("СО «","").replace(" ЕМ»",""),
                    "Споживачів всього": d["consumers_total"],
                    "Сплатили": d["consumers_paid"],
                    "% оплати": pct,
                    "Борг (млн грн)": round(d["debt_uah"]/1_000_000, 2),
                    "Нарах. (млн грн)": round(d["consumption_kwh"] * TARIFF_SINGLE / 1_000_000, 2),
                    "Сплачено (млн грн)": paid_uah,
                })
            pay_df = pd.DataFrame(pay_data)

            # Горизонтальний прогрес-бар для кожної дільниці
            st.markdown("#### Рівень оплати по дільницях (поточний місяць)")
            for _, row in pay_df.iterrows():
                pct_val = row["% оплати"]
                color = "#22c55e" if pct_val >= 88 else ("#f59e0b" if pct_val >= 75 else "#ef4444")
                st.markdown(f"""
                <div style="margin-bottom:0.5rem;">
                  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:3px;">
                    <span style="color:#e2e8f0;font-size:0.85rem;font-weight:600;">{row['Дільниця']}</span>
                    <span style="color:{color};font-weight:700;font-size:0.85rem;">{pct_val}%
                      &nbsp;<span style="color:#475569;font-weight:400;font-size:0.75rem;">
                        (борг: {row['Борг (млн грн)']} млн грн)
                      </span>
                    </span>
                  </div>
                  <div style="background:#0f172a;border-radius:6px;height:10px;overflow:hidden;">
                    <div style="background:{color};width:{pct_val}%;height:100%;border-radius:6px;"></div>
                  </div>
                </div>
                """, unsafe_allow_html=True)

            st.markdown("---")
            col_ch1, col_ch2 = st.columns(2)

            with col_ch1:
                st.markdown("#### 📈 Динаміка рівня оплати (12 місяців)")
                selected_districts = st.multiselect(
                    "Оберіть дільниці:",
                    options=[d["name"] for d in CRM_DISTRICTS],
                    default=[CRM_DISTRICTS[0]["name"], CRM_DISTRICTS[3]["name"], CRM_DISTRICTS[4]["name"]],
                    key="crm_district_select"
                )
                fig_dyn, ax_dyn = plt.subplots(figsize=(6.5, 3.8))
                fig_dyn.patch.set_facecolor("#0f172a")
                ax_dyn.set_facecolor("#1e293b")
                palette = ["#38bdf8","#a855f7","#10b981","#f59e0b","#f87171","#34d399","#60a5fa","#fbbf24"]
                for i, d in enumerate(CRM_DISTRICTS):
                    if d["name"] in selected_districts:
                        monthly = st.session_state.crm_monthly_pay[d["id"]]
                        ax_dyn.plot(MONTHS_SHORT, monthly, marker="o", markersize=4,
                                    linewidth=2, color=palette[i % len(palette)], label=d["name"][:18])
                ax_dyn.axhline(y=85, color="#ef4444", linestyle="--", linewidth=1, alpha=0.7, label="Ціль 85%")
                ax_dyn.set_ylim(50, 105)
                ax_dyn.tick_params(colors="#94a3b8", labelsize=8)
                ax_dyn.spines[:].set_color("#334155")
                ax_dyn.set_ylabel("% оплати", color="#64748b", fontsize=8)
                ax_dyn.legend(fontsize=7, facecolor="#1e293b", edgecolor="#334155", labelcolor="#cbd5e1", loc="lower left")
                ax_dyn.grid(True, alpha=0.1, color="#334155")
                plt.tight_layout()
                st.pyplot(fig_dyn)
                plt.close(fig_dyn)

            with col_ch2:
                st.markdown("#### 💰 Структура боргу за категоріями споживачів")
                # частки категорій масштабуються до реального загального боргу (щоб діаграма збігалась з KPI)
                _debt_share = {"Населення": 12.8, "ОСББ / ЖКГ": 7.4, "Підприємства": 9.1,
                               "Бюджетні орг.": 3.2, "Агросектор": 4.7}
                _k_scale = (total_debt / 1_000_000) / sum(_debt_share.values())
                debt_cats = {k: round(v * _k_scale, 2) for k, v in _debt_share.items()}
                fig_pie2, ax_pie2 = plt.subplots(figsize=(5, 3.8))
                fig_pie2.patch.set_facecolor("#0f172a")
                ax_pie2.set_facecolor("#0f172a")
                pie_colors = ["#3b82f6","#a855f7","#f59e0b","#10b981","#ef4444"]
                wedges2, texts2, autotexts2 = ax_pie2.pie(
                    list(debt_cats.values()), labels=list(debt_cats.keys()),
                    colors=pie_colors, autopct="%1.1f%%", startangle=90,
                    wedgeprops=dict(edgecolor="#0f172a", linewidth=2)
                )
                for t in texts2: t.set_color("#94a3b8"); t.set_fontsize(8)
                for at in autotexts2: at.set_color("#f1f5f9"); at.set_fontsize(8)
                ax_pie2.set_title(f"Борг за категоріями, млн грн (разом {total_debt/1_000_000:.1f})", color="#f1f5f9", fontsize=9)
                plt.tight_layout()
                st.pyplot(fig_pie2)
                plt.close(fig_pie2)

            st.markdown("#### 📋 Таблиця розрахунків по дільницях")
            st.dataframe(pay_df.style.background_gradient(subset=["% оплати"], cmap="RdYlGn", vmin=60, vmax=100),
                         use_container_width=True, hide_index=True)

            # Завантаження звіту
            st.download_button("📥 Завантажити звіт оплат (.csv)", data=to_csv_bytes(pay_df),
                               file_name="crm_payments_report.csv", mime="text/csv")

        # ─────────────────────────────────────────────────────────────────
        # ПІДВКЛАДКА 2: Теплова карта заборгованостей
        # ─────────────────────────────────────────────────────────────────
        with crm_tab2:
            st.markdown("### 🗺️ Теплова карта заборгованостей по дільницях")

            col_map_crm, col_debtors = st.columns([1.6, 1])

            with col_map_crm:
                st.markdown("#### Карта боргів (Folium)")
                st.caption("Кольорове кодування: 🟢 < 2 млн грн | 🟡 2–4 млн грн | 🔴 > 4 млн грн")

                if FOLIUM_AVAILABLE:
                    debt_map = _new_dark_map([49.0, 28.5], 8)

                    for d in CRM_DISTRICTS:
                        debt_m = d["debt_uah"] / 1_000_000
                        pay_pct = round(d["consumers_paid"] / d["consumers_total"] * 100, 1)

                        # Колір залежно від боргу
                        if debt_m >= 4.0:
                            fill_color = "#ef4444"; border_color = "#b91c1c"; level = "🔴 КРИТИЧНИЙ РІВЕНЬ"
                        elif debt_m >= 2.0:
                            fill_color = "#f59e0b"; border_color = "#d97706"; level = "🟡 ПІДВИЩЕНИЙ РІВЕНЬ"
                        else:
                            fill_color = "#22c55e"; border_color = "#16a34a"; level = "🟢 НОРМАЛЬНИЙ РІВЕНЬ"

                        # Радіус кола пропорційний боргу
                        radius_km = max(8, min(35, debt_m * 6))

                        popup_html = f"""
                        <div style="font-family:sans-serif;min-width:220px;padding:4px">
                          <b style="font-size:13px">{d['name']}</b><br>
                          <span style="color:#555;font-size:11px">{d['so']}</span>
                          <hr style="margin:6px 0">
                          <table style="width:100%;font-size:11px">
                            <tr><td style="color:#666">Борг:</td><td><b style="color:#dc2626">{debt_m:.2f} млн грн</b></td></tr>
                            <tr><td style="color:#666">Оплата:</td><td><b>{pay_pct}%</b></td></tr>
                            <tr><td style="color:#666">Споживачів:</td><td>{d['consumers_total']:,}</td></tr>
                            <tr><td style="color:#666">Споживання:</td><td>{d['consumption_kwh']/1_000_000:.1f} млн кВт·год</td></tr>
                            <tr><td style="color:#666">Рівень:</td><td><b>{level}</b></td></tr>
                          </table>
                        </div>"""

                        folium.Circle(
                            location=[d["lat"], d["lon"]],
                            radius=radius_km * 1000,
                            color=border_color, fill=True,
                            fill_color=fill_color, fill_opacity=0.35, weight=2,
                            tooltip=folium.Tooltip(f"<b>{d['name']}</b><br>Борг: {debt_m:.2f} млн грн<br>Оплата: {pay_pct}%", sticky=True),
                            popup=folium.Popup(popup_html, max_width=260)
                        ).add_to(debt_map)

                        # Маркер з підписом
                        folium.Marker(
                            location=[d["lat"], d["lon"]],
                            tooltip=d["name"],
                            icon=folium.DivIcon(
                                html=f"""<div style="font-family:sans-serif;font-size:10px;font-weight:700;
                                    color:white;text-shadow:1px 1px 2px black;white-space:nowrap;">
                                    {d['name'][:14]}<br>
                                    <span style="color:{'#fca5a5' if debt_m >= 4 else ('#fde68a' if debt_m >= 2 else '#86efac')}">
                                    {debt_m:.1f} млн ₴</span></div>""",
                                icon_size=(120, 35), icon_anchor=(0, 35)
                            )
                        ).add_to(debt_map)

                    # Легенда
                    legend_debt = """
                    <div style="position:fixed;bottom:30px;left:30px;z-index:9999;background:#1e293b;
                                color:#f1f5f9;padding:12px 16px;border-radius:8px;font-size:12px;
                                border:1px solid #334155;">
                      <b>Рівень заборгованості</b><br>
                      <span style="color:#22c55e">●</span> &lt; 2 млн грн — норма<br>
                      <span style="color:#f59e0b">●</span> 2–4 млн грн — підвищений<br>
                      <span style="color:#ef4444">●</span> &gt; 4 млн грн — критичний<br>
                      <i style="color:#64748b;font-size:10px">Розмір кола ∝ сумі боргу</i>
                    </div>"""
                    debt_map.get_root().html.add_child(folium.Element(legend_debt))
                    _finish_map(debt_map)
                    st_folium(debt_map, use_container_width=True, height=480, returned_objects=[], key="crm_debt_map")

                else:
                    st.warning("⚠️ Folium не встановлено. Встановіть: `pip install folium streamlit-folium`")
                    st.markdown("**Альтернативна таблиця боргів:**")
                    alt_df = pd.DataFrame([{
                        "Дільниця": d["name"],
                        "Борг (млн грн)": round(d["debt_uah"]/1_000_000, 2),
                        "% оплати": round(d["consumers_paid"]/d["consumers_total"]*100, 1),
                        "Рівень": "🔴 Критичний" if d["debt_uah"] >= 4_000_000 else ("🟡 Підвищений" if d["debt_uah"] >= 2_000_000 else "🟢 Норма")
                    } for d in CRM_DISTRICTS])
                    st.dataframe(alt_df, use_container_width=True, hide_index=True)

                # Гістограма боргів
                st.markdown("#### 📊 Порівняння боргів по дільницях")
                fig_debt_bar, ax_db = plt.subplots(figsize=(8, 3.2))
                fig_debt_bar.patch.set_facecolor("#0f172a")
                ax_db.set_facecolor("#1e293b")
                debt_vals = [d["debt_uah"]/1_000_000 for d in CRM_DISTRICTS]
                dist_names = [d["name"][:16] for d in CRM_DISTRICTS]
                bar_clrs = ["#ef4444" if v >= 4 else ("#f59e0b" if v >= 2 else "#22c55e") for v in debt_vals]
                bars_db = ax_db.bar(dist_names, debt_vals, color=bar_clrs, width=0.6, edgecolor="#0f172a")
                ax_db.bar_label(bars_db, fmt="%.1f", color="#e2e8f0", fontsize=8, padding=3, label_type="edge")
                ax_db.axhline(y=4.0, color="#ef4444", linestyle="--", linewidth=1, alpha=0.7, label="Критичний поріг 4 млн")
                ax_db.axhline(y=2.0, color="#f59e0b", linestyle="--", linewidth=1, alpha=0.7, label="Підвищений поріг 2 млн")
                ax_db.set_ylabel("Борг, млн грн", color="#64748b", fontsize=8)
                ax_db.tick_params(colors="#94a3b8", labelsize=7, axis="x", rotation=25)
                ax_db.tick_params(colors="#94a3b8", labelsize=8, axis="y")
                ax_db.spines[:].set_color("#334155")
                ax_db.legend(fontsize=7.5, facecolor="#1e293b", edgecolor="#334155", labelcolor="#cbd5e1")
                ax_db.grid(True, alpha=0.1, color="#334155", axis="y")
                plt.tight_layout()
                st.pyplot(fig_debt_bar)
                plt.close(fig_debt_bar)

            with col_debtors:
                st.markdown("#### ⛔ Реєстр боржників")

                # Фільтри
                cat_filter = st.selectbox("Категорія:", ["Усі"] + DEBTOR_CATEGORIES, key="crm_cat_filter")
                status_filter = st.selectbox("Статус:", ["Усі","⛔ Відключено","⚠️ Попередження","🟡 Нагадування"], key="crm_status_filter")

                debtors_df = pd.DataFrame(st.session_state.crm_debtors)
                if cat_filter != "Усі":
                    debtors_df = debtors_df[debtors_df["Категорія"] == cat_filter]
                if status_filter != "Усі":
                    debtors_df = debtors_df[debtors_df["Статус"] == status_filter]
                debtors_df = debtors_df.sort_values("Борг (грн)", ascending=False)

                st.markdown(f"Знайдено: **{len(debtors_df)}** боржників")
                st.dataframe(
                    debtors_df[["Назва / ПІБ","Категорія","Борг (грн)","Місяців прострочення","Статус","Останній платіж"]],
                    use_container_width=True, hide_index=True, height=350
                )

                # Додати платіж
                st.markdown("#### ✏️ Зафіксувати платіж")
                with st.form("payment_form"):
                    debtor_names = [d["Назва / ПІБ"] for d in st.session_state.crm_debtors]
                    sel_debtor = st.selectbox("Боржник:", debtor_names, key="pay_debtor")
                    pay_amount = st.number_input("Сума платежу (грн):", min_value=0.0, value=5000.0, step=100.0)
                    pay_submitted = st.form_submit_button("💳 Зафіксувати", use_container_width=True)
                    if pay_submitted and pay_amount > 0:
                        for d in st.session_state.crm_debtors:
                            if d["Назва / ПІБ"] == sel_debtor:
                                d["Борг (грн)"] = max(0.0, round(d["Борг (грн)"] - pay_amount, 2))
                                d["Останній платіж"] = datetime.date.today().strftime("%d.%m.%Y")
                                if d["Борг (грн)"] == 0:
                                    d["Статус"] = "✅ Погашено"
                                break
                        st.success(f"✅ Платіж {pay_amount:,.0f} грн від «{sel_debtor}» зафіксовано!")
                        st.rerun()

        # ─────────────────────────────────────────────────────────────────
        # ПІДВКЛАДКА 3: Тарифний калькулятор
        # ─────────────────────────────────────────────────────────────────
        with crm_tab3:
            st.markdown("### 🧮 Тарифний калькулятор (Правила НЕК «Укренерго» 2026)")

            st.markdown("""
            <div style="background:#1e293b;border-radius:10px;padding:1rem 1.4rem;border:1px solid #334155;margin-bottom:1.2rem;">
              <div style="color:#93c5fd;font-weight:700;font-size:0.9rem;margin-bottom:0.5rem;">💡 Діючі роздрібні тарифи на електроенергію (2026)</div>
              <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:0.8rem;font-size:0.85rem;">
                <div style="background:#0f172a;border-radius:8px;padding:0.6rem 0.8rem;">
                  <div style="color:#64748b;font-size:0.75rem;">⚡ Одноставковий</div>
                  <div style="color:#38bdf8;font-weight:700;font-size:1.1rem;">{single} грн/кВт·год</div>
                  <div style="color:#475569;font-size:0.72rem;">цілодобово</div>
                </div>
                <div style="background:#0f172a;border-radius:8px;padding:0.6rem 0.8rem;">
                  <div style="color:#64748b;font-size:0.75rem;">🌞 Двозонний</div>
                  <div style="color:#fbbf24;font-weight:700;">День: {day} грн</div>
                  <div style="color:#60a5fa;font-weight:700;">Ніч: {night} грн</div>
                  <div style="color:#475569;font-size:0.72rem;">07:00–23:00 / 23:00–07:00</div>
                </div>
                <div style="background:#0f172a;border-radius:8px;padding:0.6rem 0.8rem;">
                  <div style="color:#64748b;font-size:0.75rem;">⚡🕐 Тризонний</div>
                  <div style="color:#ef4444;font-weight:700;">Пік: {peak} грн</div>
                  <div style="color:#fbbf24;font-weight:700;">Напівпік: {semi} грн</div>
                  <div style="color:#60a5fa;font-weight:700;">Провал/Ніч: {valley} грн</div>
                </div>
              </div>
            </div>
            """.format(
                single=TARIFF_SINGLE, day=TARIFF_DAY, night=TARIFF_NIGHT,
                peak=TARIFF_PEAK, semi=TARIFF_SEMI, valley=TARIFF_VALLEY
            ), unsafe_allow_html=True)

            calc_col1, calc_col2 = st.columns([1, 1])

            with calc_col1:
                st.markdown("#### ⚙️ Введіть показники лічильника")

                meter_type = st.radio(
                    "Тип лічильника:",
                    ["⚡ Одноставковий", "🌞 Двозонний", "⚡🕐 Тризонний"],
                    horizontal=False, key="meter_type"
                )

                if meter_type == "⚡ Одноставковий":
                    kwh_total = st.number_input("Споживання за місяць (кВт·год):", min_value=0.0, value=280.0, step=10.0)
                    kwh_day = kwh_peak = kwh_semi = kwh_valley = kwh_night = 0.0

                elif meter_type == "🌞 Двозонний":
                    st.caption("Зони: День (07:00–23:00) та Ніч (23:00–07:00)")
                    kwh_day   = st.number_input("День (кВт·год):", min_value=0.0, value=190.0, step=5.0, key="kwh_day_2z")
                    kwh_night = st.number_input("Ніч (кВт·год):", min_value=0.0, value=90.0,  step=5.0, key="kwh_night_2z")
                    kwh_total = kwh_day + kwh_night
                    kwh_peak  = kwh_semi = kwh_valley = 0.0

                else:  # Тризонний
                    st.caption("Зони: Пік (08–11, 20–22), Напівпік (решта), Ніч/Провал (23–07)")
                    kwh_peak   = st.number_input("Пік (кВт·год):",     min_value=0.0, value=60.0,  step=5.0, key="kwh_peak_3z")
                    kwh_semi   = st.number_input("Напівпік (кВт·год):",min_value=0.0, value=150.0, step=5.0, key="kwh_semi_3z")
                    kwh_valley = st.number_input("Ніч/Провал (кВт·год):",min_value=0.0, value=70.0, step=5.0, key="kwh_valley_3z")
                    kwh_total  = kwh_peak + kwh_semi + kwh_valley
                    kwh_day    = kwh_night = 0.0

                payer_type = st.selectbox("Категорія споживача:", ["🏠 Населення","🏢 Юридична особа","🌾 Агросектор"])
                prev_debt = st.number_input("Борг за попередній місяць (грн):", min_value=0.0, value=0.0, step=50.0)

            with calc_col2:
                st.markdown("#### 📄 Рахунок до оплати")

                # Розрахунок
                if meter_type == "⚡ Одноставковий":
                    charge_energy = round(kwh_total * TARIFF_SINGLE, 2)
                    breakdown = [("Споживання (одноставк.)", kwh_total, TARIFF_SINGLE, charge_energy)]
                elif meter_type == "🌞 Двозонний":
                    c_day   = round(kwh_day   * TARIFF_DAY,   2)
                    c_night = round(kwh_night * TARIFF_NIGHT, 2)
                    charge_energy = c_day + c_night
                    breakdown = [("День (07–23)", kwh_day, TARIFF_DAY, c_day),
                                 ("Ніч (23–07)", kwh_night, TARIFF_NIGHT, c_night)]
                else:
                    c_peak   = round(kwh_peak   * TARIFF_PEAK,   2)
                    c_semi   = round(kwh_semi   * TARIFF_SEMI,   2)
                    c_valley = round(kwh_valley * TARIFF_VALLEY, 2)
                    charge_energy = c_peak + c_semi + c_valley
                    breakdown = [("Пік (08–11, 20–22)", kwh_peak, TARIFF_PEAK, c_peak),
                                 ("Напівпік",           kwh_semi, TARIFF_SEMI, c_semi),
                                 ("Ніч/Провал (23–07)", kwh_valley, TARIFF_VALLEY, c_valley)]

                # ПДВ 20%
                pdv = round(charge_energy * 0.20, 2)
                total_with_pdv = round(charge_energy + pdv, 2)
                total_payable  = round(total_with_pdv + prev_debt, 2)
                _today = datetime.date.today()
                _period_label = f"{UA_MONTHS[_today.month - 1]} {_today.year}".upper()

                st.markdown(f"""
                <div style="background:#1e293b;border-radius:12px;padding:1.2rem 1.4rem;border:1px solid #334155;">
                  <div style="color:#93c5fd;font-size:0.8rem;font-weight:600;letter-spacing:2px;text-transform:uppercase;margin-bottom:0.8rem;">
                    🧾 РОЗРАХУНОК — {_period_label}
                  </div>
                  <table style="width:100%;font-size:0.85rem;border-collapse:collapse;color:#cbd5e1;">
                    <tr style="border-bottom:1px solid #334155;">
                      <th style="text-align:left;padding:4px 0;color:#64748b;">Зона</th>
                      <th style="text-align:right;color:#64748b;">кВт·год</th>
                      <th style="text-align:right;color:#64748b;">Тариф</th>
                      <th style="text-align:right;color:#64748b;">Сума</th>
                    </tr>
                    {"".join(f'<tr><td style="padding:4px 0">{b[0]}</td><td style="text-align:right">{b[1]:.1f}</td><td style="text-align:right">{b[2]}</td><td style="text-align:right;color:#38bdf8">{b[3]:.2f} грн</td></tr>' for b in breakdown)}
                    <tr style="border-top:1px solid #334155;">
                      <td colspan="3" style="padding:4px 0;color:#94a3b8;">Разом за енергію:</td>
                      <td style="text-align:right;color:#38bdf8;font-weight:700;">{charge_energy:.2f} грн</td>
                    </tr>
                    <tr>
                      <td colspan="3" style="padding:4px 0;color:#94a3b8;">ПДВ (20%):</td>
                      <td style="text-align:right;color:#94a3b8;">{pdv:.2f} грн</td>
                    </tr>
                    <tr>
                      <td colspan="3" style="padding:4px 0;color:#94a3b8;">Всього з ПДВ:</td>
                      <td style="text-align:right;color:#f1f5f9;font-weight:600;">{total_with_pdv:.2f} грн</td>
                    </tr>
                    {"<tr><td colspan='3' style='padding:4px 0;color:#f59e0b;'>Борг попереднього місяця:</td><td style='text-align:right;color:#f59e0b;'>" + f"{prev_debt:.2f} грн</td></tr>" if prev_debt > 0 else ""}
                  </table>
                  <div style="margin-top:1rem;background:#0f172a;border-radius:8px;padding:0.8rem 1rem;
                              display:flex;justify-content:space-between;align-items:center;">
                    <span style="color:#94a3b8;font-size:0.9rem;font-weight:600;">💳 ДО ОПЛАТИ:</span>
                    <span style="color:#22c55e;font-size:1.5rem;font-weight:800;">{total_payable:.2f} грн</span>
                  </div>
                  <div style="margin-top:0.5rem;font-size:0.75rem;color:#475569;">
                    {payer_type} · Тип: {meter_type} · Спожито: {kwh_total:.1f} кВт·год
                  </div>
                </div>
                """, unsafe_allow_html=True)

                # Порівняльна діаграма тарифних сценаріїв
                st.markdown("<div style='margin-top:1rem'></div>", unsafe_allow_html=True)
                if kwh_total > 0:
                    st.markdown("##### 📊 Порівняння вартості за типами лічильника")
                    # Оцінюємо однакове споживання для всіх 3 тарифів (розподіл 68/32 і 23/55/22)
                    c_single = round(kwh_total * TARIFF_SINGLE, 2)
                    c_double = round(kwh_total * 0.68 * TARIFF_DAY + kwh_total * 0.32 * TARIFF_NIGHT, 2)
                    c_triple = round(kwh_total * 0.23 * TARIFF_PEAK + kwh_total * 0.55 * TARIFF_SEMI + kwh_total * 0.22 * TARIFF_VALLEY, 2)

                    fig_comp, ax_comp = plt.subplots(figsize=(5, 2.8))
                    fig_comp.patch.set_facecolor("#0f172a")
                    ax_comp.set_facecolor("#1e293b")
                    labels_c = ["Одноставк.", "Двозонний", "Тризонний"]
                    vals_c   = [c_single, c_double, c_triple]
                    clrs_c   = ["#3b82f6","#f59e0b","#a855f7"]
                    bars_c   = ax_comp.bar(labels_c, vals_c, color=clrs_c, width=0.5, edgecolor="#0f172a")
                    ax_comp.bar_label(bars_c, fmt="%.0f грн", color="#f1f5f9", fontsize=9, padding=3)
                    ax_comp.set_ylabel("Вартість (грн)", color="#64748b", fontsize=8)
                    ax_comp.tick_params(colors="#94a3b8", labelsize=9)
                    ax_comp.spines[:].set_color("#334155")
                    ax_comp.grid(True, alpha=0.1, color="#334155", axis="y")
                    best = labels_c[vals_c.index(min(vals_c))]
                    ax_comp.set_title(f"Найвигідніший тариф: {best}", color="#22c55e", fontsize=9)
                    plt.tight_layout()
                    st.pyplot(fig_comp)
                    plt.close(fig_comp)

                    savings = round(max(vals_c) - min(vals_c), 2)
                    if savings > 0:
                        st.info(f"💡 Потенційна економія при переході на оптимальний тариф: **{savings:.2f} грн/міс** ({savings*12:.0f} грн/рік)")

        # Нижній рядок — кнопки дій
        st.markdown("---")
        act1, act2, act3 = st.columns(3)
        with act1:
            crm_csv = to_csv_bytes(pd.DataFrame([{
                "Дільниця": d["name"], "Споживачів": d["consumers_total"],
                "Сплатили": d["consumers_paid"], "Борг грн": d["debt_uah"],
                "Споживання кВт·год": d["consumption_kwh"]
            } for d in CRM_DISTRICTS]))
            st.download_button("📥 Повний CRM-звіт (.csv)", data=crm_csv,
                               file_name="crm_full_report.csv", mime="text/csv", use_container_width=True)
        with act2:
            st.download_button("📥 Реєстр боржників (.csv)", data=to_csv_bytes(pd.DataFrame(st.session_state.crm_debtors)),
                               file_name="crm_debtors.csv", mime="text/csv", use_container_width=True)
        with act3:
            if st.button("🔄 Оновити дані CRM", use_container_width=True):
                st.toast("✅ Дані CRM оновлено з бази!")
                st.rerun()

# ==========================================
# ⚖️ ВКЛАДКА: ВІЗУАЛІЗАЦІЯ ЕНЕРГОБАЛАНСУ (ENERGY BALANCE)
# ==========================================
def _fmt_int_ua(n):
    """Число з розділювачем розрядів «ʼ» (лише для чисел, без чіпання решти тексту)."""
    return f"{int(n):,}".replace(",", "ʼ")

if "energy_balance" in tab_map:
    with tab_map["energy_balance"]:
        st.title("⚖️ Візуалізація енергобалансу")
        st.caption(
            "Порівняння «Відпущено в мережу» та «Спожито споживачами» (за показниками обліку) по кожній "
            "дільниці. Розрив між ними — нетехнічні втрати: крадіжки електроенергії або несправні "
            f"лічильники. Розрив понад {ENERGY_LOSS_TRIGGER_PCT:.0f}% — тригер для негайної перевірки обліку."
        )

        balance_rows = []
        for d in CRM_DISTRICTS:
            released = d["released_kwh"]
            consumed = d["consumption_kwh"]
            loss_kwh = released - consumed
            loss_pct = round(loss_kwh / released * 100, 2) if released else 0.0
            if loss_pct > ENERGY_LOSS_TRIGGER_PCT:
                status_label, status_color = "🔴 Критичний розрив", "#ef4444"
            elif loss_pct > ENERGY_LOSS_TRIGGER_PCT * 0.6:
                status_label, status_color = "🟡 Підвищені втрати", "#f59e0b"
            else:
                status_label, status_color = "🟢 Технічна норма", "#22c55e"
            balance_rows.append({
                "id": d["id"], "Дільниця": d["name"], "СО": d["so"],
                "Відпущено, кВт·год": released, "Спожито, кВт·год": consumed,
                "Втрати, кВт·год": loss_kwh, "Втрати, %": loss_pct,
                "Статус": status_label, "_color": status_color,
            })

        total_released = sum(r["Відпущено, кВт·год"] for r in balance_rows)
        total_consumed = sum(r["Спожито, кВт·год"] for r in balance_rows)
        total_loss_kwh = total_released - total_consumed
        total_loss_pct = round(total_loss_kwh / total_released * 100, 2)
        critical_districts = [r for r in balance_rows if r["Статус"] == "🔴 Критичний розрив"]
        warn_districts = [r for r in balance_rows if r["Статус"] == "🟡 Підвищені втрати"]

        ek1, ek2, ek3, ek4 = st.columns(4)
        ek1.metric("⚡ Відпущено в мережу", f"{total_released/1_000_000:.1f} млн кВт·год")
        ek2.metric("🏠 Спожито споживачами", f"{total_consumed/1_000_000:.1f} млн кВт·год")
        ek3.metric("📉 Загальні втрати", f"{total_loss_pct}%", f"{total_loss_kwh/1_000_000:.2f} млн кВт·год", delta_color="inverse")
        ek4.metric("🔴 Дільниць з критичним розривом", len(critical_districts), delta_color="inverse")

        if critical_districts:
            crit_names = ", ".join(r["Дільниця"] for r in critical_districts)
            st.error(
                f"🚨 Виявлено розрив балансу понад {ENERGY_LOSS_TRIGGER_PCT:.0f}% по дільницях: **{crit_names}**. "
                "Ймовірні причини: несанкціоноване підключення, крадіжки електроенергії або несправні прилади обліку. "
                "Рекомендовано негайну перевірку обліку на місці."
            )
        elif warn_districts:
            st.warning(f"⚠️ {len(warn_districts)} дільниць(і) мають підвищені втрати — варто взяти на контроль.")
        else:
            st.success("✅ У всіх дільницях розрив балансу в межах технічної норми.")

        st.markdown("---")

        # ── Графік балансу по дільницях ──────────────────────
        st.markdown("#### 📊 Баланс «Відпущено vs Спожито» по дільницях")
        dist_labels = [r["Дільниця"].replace("СО «", "").replace("»", "") for r in balance_rows]
        released_vals = [r["Відпущено, кВт·год"] / 1_000_000 for r in balance_rows]
        consumed_vals = [r["Спожито, кВт·год"] / 1_000_000 for r in balance_rows]
        bar_colors_loss = [r["_color"] for r in balance_rows]

        fig_bal, ax_bal = plt.subplots(figsize=(11, 4.2))
        fig_bal.patch.set_facecolor("#0f172a")
        ax_bal.set_facecolor("#1e293b")
        x_pos = np.arange(len(dist_labels))
        bar_w = 0.35
        ax_bal.bar(x_pos - bar_w/2, released_vals, width=bar_w, color="#38bdf8", label="Відпущено в мережу", edgecolor="#0f172a")
        bars_consumed = ax_bal.bar(x_pos + bar_w/2, consumed_vals, width=bar_w, color=bar_colors_loss, label="Спожито (за облік.)", edgecolor="#0f172a")
        for i, r in enumerate(balance_rows):
            ax_bal.text(x_pos[i], max(released_vals[i], consumed_vals[i]) + 0.3,
                        f"{r['Втрати, %']}%", ha="center", color=r["_color"], fontsize=8, fontweight="bold")
        ax_bal.set_xticks(x_pos)
        ax_bal.set_xticklabels(dist_labels, color="#94a3b8", fontsize=7.5, rotation=20)
        ax_bal.tick_params(colors="#94a3b8", labelsize=8, axis="y")
        ax_bal.set_ylabel("млн кВт·год / місяць", color="#64748b", fontsize=8)
        ax_bal.spines[:].set_color("#334155")
        ax_bal.grid(True, alpha=0.1, color="#334155", axis="y")
        ax_bal.legend(fontsize=8, facecolor="#1e293b", edgecolor="#334155", labelcolor="#cbd5e1")
        ax_bal.set_title("Підпис над стовпчиками — % нетехнічних втрат (колір = рівень тригера)", color="#64748b", fontsize=8.5)
        plt.tight_layout()
        st.pyplot(fig_bal)
        plt.close(fig_bal)

        # ── Таблиця балансу ───────────────────────────────────
        st.markdown("#### 📋 Деталізація балансу по дільницях")
        balance_display_df = pd.DataFrame([{
            "Дільниця": r["Дільниця"],
            "Відпущено, кВт·год": r["Відпущено, кВт·год"],
            "Спожито, кВт·год": r["Спожито, кВт·год"],
            "Втрати, кВт·год": r["Втрати, кВт·год"],
            "Втрати, %": r["Втрати, %"],
            "Статус": r["Статус"],
        } for r in balance_rows])

        def _color_balance_status(val):
            colors = {"🔴 Критичний розрив": "#ef4444", "🟡 Підвищені втрати": "#f59e0b", "🟢 Технічна норма": "#22c55e"}
            return f"color: {colors.get(val, '#94a3b8')}; font-weight: bold"

        st.dataframe(style_map(balance_display_df.style, _color_balance_status, ["Статус"]),
                     use_container_width=True, hide_index=True)

        # ── Динаміка втрат за 12 місяців ──────────────────────
        st.markdown("#### 📈 Динаміка втрат (12 місяців)")
        selected_loss_districts = st.multiselect(
            "Оберіть дільниці для порівняння:",
            options=[d["name"] for d in CRM_DISTRICTS],
            default=[r["Дільниця"] for r in critical_districts] or [CRM_DISTRICTS[0]["name"]],
            key="energy_balance_district_select"
        )
        fig_loss_trend, ax_loss_trend = plt.subplots(figsize=(9, 3.6))
        fig_loss_trend.patch.set_facecolor("#0f172a")
        ax_loss_trend.set_facecolor("#1e293b")
        palette_loss = ["#38bdf8", "#a855f7", "#10b981", "#f59e0b", "#f87171", "#34d399", "#60a5fa", "#fbbf24"]
        for i, d in enumerate(CRM_DISTRICTS):
            if d["name"] in selected_loss_districts:
                monthly_loss = st.session_state.crm_monthly_loss[d["id"]]
                ax_loss_trend.plot(MONTHS_SHORT, monthly_loss, marker="o", markersize=4,
                                    linewidth=2, color=palette_loss[i % len(palette_loss)], label=d["name"][:20])
        ax_loss_trend.axhline(y=ENERGY_LOSS_TRIGGER_PCT, color="#ef4444", linestyle="--", linewidth=1.2,
                               alpha=0.8, label=f"Тригер {ENERGY_LOSS_TRIGGER_PCT:.0f}%")
        ax_loss_trend.set_ylabel("Втрати, %", color="#64748b", fontsize=8)
        ax_loss_trend.tick_params(colors="#94a3b8", labelsize=8)
        ax_loss_trend.spines[:].set_color("#334155")
        ax_loss_trend.legend(fontsize=7, facecolor="#1e293b", edgecolor="#334155", labelcolor="#cbd5e1", loc="upper left")
        ax_loss_trend.grid(True, alpha=0.1, color="#334155")
        plt.tight_layout()
        st.pyplot(fig_loss_trend)
        plt.close(fig_loss_trend)

        # ── Ініціювання позапланової перевірки (диспетчер/адмін) ──
        if user_role in ("dispatcher", "admin") and (critical_districts or warn_districts):
            st.markdown("---")
            st.markdown("#### 🕵️ Ініціювати позапланову перевірку обліку")
            trigger_options = [r["Дільниця"] for r in (critical_districts + warn_districts)]
            trigger_district = st.selectbox("Дільниця для перевірки:", trigger_options, key="energy_trigger_district")
            trigger_row = next(r for r in balance_rows if r["Дільниця"] == trigger_district)
            if st.button("🚨 Створити наряд на позапланову перевірку обліку", type="primary", use_container_width=True):
                now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                st.session_state.log_data.insert(0, {
                    "Час": now_str, "Тип": "Інспекція",
                    "Об'єкт": f"Дільниця: {trigger_district}",
                    "Опис": (
                        f"[{current_user['display_name']}] ⚖️ Виявлено розрив енергобалансу "
                        f"{trigger_row['Втрати, %']}% (відпущено {_fmt_int_ua(trigger_row['Відпущено, кВт·год'])} кВт·год, "
                        f"спожито {_fmt_int_ua(trigger_row['Спожито, кВт·год'])} кВт·год). Ініційовано позапланову перевірку "
                        f"приладів обліку та можливих несанкціонованих підключень."
                    ),
                    "Критичність": "Критична" if trigger_row["Статус"] == "🔴 Критичний розрив" else "Висока"
                })
                st.success(f"✅ Наряд на перевірку обліку по дільниці «{trigger_district}» створено та додано до журналу подій.")
                st.rerun()

        st.markdown("---")
        st.download_button("📥 Завантажити звіт енергобалансу (.csv)", data=to_csv_bytes(balance_display_df),
                           file_name="energy_balance_report.csv", mime="text/csv")

        with st.expander("ℹ️ Як читати цей звіт"):
            st.markdown(f"""
            * **Відпущено в мережу** — обсяг електроенергії, поданої в мережу дільниці (за показниками ТП/фідерів).
            * **Спожито споживачами** — сумарні показники комерційного обліку (лічильники споживачів).
            * **Втрати** = Відпущено − Спожито. Частина втрат є технічною нормою (нагрів провідників, трансформатори) — зазвичай до {ENERGY_LOSS_TRIGGER_PCT*0.6:.0f}%.
            * Розрив, що перевищує **{ENERGY_LOSS_TRIGGER_PCT:.0f}%**, вказує на ймовірні **нетехнічні втрати**:
              несанкціоновані підключення, розкрадання електроенергії або масові несправності лічильників —
              і є прямим тригером для позапланової перевірки обліку на дільниці.
            """)

# ==========================================
# ВКЛАДКА: ЖУРНАЛ ПОДІЙ
# ==========================================
if "log" in tab_map:
    with tab_map["log"]:
        st.title("📋 Журнал оперативних подій")
        st.markdown("""
        Централізований реєстр всіх комутаційних операцій, аварійних відключень та планових робіт.
        Використовуйте фільтри нижче для швидкого пошуку конкретних інцидентів.
        """)

        # Створення DataFrame
        df = pd.DataFrame(st.session_state.log_data)

        # --- Блок фільтрів ---
        with st.container(border=True):
            st.markdown("#### ⚙️ Панель фільтрації")
            f1, f2, f3, f4 = st.columns([2, 1.5, 1.5, 1])

            search_query = f1.text_input("🔍 Пошук за об'єктом:", placeholder="Наприклад: ТП-245...")
            type_filter = f2.selectbox("Тип події:", ["Усі типи", "Аварія", "Планове ТО", "Ремонт", "Інспекція"])
            crit_filter = f3.selectbox("Критичність:", ["Усі рівні", "Критична", "Висока", "Середня", "Низька"])

            # Логіка фільтрації
            if type_filter != "Усі типи": df = df[df["Тип"] == type_filter]
            if crit_filter != "Усі рівні": df = df[df["Критичність"] == crit_filter]
            if search_query: df = df[df["Об'єкт"].astype(str).str.contains(search_query, case=False, regex=False)]

        # --- Статистика по журналу ---
        c_stat1, c_stat2, c_stat3 = st.columns(3)
        c_stat1.metric("Всього записів", len(df))
        c_stat2.metric("Активних аварій", len(df[df["Тип"] == "Аварія"]))
        _log_total = len(st.session_state.log_data)
        c_stat3.metric("Рівень вибірки", f"{int((len(df) / _log_total) * 100) if _log_total else 0}%")

        st.markdown("<br>", unsafe_allow_html=True)

        # --- Таблиця журналу з умовним форматуванням ---
        def color_criticality(val):
            color = "#ef4444" if val == "Критична" else ("#f59e0b" if val == "Висока" else "#22c55e")
            return f'color: {color}; font-weight: bold'

        st.dataframe(
            style_map(df.style, color_criticality, ["Критичність"]),
            use_container_width=True,
            hide_index=True,
            column_config={
                "Час": st.column_config.TextColumn("Час фіксації"),
                "Об'єкт": st.column_config.TextColumn("Об'єкт мережі"),
                "Опис": st.column_config.TextColumn("Деталі події", width="large")
            }
        )

        # --- Блок дій ---
        col_act1, col_act2 = st.columns([1, 4])
        if col_act1.button("🔄 Оновити дані", use_container_width=True):
            st.rerun()

        with st.expander("ℹ️ Інструкція з роботи з журналом"):
            st.markdown("""
            * **Оперативність:** Журнал оновлюється в реальному часі.
            * **Критичність:** Записи з червоним маркером потребують негайного реагування (диспетчерська команда).
            * **Експорт:** Ви можете завантажити повний звіт у вкладці «Data Центр».
            * **Доступ:** Будь-які зміни в статусах об'єктів реєструються під логіном користувача, який виконав дію.
            """)

# ==========================================
# ВКЛАДКА: ПЛАНУВАННЯ ТО
# ==========================================
if "schedule" in tab_map:
    with tab_map["schedule"]:
        st.title("📅 Графік планового технічного обслуговування")
        st.subheader("➕ Додати нове завдання:")
        col_in1, col_in2, col_in3 = st.columns(3)
        with col_in1: plan_obj = st.selectbox("Вузол:", [o["name"] for o in st.session_state.objects])
        with col_in2: plan_date = st.date_input("Дата робіт", datetime.date.today() + datetime.timedelta(days=1))
        with col_in3: plan_desc = st.text_input("Опис робіт:", placeholder="Введіть опис...")
        if st.button("➕ Додати до графіка", use_container_width=True):
            if plan_desc:
                st.session_state.schedule_data.append({"Дата": str(plan_date), "Об'єкт": plan_obj, "Вид робіт": plan_desc, "Статус": "Заплановано"})
                st.success(f"✅ Роботи по {plan_obj} додано!")
                st.rerun()
            else:
                st.error("Вкажіть вид робіт.")
        st.divider()
        st.subheader("📋 Поточний графік:")
        st.table(pd.DataFrame(st.session_state.schedule_data))

# ==========================================
# ВКЛАДКА: DATA ЦЕНТР (тільки Адмін)
# ==========================================
def parse_objects_import(uploaded):
    """Читає CSV/XLSX/JSON з об'єктами мережі. Повертає (список валідних об'єктів, список проблем)."""
    name = uploaded.name.lower()
    if name.endswith(".csv"):
        raw = pd.read_csv(uploaded)
    elif name.endswith(".xlsx"):
        raw = pd.read_excel(uploaded)
    else:
        data = json.loads(uploaded.getvalue().decode("utf-8-sig"))
        if isinstance(data, dict):
            data = data.get("objects", [])
        raw = pd.DataFrame(data)
    required = ["name", "latitude", "longitude", "type"]
    missing = [c for c in required if c not in raw.columns]
    if missing:
        return [], [f"Відсутні обов'язкові поля: {', '.join(missing)}"]
    valid, problems = [], []
    existing = {o["name"].strip().lower() for o in st.session_state.objects}
    seen = set()
    for i, r in raw.iterrows():
        row_no = i + 2
        nm = str(r["name"]).strip()
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
        except (TypeError, ValueError):
            problems.append(f"Рядок {row_no}: некоректні координати")
            continue
        if not nm or nm.lower() == "nan":
            problems.append(f"Рядок {row_no}: порожня назва")
        elif not (-90 <= lat <= 90 and -180 <= lon <= 180):
            problems.append(f"Рядок {row_no} «{nm}»: координати поза діапазоном")
        elif str(r["type"]) not in GIS_OBJECT_TYPES:
            problems.append(f"Рядок {row_no} «{nm}»: невідомий тип «{r['type']}» (дозволено: {', '.join(GIS_OBJECT_TYPES)})")
        elif nm.lower() in existing or nm.lower() in seen:
            problems.append(f"Рядок {row_no} «{nm}»: об'єкт з такою назвою вже існує")
        else:
            seen.add(nm.lower())
            def _get(col, default):
                v = r[col] if col in raw.columns else default
                return default if (v is None or str(v) == "nan" or str(v).strip() == "") else str(v).strip()
            sub = _get("subdivision", list(st.session_state.org_structure.keys())[0])
            valid.append({
                "name": nm, "type": str(r["type"]),
                "status": _get("status", "Нормальна") if _get("status", "Нормальна") in GIS_STATUS_OPTIONS else "Нормальна",
                "desc": _get("desc", "Імпортовано з файлу."),
                "latitude": round(lat, 5), "longitude": round(lon, 5),
                "criticality": _get("criticality", "Середня") if _get("criticality", "Середня") in GIS_CRITICALITY_OPTIONS else "Середня",
                "subdivision": sub if sub in st.session_state.org_structure else list(st.session_state.org_structure.keys())[0],
            })
    return valid, problems

if "data" in tab_map:
    with tab_map["data"]:
        st.title("💾 Data-Центр: Архітектура та Синхронізація")

        # Вступний текст
        st.markdown("""
        Вітаємо в панелі управління даними. Тут здійснюється контроль за цілісністю бази даних,
        оперативне вивантаження звітів для аналітичних відділів та імпорт оновлених конфігурацій
        мереж. **Всі дії в цьому розділі протоколюються системою безпеки.**
        """)

        # Рядок з метриками Data-центру
        d1, d2, d3 = st.columns(3)
        d1.metric("Журнал подій", f"{len(st.session_state.log_data)} записів", "Актуально")
        d2.metric("Об'єктів мережі", f"{len(st.session_state.objects)}", "Синхронізовано")
        d3.metric("Резервних копій", "12", "Автоматично")

        st.divider()

        col_exp, col_imp = st.columns([1, 1.2], gap="large")

        with col_exp:
            st.subheader("📤 Експорт даних")
            st.markdown("""
            Використовуйте експорт для створення копій звітів.
            Система автоматично формує файли згідно з регламентом АТ «Вінницяобленерго».
            """)

            curr_df = pd.DataFrame(st.session_state.log_data)

            # Експорт кнопок
            c_exp1, c_exp2 = st.columns(2)
            c_exp1.download_button("📥 CSV-лог", data=to_csv_bytes(curr_df), file_name="voe_log_export.csv",
                                   mime="text/csv", use_container_width=True)

            buffer = io.BytesIO()
            with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
                csv_safe(curr_df).to_excel(writer, index=False, sheet_name='Журнал Подій')
            c_exp2.download_button("📊 Excel-звіт", data=buffer.getvalue(), file_name="voe_report.xlsx",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                   use_container_width=True)

            json_data = json.dumps(st.session_state.log_data, indent=4, ensure_ascii=False)
            st.download_button("📜 JSON-конфіг (Full Backup)", data=json_data, file_name="system_config.json",
                               mime="application/json", use_container_width=True)

        with col_imp:
            st.subheader("📥 Імпорт та Синхронізація")
            st.warning("Увага: Імпорт конфігурацій змінює поточний стан ГІС-системи (додає об'єкти мережі).")
            st.markdown("""
            Завантажте файл оновлення мережі або реєстр нових об'єктів.
            **Вимоги до файлу:**
            * Формат: .csv (UTF-8), .xlsx або .json
            * Обов'язкові поля: `name`, `latitude`, `longitude`, `type` (Опора / Підстанція / Центр клієнтів)
            * Необов'язкові: `status`, `criticality`, `subdivision`, `desc`
            * Об'єкти з уже наявною назвою пропускаються.
            """)

            uploaded_file = st.file_uploader("Оберіть файл для завантаження:", type=["csv", "xlsx", "json"])

            if uploaded_file is not None:
                st.info(f"📁 Файл: **{uploaded_file.name}** ({uploaded_file.size} bytes)")
                try:
                    import_valid, import_problems = parse_objects_import(uploaded_file)
                except Exception as e:
                    import_valid, import_problems = [], [f"Не вдалося прочитати файл: {e}"]

                if import_problems:
                    with st.expander(f"⚠️ Проблеми у файлі ({len(import_problems)})", expanded=not import_valid):
                        for p in import_problems[:50]:
                            st.write("•", p)
                if import_valid:
                    st.success(f"✅ Готово до імпорту: {len(import_valid)} об'єктів.")
                    st.dataframe(pd.DataFrame(import_valid)[["name", "type", "latitude", "longitude", "status", "subdivision"]],
                                 use_container_width=True, hide_index=True, height=200)
                    if st.button("🚀 Застосувати зміни в БД", type="primary", use_container_width=True):
                        st.session_state.objects.extend(import_valid)
                        st.session_state.gis_object_counter += len(import_valid)
                        now_str = datetime.datetime.now().strftime("%d.%m %H:%M")
                        st.session_state.log_data.insert(0, {
                            "Час": now_str, "Тип": "Інспекція", "Об'єкт": "Data Центр",
                            "Опис": f"[{current_user['display_name']}] 💾 Імпорт об'єктів з файлу «{uploaded_file.name}»: додано {len(import_valid)}, пропущено {len(import_problems)}.",
                            "Критичність": "Висока",
                        })
                        st.session_state.gis_edit_log.insert(0, {
                            "Час": now_str, "Дія": "Імпорт", "Об'єкт": f"{len(import_valid)} шт.", "Тип": "—",
                            "Координати": "—", "Автор": current_user["display_name"],
                        })
                        st.balloons()
                        st.success(f"Імпортовано об'єктів: {len(import_valid)}.")
                else:
                    st.error("Немає жодного валідного об'єкта для імпорту.")

        st.divider()

        # Додаткова технічна інформація
        with st.expander("ℹ️ Технічні примітки для Адміністратора"):
            st.markdown("""
            * **Синхронізація:** Дані синхронізуються з центральним сервером кожні 15 хвилин.
            * **Логи:** Користувач `admin` має доступ до розширеного аудиту дій.
            * **Безпека:** Якщо ви помітили невідповідність у даних (наприклад, зсув координат),
              негайно запустіть скрипт `verify_integrity()` через консоль розробника.
            * **Підтримка:** При виникненні помилок під час імпорту звертайтеся до внутрішнього
              порталу IT-департаменту (Ticket ID: #VOE-9902).
            """)

        st.subheader("⚙️ Службові налаштування")
        col_s1, col_s2 = st.columns(2)
        col_s1.toggle("Автоматичне резервне копіювання", value=True)
        col_s2.toggle("Деталізоване логування запитів (Debug Mode)", value=False)

# ==========================================
# ВКЛАДКА: УПРАВЛІННЯ ДОСТУПОМ (тільки Адмін)
# ==========================================
if "users" in tab_map:
    with tab_map["users"]:
        st.title("👥 Управління правами доступу користувачів")
        st.info("ℹ️ Ця вкладка доступна виключно адміністраторам системи.")
        st.subheader("📋 Облікові записи системи")
        users_display = []
        for login, data in ACTIVE_USERS.items():
            users_display.append({
                "Логін": login, "Ім'я та посада": data["display_name"],
                "Підрозділ": data["subdivision"], "Роль": ROLE_LABELS.get(data["role"], data["role"]),
                "Доступні вкладки": ", ".join(t[0] for t in TAB_DEFINITIONS[ROLE_TO_TAB_SET.get(data["role"],"brigade_tabs")])
            })
        st.dataframe(pd.DataFrame(users_display), use_container_width=True, hide_index=True)
        st.divider()
        st.subheader("🔐 Матриця доступу за ролями")
        matrix_data = []
        all_tabs = list(dict.fromkeys(t[0] for tabs in TAB_DEFINITIONS.values() for t in tabs))
        for role_key, role_label in ROLE_LABELS.items():
            tab_set_key = ROLE_TO_TAB_SET.get(role_key, "brigade_tabs")
            role_tabs = [t[0] for t in TAB_DEFINITIONS[tab_set_key]]
            row = {"Роль": role_label}
            for tab in all_tabs:
                row[tab] = "✅" if tab in role_tabs else "🚫"
            matrix_data.append(row)
        st.dataframe(pd.DataFrame(matrix_data).set_index("Роль"), use_container_width=True)

if "board" in tab_map:
    with tab_map["board"]:
        board.render(REQUEST_PRIORITY_SLA_HOURS, csv_safe, BRIGADE_NAMES,
                     list(NOTIFY_PRIORITIES), NOTIFY_CHANNELS)

if "incidents" in tab_map:
    with tab_map["incidents"]:
        incidents.render(current_user, user_role, BRIGADE_NAMES,
                         list(NOTIFY_PRIORITIES)[0], NOTIFY_CHANNELS[0],
                         check_stock_warnings_for_object, render_stock_warnings)

extras.render(tab_map, role=user_role, user=current_user, safe=csv_safe,
              ppe=get_ppe_status, off=get_off_hours_for_queue,
              questions=LMS_QUESTION_BANK)

shared_store.sync()
