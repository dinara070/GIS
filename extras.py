"""Додаткові інструменти для кожного розділу та оформлення."""
import datetime as dt, json, math
import pandas as pd
import streamlit as st

CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;700&display=swap');
html,body,.stApp,button,input,textarea{font-family:'Golos Text',sans-serif}
h1{font-size:1.9rem!important;border-left:6px solid #F2B233;padding-left:14px!important}
div[data-testid="stMetric"]{background:#18293D;border-top:2px solid #F2B233;border-radius:4px;padding:12px 16px}
.stTabs [data-baseweb="tab-list"] button[aria-selected="true"]{border-bottom:3px solid #F2B233!important}
.stButton button,.stDownloadButton button{border-radius:4px;font-weight:500}
</style>"""
S = st.session_state

def rows(key): return S.get(key, [])

def table(data, g):
    st.dataframe(g["csv_safe"](pd.DataFrame(data)), hide_index=True)

def home(g):
    bad = sum(o["status"] == "АВАРІЯ" for o in S.objects)
    warn = sum(o["status"] == "Попередження" for o in S.objects)
    score = max(0, 100 - round((bad * 100 + warn * 40) / max(len(S.objects), 1)))
    st.metric("Індекс здоров’я мережі", f"{score} / 100", f"аварій: {bad}, попереджень: {warn}", delta_color="off")
    st.progress(score / 100)

def map_(g):
    names = [o["name"] for o in S.objects]
    a, b = st.columns(2)
    p = S.objects[names.index(a.selectbox("Звідки виїжджає бригада", names, key="x_from"))]
    q = S.objects[names.index(b.selectbox("Куди", names, index=len(names) - 1, key="x_to"))]
    y = (q["latitude"] - p["latitude"]) * 111
    x = (q["longitude"] - p["longitude"]) * 111 * math.cos(math.radians(p["latitude"]))
    km = math.hypot(x, y) * 1.3
    st.metric("Орієнтовний час доїзду", f"{km / 50 * 60:.0f} хв", f"≈ {km:.1f} км при 50 км/год", delta_color="off")

def gis_editor(g):
    o, issues = S.objects, []
    for i, p in enumerate(o):
        for q in o[i + 1:]:
            if p["name"] == q["name"]:
                issues.append(f"Дублікат назви: {p['name']}")
            elif abs(p["latitude"] - q["latitude"]) < .0005 and abs(p["longitude"] - q["longitude"]) < .0008:
                issues.append(f"Майже збігаються: {p['name']} і {q['name']}")
    if issues: table({"Зауваження": issues}, g)
    else: st.success("Дублікатів і накладених точок немає.")

def assets(g):
    need = [{"СО": i["СО"], "Найменування": i["Найменування"], "Замовити": i["Мін. запас"] * 2 - i["Кількість"]}
            for i in rows("inventory") if i["Кількість"] < i["Мін. запас"]]
    if not need: return st.success("Усі запаси вище мінімуму.")
    table(need, g)
    st.download_button("Завантажити заявку на закупівлю", g["to_csv_bytes"](pd.DataFrame(need)), "zakupivlia.csv", key="x_buy")

def requests_(g):
    res = []
    for r in rows("client_requests"):
        if r.get("Статус") in ("Виконано", "Закрито", "Відхилено"): continue
        limit = g["REQUEST_PRIORITY_SLA_HOURS"].get(r.get("Пріоритет"), 72)
        left = limit - (dt.datetime.now() - r["_created_dt"]).total_seconds() / 3600
        res.append({"Заявка": r["id"], "Пріоритет": r.get("Пріоритет"), "Залишилось, год": round(left, 1)})
    st.metric("Прострочені заявки", sum(r["Залишилось, год"] < 0 for r in res))
    table(sorted(res, key=lambda r: r["Залишилось, год"]), g)

def notifications(g):
    text = st.text_area("Перевірити текст SMS перед відправкою", key="x_sms")
    n, one = len(text), 160 if text.isascii() else 70
    part = one if n <= one else (153 if text.isascii() else 67)
    st.caption(f"Символів: {n}. SMS-частин: {math.ceil(n / part)}.")

def safety(g):
    soon = []
    for p in rows("ppe_inventory"):
        d = g["get_ppe_next_test_date"](p)
        d = d.date() if isinstance(d, dt.datetime) else d
        days = (d - dt.date.today()).days
        if days <= 30: soon.append({"Бригада": p["Бригада"], "ЗІЗ": p["Тип ЗІЗ"], "Інв. №": p["Інв. №"], "Днів": days})
    if soon: table(sorted(soon, key=lambda r: r["Днів"]), g)
    else: st.success("Найближчі 30 днів випробувань ЗІЗ не заплановано.")

def documents(g):
    s = pd.Series([p["Статус"] for p in rows("permits")], dtype=str).value_counts()
    st.bar_chart(s, horizontal=True)

def lms(g):
    best = {}
    for a in rows("lms_test_attempts"):
        score = a["correct_count"] / g["LMS_TEST_QUESTIONS_COUNT"] * 100
        best[a["employee_name"]] = max(score, best.get(a["employee_name"], 0))
    table([{"Працівник": k, "Найкращий результат, %": round(v)} for k, v in sorted(best.items(), key=lambda x: -x[1])], g)

def ukrenergo(g):
    q = st.selectbox("Ваша черга", g["GPV_QUEUES"], key="x_queue")
    sch = S.gpv_schedule[q]
    now = dt.datetime.now().hour
    change = next((h for h in range(1, 25) if sch[(now + h) % 24] != sch[now]), None)
    state = "Світло є" if sch[now] else "Відключення"
    st.metric("Зараз за графіком", state, f"зміна о {(now + change) % 24:02d}:00" if change else "без змін протягом доби", delta_color="off")

def mobile(g):
    a, b = st.columns(2)
    p = a.number_input("Навантаження, кВт", .1, 1000.0, 10.0, key="x_kw")
    phases = b.radio("Мережа", [220, 380], horizontal=True, key="x_v")
    i = p * 1000 / (phases * .95 * (math.sqrt(3) if phases == 380 else 1))
    st.metric("Розрахунковий струм (cos φ = 0,95)", f"{i:.1f} А")

def structure(g):
    q = st.text_input("Знайти, яка СО обслуговує дільницю", key="x_so").strip().lower()
    table([{"СО": so, "База": v["база"], "Дільниця": d} for so, v in S.org_structure.items()
           for d in v["дільниці"] if q in d.lower()], g)

def analytics(g):
    d = pd.DataFrame(S.log_data)
    if not d.empty: st.bar_chart(d["Об'єкт"].value_counts().head(5), horizontal=True)

def diagnostics(g):
    a, b, c = st.columns(3)
    kva = a.number_input("Потужність трансформатора, кВА", 25, 10000, 630, key="x_kva")
    load = b.number_input("Навантаження, кВт", 0, 10000, 400, key="x_load")
    t = c.slider("Температура повітря, °C", -30, 45, 20, key="x_t")
    k = load / .9 / kva * 100
    lim = 100 - max(0, t - 30)
    (st.error if k > lim else st.warning if k > lim * .8 else st.success)(
        f"Завантаження {k:.0f}% за орієнтовної межі {lim}%. Це спрощена оцінка, не паспортний розрахунок.")

def crm(g):
    debtors = rows("crm_debtors")
    if not debtors: return st.info("Боржників немає.")
    i = st.selectbox("Боржник", range(len(debtors)), format_func=lambda i: debtors[i]["Назва / ПІБ"], key="x_debtor")
    d = debtors[i]
    months = st.slider("Розстрочка, місяців", 2, 24, 6, key="x_months")
    st.metric("Щомісячний платіж", f"{d['Борг (грн)'] / months:,.0f} грн".replace(",", " "))

def energy_balance(g):
    price = st.number_input("Ціна кВт·год, грн", .5, 20.0, 4.32, key="x_price")
    cut = st.slider("Зменшити втрати на, %", 1, 50, 10, key="x_cut")
    loss = sum(d["released_kwh"] - d["consumption_kwh"] for d in g["CRM_DISTRICTS"])
    st.metric("Можлива економія", f"{loss * cut / 100 * price / 1e6:.2f} млн грн")

def log(g):
    q = st.text_input("Пошук у журналі", key="x_log").lower()
    table([r for r in S.log_data if q in " ".join(map(str, r.values())).lower()], g)

def schedule(g):
    ev = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//GIS//UK"]
    for n, r in enumerate(S.schedule_data):
        day = str(r["Дата"]).replace("-", "")
        title = f"{r['Вид робіт']} ({r['Об' + chr(39) + 'єкт']})".replace("\n", " ").replace(",", "\\,").replace(";", "\\;")
        ev += ["BEGIN:VEVENT", f"UID:to-{n}-{day}@gis", f"DTSTAMP:{dt.datetime.utcnow():%Y%m%dT%H%M%SZ}",
               f"DTSTART;VALUE=DATE:{day}", f"SUMMARY:{title}", "END:VEVENT"]
    st.download_button("Додати план ТО в календар (.ics)", "\r\n".join(ev + ["END:VCALENDAR"]), "plan_to.ics", "text/calendar", key="x_ics")

def data(g):
    keys = ["objects", "log_data", "schedule_data", "inventory", "permits", "client_requests"]
    dump = json.dumps({k: rows(k) for k in keys}, ensure_ascii=False, default=str, indent=1)
    st.download_button("Завантажити резервну копію (JSON)", dump, "backup.json", "application/json", key="x_backup")

def users(g):
    p = st.text_input("Перевірити надійність нового пароля", type="password", key="x_pwd")
    score = sum([len(p) >= 12, any(c.isupper() for c in p), any(c.islower() for c in p),
                 any(c.isdigit() for c in p), any(not c.isalnum() for c in p)])
    st.progress(score / 5, text=["Дуже слабкий", "Дуже слабкий", "Слабкий", "Середній", "Добрий", "Надійний"][score])

TOOLS = {
    "home": ("Здоров’я мережі", home), "map": ("Час доїзду", map_), "gis_editor": ("Перевірка топології", gis_editor),
    "assets": ("Автозаявка на закупівлю", assets), "requests": ("Контроль термінів", requests_),
    "notifications": ("Лічильник SMS", notifications), "safety": ("Випробування ЗІЗ", safety),
    "documents": ("Наряди за статусами", documents), "lms": ("Рейтинг знань", lms), "ukrenergo": ("Коли світло", ukrenergo),
    "mobile": ("Калькулятор струму", mobile), "structure": ("Пошук дільниці", structure),
    "analytics": ("Найпроблемніші об’єкти", analytics), "diagnostics": ("Перевантаження трансформатора", diagnostics),
    "crm": ("Розстрочка боргу", crm), "energy_balance": ("Економія від зниження втрат", energy_balance),
    "log": ("Пошук подій", log), "schedule": ("Експорт у календар", schedule), "data": ("Резервна копія", data),
    "users": ("Надійність пароля", users),
}

def render(tab_map, g):
    st.markdown(CSS, unsafe_allow_html=True)
    for key, tab in tab_map.items():
        if key in TOOLS:
            title, tool = TOOLS[key]
            with tab:
                st.divider()
                st.subheader(title)
                try:
                    tool(g)
                except Exception as e:
                    st.warning(f"Інструмент «{title}» не зміг обробити дані: {e}")
