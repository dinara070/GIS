"""По одній корисній функції в кожному розділі."""
import datetime as dt
import json
import math
import secrets

import pandas as pd
import streamlit as st

H = {}
OPEN = {'lms', 'log', 'diagnostics', 'schedule', 'data', 'structure', 'analytics'}


def add(tab, title):
    def wrap(fn):
        H[tab] = (title, fn)
        return fn
    return wrap


def table(rows, empty="Записів немає."):
    if len(rows):
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    else:
        st.success(empty)


def obj(label, key):
    by = {o["name"]: o for o in st.session_state.objects}
    return by.get(st.selectbox(label, list(by), key=key))


@add("home", "Передача зміни")
def home(c):
    s = st.session_state
    bad = [f"{o['name']} ({o['status']})" for o in s.objects if o["status"] != "Нормальна"]
    opened = sum(r["Статус"] not in ("Виконано", "Відхилено") for r in s.client_requests)
    text = (f"Зміна {dt.datetime.now():%d.%m.%Y %H:%M}\nПроблемні об'єкти: {', '.join(bad) or 'немає'}\n"
            f"Відкритих заявок: {opened}\n")
    note = st.text_area("Примітка наступній зміні", key="x_note")
    st.download_button("Завантажити рапорт", text + note, "raport.txt", key="x_rep")


@add("map", "Відстань між об'єктами")
def map_(c):
    a, b = obj("Звідки", "x_a"), obj("Куди", "x_b")
    if a and b:
        p1, p2 = math.radians(a["latitude"]), math.radians(b["latitude"])
        h = (math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2)
             * math.sin(math.radians(b["longitude"] - a["longitude"]) / 2) ** 2)
        st.metric("По прямій", f"{12742 * math.asin(math.sqrt(h)):.1f} км")


@add("gis_editor", "Перевірка якості даних")
def gis(c):
    names = [o["name"] for o in st.session_state.objects]
    issues = []
    for o in st.session_state.objects:
        if names.count(o["name"]) > 1:
            issues.append({"Об'єкт": o["name"], "Проблема": "Дубль назви"})
        if not (48 <= o["latitude"] <= 49.9 and 27.3 <= o["longitude"] <= 30.1):
            issues.append({"Об'єкт": o["name"], "Проблема": "Координати поза областю"})
    table(issues, "Дублів і помилкових координат не знайдено.")


@add("assets", "Список на закупівлю")
def assets(c):
    rows = [{"СО": i["СО"], "Найменування": i["Найменування"], "Замовити": i["Мін. запас"] - i["Кількість"],
             "Одиниця": i["Одиниця"]} for i in st.session_state.inventory if i["Кількість"] < i["Мін. запас"]]
    table(rows, "Запаси в нормі.")
    if rows:
        st.download_button("Завантажити CSV", c["safe"](pd.DataFrame(rows)).to_csv(index=False).encode("utf-8-sig"),
                           "zakupivlia.csv", key="x_buy")


@add("requests", "Готова відповідь клієнту")
def requests(c):
    by = {r["id"]: r for r in st.session_state.client_requests}
    rid = st.selectbox("Заявка", list(by), key="x_req")
    if rid:
        r = by[rid]
        st.code(f"Доброго дня! Ваше звернення {rid} ({r['Тип звернення']}) має статус «{r['Статус']}». "
                "Дякуємо, що повідомили нас.", language=None, wrap_lines=True)


@add("notifications", "Позначити все прочитаним")
def notes(c):
    login = c["user"]["login"]
    if st.button("Позначити мої сповіщення прочитаними", key="x_read"):
        for n in st.session_state.notifications:
            mine = c["role"] != "brigade" or n["Отримувач"] in ("Усі бригади", c["user"]["subdivision"])
            if mine and login not in n["Прочитано_ким"]:
                n["Прочитано_ким"].append(login)
        st.toast("Позначено")


@add("safety", "ЗІЗ: випробування в найближчі 30 днів")
def safety(c):
    table([{"Бригада": i["Бригада"], "ЗІЗ": i["Тип ЗІЗ"], "Інв. №": i["Інв. №"], "Днів": c["ppe"](i)[2]}
           for i in st.session_state.ppe_inventory if c["ppe"](i)[2] <= 30], "Термінових випробувань немає.")


@add("documents", "Незакриті наряди за строком дії")
def documents(c):
    rows = [{k: p[k] for k in ("id", "Об'єкт", "Бригада", "Термін дії до", "Статус")}
            for p in st.session_state.permits if p["Статус"] != "Закрито"]
    table(sorted(rows, key=lambda r: dt.datetime.strptime(r["Термін дії до"], "%d.%m.%Y %H:%M")))


@add("lms", "Тренажер: одне питання без оцінки")
def lms(c):
    bank = {q["question"]: q for q in c["questions"]}
    topic = st.selectbox("Тема", sorted({q["topic"] for q in bank.values()}), key="x_topic")
    q = bank[st.selectbox("Питання", [t for t, v in bank.items() if v["topic"] == topic], key="x_qn")]
    pick = st.radio("Ваша відповідь", q["options"], index=None, key=f"x_ans_{q['id']}")
    if pick:
        right = q["options"][q["correct"]]
        if pick == right:
            st.success("Правильно!")
        else:
            st.error(f"Ні. Правильна відповідь: {right}")


@add("ukrenergo", "Коли не буде світла")
def gpv(c):
    q = st.selectbox("Черга", list(st.session_state.gpv_schedule), key="x_q")
    off = c["off"](q)
    st.write(", ".join(f"{h:02d}:00–{h + 1:02d}:00" for h in off) or "Відключень не заплановано.")


@add("mobile", "Маршрут до об'єкта")
def mobile(c):
    o = obj("Об'єкт", "x_route")
    if o:
        st.link_button("Відкрити в Google Maps",
                       f"https://www.google.com/maps/dir/?api=1&destination={o['latitude']},{o['longitude']}")


@add("structure", "Паспорт структурної одиниці")
def structure(c):
    s = st.session_state
    so = st.selectbox("СО", list(s.org_structure), key="x_so")
    objs = [o for o in s.objects if o["subdivision"] == so]
    low = [i for i in s.inventory if i["СО"] == so and i["Кількість"] < i["Мін. запас"]]
    a, b, d = st.columns(3)
    a.metric("Об'єктів", len(objs))
    b.metric("З відхиленнями", sum(o["status"] != "Нормальна" for o in objs))
    d.metric("Дефіцит позицій", len(low))
    st.write("Дільниці: " + ", ".join(s.org_structure[so]["дільниці"]))
    table([{"Об'єкт": o["name"], "Стан": o["status"], "Критичність": o["criticality"]} for o in objs],
          "Об'єктів ще не додано.")


@add("analytics", "Рейтинг ризику: куди їхати спочатку")
def analytics(c):
    weight = {"Критична": 4, "Висока": 3, "Середня": 2, "Низька": 1}
    state = {"АВАРІЯ": 5, "Попередження": 2}
    rows = []
    for o in st.session_state.objects:
        events = sum(e["Об'єкт"] == o["name"] for e in st.session_state.log_data)
        score = weight.get(o["criticality"], 1) + state.get(o["status"], 0) + events
        rows.append({"Об'єкт": o["name"], "Бали": score, "Стан": o["status"], "Подій": events})
    rows.sort(key=lambda r: -r["Бали"])
    st.caption("Бали = критичність (1–4) + стан (аварія 5, попередження 2) + кількість подій у журналі")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, column_config={
        "Бали": st.column_config.ProgressColumn(min_value=0, max_value=max([r["Бали"] for r in rows] + [1]),
                                                format="%d")})


@add("diagnostics", "Падіння напруги в лінії 0,4 кВ")
def diag(c):
    a, b = st.columns(2)
    power = a.number_input("Навантаження, кВт", 0.1, 500.0, 30.0, key="x_p")
    length = b.number_input("Довжина лінії, м", 1.0, 5000.0, 300.0, key="x_l")
    area = a.selectbox("Переріз алюмінієвого проводу, мм²", [16, 25, 35, 50, 70, 95, 120], 3, key="x_s")
    cos = b.slider("cos φ", 0.7, 1.0, 0.9, key="x_cos")
    amps = power * 1000 / (math.sqrt(3) * 380 * cos)
    ohm_km = 29.4 / area * cos + 0.35 * math.sqrt(1 - cos ** 2)
    drop = math.sqrt(3) * amps * ohm_km * length / 1000 / 380 * 100
    a.metric("Струм", f"{amps:.0f} А")
    b.metric("Падіння напруги", f"{drop:.1f} %")
    show = st.success if drop <= 5 else st.warning if drop <= 10 else st.error
    show("У межах 5%." if drop <= 5 else "Понад 5%: перевірте переріз або довжину лінії.")
    st.caption("Орієнтовно: трифазна повітряна лінія, навантаження в кінці, x = 0,35 Ом/км. "
               "Допустимий струм проводу перевіряйте окремо.")


@add("crm", "Калькулятор розстрочки боргу")
def crm(c):
    by = {d["Назва / ПІБ"]: d["Борг (грн)"] for d in st.session_state.crm_debtors}
    who = st.selectbox("Боржник", list(by), key="x_debt")
    months = st.slider("Місяців", 2, 24, 6, key="x_m")
    if who:
        st.metric("Щомісячний платіж", f"{by[who] / months:,.2f} грн".replace(",", " "))


@add("energy_balance", "Калькулятор втрат")
def balance(c):
    sent = st.number_input("Відпущено в мережу, кВт·год", 1.0, value=1000.0, key="x_in")
    used = st.number_input("Спожито, кВт·год", 0.0, value=900.0, key="x_out")
    st.metric("Втрати", f"{(sent - used) / sent:.1%}", f"{sent - used:,.0f} кВт·год", delta_color="off")


@add("log", "Новий запис та історія об'єкта")
def log(c):
    new, history = st.tabs(["Додати подію", "Історія об'єкта"])
    with new:
        o = obj("Об'єкт", "x_lo")
        kind = st.selectbox("Тип", ["Аварія", "Ремонт", "Інспекція", "Планове ТО"], key="x_lk")
        level = st.select_slider("Критичність", ["Низька", "Середня", "Висока", "Критична"], key="x_lv")
        text = st.text_input("Що сталося", key="x_lt")
        if st.button("Записати в журнал", key="x_ladd"):
            if o and text.strip():
                st.session_state.log_data.insert(0, {
                    "Час": f"{dt.datetime.now():%d.%m %H:%M}", "Тип": kind, "Об'єкт": o["name"],
                    "Опис": f"{text.strip()} ({c['user']['display_name']})", "Критичність": level})
                st.rerun()
            st.warning("Опишіть подію.")
    with history:
        o = obj("Показати історію", "x_hist")
        if o:
            table([e for e in st.session_state.log_data if e["Об'єкт"] == o["name"]], "Подій не було.")


@add("schedule", "Прострочені роботи та календар")
def schedule(c):
    jobs = st.session_state.schedule_data
    today = f"{dt.date.today():%Y-%m-%d}"
    late = [j for j in jobs if j["Дата"] < today and j["Статус"] != "Виконано"]
    st.metric("Прострочено", len(late))
    for n, j in enumerate(late):
        a, b = st.columns([4, 1])
        a.text(f"{j['Дата']}  {j['Вид робіт']}  ({j["Об'єкт"]})")
        if b.button("Виконано", key=f"x_done{n}"):
            j["Статус"] = "Виконано"
            st.rerun()
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//GIS dispatch//UK"]
    for n, j in enumerate(jobs):
        title = f"{j["Об'єкт"]}: {j['Вид робіт']}".replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")
        lines += ["BEGIN:VEVENT", f"UID:to-{n}@gis", f"DTSTAMP:{dt.datetime.now():%Y%m%dT%H%M%S}",
                  f"DTSTART;VALUE=DATE:{j['Дата'].replace('-', '')}", "SUMMARY:" + title, "END:VEVENT"]
    st.download_button("Додати графік у календар (.ics)", "\r\n".join(lines + ["END:VCALENDAR"]),
                       "grafik.ics", key="x_ics")


@add("data", "Перевірка цілісності даних")
def integrity(c):
    s = st.session_state
    known = {o["name"] for o in s.objects}
    sources = {"Журнал подій": s.log_data, "Графік ТО": s.schedule_data, "Наряди": s.permits}
    rows = [{"Розділ": name, "Невідомий об'єкт": r["Об'єкт"]} for name, items in sources.items()
            for r in items if r["Об'єкт"] not in known and not str(r["Об'єкт"]).startswith(("Бригада", "Усі"))]
    for col, (name, items) in zip(st.columns(len(sources)), sources.items()):
        col.metric(name, len(items))
    table(rows, "Усі записи посилаються на наявні об'єкти.")


@add("users", "Генератор надійного пароля")
def password(c):
    if st.button("Згенерувати", key="x_pw"):
        st.code(secrets.token_urlsafe(12), language=None)


def render(tab_map, **ctx):
    for key, (title, fn) in H.items():
        if key in tab_map and key != "home":  # Головна викликає свій блок сама
            with tab_map[key], st.expander(f"✨ {title}", expanded=key in OPEN):
                fn(ctx)
