"""По одній корисній функції в кожному розділі."""
import datetime as dt
import json
import math
import secrets

import pandas as pd
import streamlit as st

H = {}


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


@add("lms", "Рейтинг працівників")
def lms(c):
    a = pd.DataFrame(st.session_state.lms_test_attempts)
    if len(a):
        top = a.groupby("employee_name")["score_pct"].mean().round().sort_values(ascending=False)
        table(top.rename("Середній бал, %").reset_index().rename(columns={"employee_name": "Працівник"}))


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


@add("structure", "Навантаження на структурні одиниці")
def structure(c):
    table([{"СО": so, "Об'єктів": sum(o["subdivision"] == so for o in st.session_state.objects),
            "З відхиленнями": sum(o["subdivision"] == so and o["status"] != "Нормальна"
                                  for o in st.session_state.objects)}
           for so in st.session_state.org_structure])


@add("analytics", "Стан мережі")
def analytics(c):
    s = pd.Series([o["status"] for o in st.session_state.objects])
    st.metric("Об'єктів у нормі", f"{(s == 'Нормальна').mean():.0%}")
    st.bar_chart(s.value_counts(), horizontal=True)


@add("diagnostics", "Швидка перевірка напруги")
def diag(c):
    nom = st.radio("Номінал, В", [230, 220, 400], horizontal=True, key="x_nom")
    v = st.number_input("Виміряна напруга, В", 0.0, 500.0, float(nom), key="x_v")
    d = (v - nom) / nom * 100
    show = st.success if abs(d) <= 5 else st.warning if abs(d) <= 10 else st.error
    show(f"Відхилення {d:+.1f}% (норма ±5%, гранично ±10%)")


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


@add("log", "Події за типами")
def log(c):
    st.bar_chart(pd.Series([e["Тип"] for e in st.session_state.log_data]).value_counts())


@add("schedule", "Запланувати роботи")
def schedule(c):
    o = obj("Об'єкт", "x_to")
    day = st.date_input("Дата", min_value=dt.date.today(), key="x_day")
    work = st.text_input("Вид робіт", key="x_work")
    if st.button("Додати до графіка", key="x_add"):
        if o and work.strip():
            st.session_state.schedule_data.append(
                {"Дата": f"{day:%Y-%m-%d}", "Об'єкт": o["name"], "Вид робіт": work.strip(), "Статус": "Заплановано"})
            st.rerun()
        st.warning("Вкажіть вид робіт.")


@add("data", "Резервна копія")
def backup(c):
    keys = ("objects", "client_requests", "inventory", "permits", "log_data", "schedule_data", "notifications")
    st.download_button("Завантажити JSON", json.dumps({k: st.session_state[k] for k in keys},
                       ensure_ascii=False, default=str, indent=1), "backup.json", key="x_bak")


@add("users", "Генератор надійного пароля")
def password(c):
    if st.button("Згенерувати", key="x_pw"):
        st.code(secrets.token_urlsafe(12), language=None)


def render(tab_map, **ctx):
    for key, (title, fn) in H.items():
        if key in tab_map:
            with tab_map[key], st.expander(f"✨ {title}"):
                fn(ctx)
