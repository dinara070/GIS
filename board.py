"""Оперативне табло (автооновлення, пошук, експорт) і живий лічильник сповіщень."""
import datetime as dt
import io

import pandas as pd
import streamlit as st

import shared_store

CLOSED = ("Виконано", "Відхилено")


def _table(rows):
    """Список записів -> таблиця без службових полів."""
    return pd.DataFrame([{k: v for k, v in r.items() if not k.startswith("_")} for r in rows])


def _expired(permit, now):
    try:
        end = dt.datetime.strptime(permit["Термін дії до"], "%d.%m.%Y %H:%M")
    except (KeyError, TypeError, ValueError):
        return False
    return permit["Статус"] != "Закрито" and end < now


@st.fragment(run_every="15s")
def render(sla_hours, safe):
    shared_store.sync()
    ss, now = st.session_state, dt.datetime.now()
    open_req = [r for r in ss.client_requests if r["Статус"] not in CLOSED]
    late = [r for r in open_req
            if now - r["_created_dt"] > dt.timedelta(hours=sla_hours.get(r["Пріоритет"], 72))]
    alarms = [o for o in ss.objects if o["status"] != "Нормальна"]
    low = [i for i in ss.inventory if i["Кількість"] < i["Мін. запас"]]
    expired = [p for p in ss.permits if _expired(p, now)]

    st.subheader("Що потребує уваги зараз")
    st.caption(f"Оновлено о {now:%H:%M:%S}, далі кожні 15 секунд")
    cards = [("Об'єкти з відхиленнями", alarms), ("Відкриті заявки", open_req),
             ("Прострочені за SLA", late), ("Дефіцит на складі", low),
             ("Прострочені наряди", expired)]
    for col, (label, items) in zip(st.columns(len(cards)), cards):
        col.container(border=True).metric(label, len(items))

    groups = {
        "Аварії та попередження": sorted(alarms, key=lambda o: o["status"] != "АВАРІЯ"),
        "Прострочені заявки": sorted(late, key=lambda r: r["_created_dt"]),
        "Склад": low,
        "Наряди": expired,
    }
    for tab, rows in zip(st.tabs(list(groups)), groups.values()):
        if rows:
            tab.dataframe(_table(rows), hide_index=True, use_container_width=True)
        else:
            tab.success("Тут усе гаразд.")

    everything = {"Об'єкти": ss.objects, "Заявки": ss.client_requests, "Склад": ss.inventory,
                  "Наряди": ss.permits, "Журнал": ss.log_data}
    left, right = st.columns([3, 2])
    with left:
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
    with right:
        if open_req:
            st.markdown("**Відкриті заявки за типом**")
            st.bar_chart(pd.Series([r["Тип звернення"] for r in open_req]).value_counts(),
                         horizontal=True)

    def report():
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xl:
            for name, rows in everything.items():
                safe(_table(rows)).to_excel(xl, sheet_name=name, index=False)
        return buf.getvalue()

    st.download_button("Завантажити звіт в Excel", report(),
                       file_name=f"zvit_{now:%Y-%m-%d_%H-%M}.xlsx", key="board_xlsx")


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
