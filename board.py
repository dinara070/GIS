"""Оперативне табло (автооновлення, пошук, експорт) і живий лічильник сповіщень."""
import datetime as dt
import io
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import shared_store

CLOSED = ("Виконано", "Відхилено")


NAMES = {"name": "Назва", "type": "Тип", "status": "Стан", "desc": "Опис", "latitude": "Широта",
         "longitude": "Довгота", "criticality": "Критичність", "subdivision": "СО"}


def _table(rows):
    """Список записів -> таблиця без службових полів."""
    return pd.DataFrame([{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]).rename(columns=NAMES)


def _expired(permit, now):
    try:
        end = dt.datetime.strptime(permit["Термін дії до"], "%d.%m.%Y %H:%M")
    except (KeyError, TypeError, ValueError):
        return False
    return permit["Статус"] != "Закрито" and end < now


@st.fragment(run_every="15s")
def render(sla_hours, safe, brigades, priorities, channels):
    shared_store.sync()
    ss, now = st.session_state, dt.datetime.now()
    local = dt.datetime.now(ZoneInfo("Europe/Kyiv"))
    so = st.selectbox("Структурна одиниця", ["Уся область"] + list(ss.org_structure), key="board_so")
    objects = [o for o in ss.objects if so == "Уся область" or o["subdivision"] == so]
    open_req = [r for r in ss.client_requests if r["Статус"] not in CLOSED]
    late = [r for r in open_req
            if now - r["_created_dt"] > dt.timedelta(hours=sla_hours.get(r["Пріоритет"], 72))]
    alarms = [o for o in objects if o["status"] != "Нормальна"]
    low = [i for i in ss.inventory if i["Кількість"] < i["Мін. запас"] and so in ("Уся область", i["СО"])]
    expired = [p for p in ss.permits if _expired(p, now)]

    st.subheader("Що потребує уваги зараз")
    st.caption(f"Оновлено о {local:%H:%M:%S} за Києвом, далі кожні 15 секунд. "
               "Фільтр СО діє на об'єкти та склад.")
    cards = [("Об'єкти з відхиленнями", alarms), ("Відкриті заявки", open_req),
             ("Прострочені за SLA", late), ("Дефіцит на складі", low),
             ("Прострочені наряди", expired)]
    for col, (label, items) in zip(st.columns(len(cards)), cards):
        col.container(border=True).metric(label, len(items))

    healthy = 1 - len(alarms) / len(objects) if objects else 1
    st.progress(healthy, text=f"Здоров'я мережі: {healthy:.0%} об'єктів у нормі")

    where, act = st.columns([3, 2])
    with where:
        st.markdown("**Карта стану**")
        if objects:
            color = {"АВАРІЯ": "#ef4444", "Попередження": "#f59e0b"}
            st.map(pd.DataFrame([{"lat": o["latitude"], "lon": o["longitude"],
                                  "color": color.get(o["status"], "#22c55e")} for o in objects]),
                   color="color", size=600, height=360)
            st.caption("Червоний: аварія. Жовтий: попередження. Зелений: норма.")
        else:
            st.info("У цій СО ще немає об'єктів.")
    with act:
        st.markdown("**Швидкий виклик бригади**")
        if alarms:
            by = {f"{o['name']} ({o['status']})": o for o in alarms}
            o = by[st.selectbox("Проблемний об'єкт", list(by), key="board_obj")]
            brigade = st.selectbox("Бригада", brigades, key="board_brigade")
            if st.button("Надіслати виклик", type="primary", use_container_width=True, key="board_send"):
                ss.notification_counter += 1
                ss.notifications.insert(0, {
                    "id": f"NOTICE-{ss.notification_counter}", "Час": f"{local:%d.%m.%Y %H:%M}", "_dt": now,
                    "Відправник": ss.current_user["display_name"], "Отримувач": brigade,
                    "Пріоритет": priorities[0], "Канал": channels[0], "Тема": f"Виїзд на {o['name']}",
                    "Повідомлення": f"{o['status']}: {o['desc']}", "Статус": "Доставлено",
                    "Прочитано_ким": []})
                ss.log_data.insert(0, {
                    "Час": f"{local:%d.%m %H:%M}", "Тип": "Інспекція", "Об'єкт": o["name"],
                    "Опис": f"Виклик надіслано: {brigade}", "Критичність": "Висока"})
                st.toast(f"Виклик надіслано: {brigade}")
                st.rerun()
        else:
            st.success("Аварій і попереджень немає.")

    st.markdown("**Терміни відкритих заявок**")
    queue = []
    for r in open_req:
        limit = sla_hours.get(r["Пріоритет"], 72)
        passed = (now - r["_created_dt"]).total_seconds() / 3600
        queue.append({"Заявка": r["id"], "Тип": r["Тип звернення"], "Адреса": r["Адреса"],
                      "Залишилось, год": round(limit - passed), "Використано SLA": min(passed / limit, 1.0)})
    if queue:
        st.dataframe(pd.DataFrame(sorted(queue, key=lambda q: q["Залишилось, год"])), hide_index=True,
                     use_container_width=True, column_config={"Використано SLA": st.column_config.ProgressColumn(
                         min_value=0.0, max_value=1.0, format="percent")})
        st.caption("Від'ємне число годин означає прострочення.")
    else:
        st.success("Відкритих заявок немає.")

    groups = {
        "Аварії та попередження": sorted(alarms, key=lambda o: o["status"] != "АВАРІЯ"),
        "Прострочені заявки": sorted(late, key=lambda r: r["_created_dt"]),
        "Дефіцит складу": low, "Прострочені наряди": expired,
        "Останні події": ss.log_data[:8],
    }
    for tab, rows in zip(st.tabs(list(groups)), groups.values()):
        if rows:
            tab.dataframe(_table(rows), hide_index=True, use_container_width=True)
        else:
            tab.success("Тут усе гаразд.")

    everything = {"Об'єкти": ss.objects, "Заявки": ss.client_requests, "Склад": ss.inventory,
                  "Наряди": ss.permits, "Журнал": ss.log_data}
    with st.container():
        query = st.text_input("Пошук по всіх даних", key="board_query",
                              placeholder="Наприклад: ТП-245, Шаргород, ізолятор").strip().casefold()
        if query:
            found = False
            for name, rows in everything.items():
                hits = [r for r in rows if any(
                    query in str(v).casefold() for k, v in r.items() if not k.startswith("_"))]
                if hits:
                    found = True
                    st.markdown(f"**{name}: {len(hits)}**")
                    st.dataframe(_table(hits), hide_index=True, use_container_width=True)
            if not found:
                st.info("Нічого не знайдено. Спробуйте коротший запит.")

    def report():
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xl:
            for name, rows in everything.items():
                safe(_table(rows)).to_excel(xl, sheet_name=name, index=False)
        return buf.getvalue()

    st.download_button("Завантажити звіт в Excel", report(),
                       file_name=f"zvit_{local:%Y-%m-%d_%H-%M}.xlsx", key="board_xlsx")


@st.fragment(run_every="15s")
def notification_badge(role, user):
    shared_store.sync()
    notes = st.session_state.get("notifications", [])
    if role == "brigade":
        unread = sum(n["Отримувач"] in ("Усі бригади", user["subdivision"])
                     and user["login"] not in n["Прочитано_ким"] for n in notes)
    else:
        unread = sum(n["Статус"] == "Доставлено" for n in notes)
    if unread > st.session_state.get("_unread_seen", unread):
        st.toast("Надійшло нове сповіщення", icon="🚨")
    st.session_state["_unread_seen"] = unread
    if unread:
        st.warning(f"🚨 Непрочитаних сповіщень: **{unread}**")
