"""Головна: ситуація зараз, погода, карти, швидкі дії."""
import datetime as dt
import json
import urllib.request
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

try:
    import folium
    from streamlit_folium import st_folium
except ImportError:
    folium = None

BASES = {  # приблизні координати міст, де розташовані бази СО
    "Вінниця": (49.233, 28.468), "Іллінці": (49.102, 29.207), "Гайсин": (48.811, 29.390),
    "Жмеринка": (49.037, 28.112), "Хмільник": (49.558, 27.957),
    "Могилів-Подільський": (48.446, 27.798), "Тульчин": (48.674, 28.846)}
COLORS = {"АВАРІЯ": "red", "Попередження": "orange"}


@st.cache_data
def geo():
    return json.loads(Path(__file__).with_name("geo.json").read_text(encoding="utf-8"))


@st.cache_data(ttl=900, show_spinner=False)
def weather(lat, lon):
    url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
           "&daily=temperature_2m_max,temperature_2m_min,wind_gusts_10m_max,precipitation_sum"
           "&wind_speed_unit=ms&timezone=Europe%2FKyiv&forecast_days=3")
    with urllib.request.urlopen(url, timeout=4) as r:
        return json.load(r)["daily"]


def cards(items):
    for col, (icon, value, label) in zip(st.columns(len(items)), items):
        col.markdown(
            '<div style="background:#1e293b;border:1px solid #334155;border-radius:10px;padding:.8rem;'
            f'text-align:center;margin-bottom:.6rem"><div style="font-size:1.3rem">{icon}</div>'
            f'<div style="color:#38bdf8;font-size:1.5rem;font-weight:700">{value}</div>'
            f'<div style="color:#94a3b8;font-size:.8rem">{label}</div></div>', unsafe_allow_html=True)


def draw(view, objects, incidents):
    ukraine = view == "Україна"
    m = folium.Map(location=(48.6, 31.2) if ukraine else (49.0, 28.6), zoom_start=6 if ukraine else 8)
    folium.GeoJson(
        geo()["ukraine" if ukraine else "oblast"],
        style_function=lambda f: {
            "color": "#1d4ed8", "weight": 1.5,
            "fillOpacity": 0.35 if ukraine and f["properties"]["name"] == "Вінницька область" else 0.05},
        tooltip=folium.GeoJsonTooltip(fields=["name"], labels=False)).add_to(m)
    if ukraine:
        return m
    m.fit_bounds([[48.0, 27.35], [49.9, 30.1]])  # уся область у кадрі
    for town, point in BASES.items():
        folium.CircleMarker(point, radius=6, color="#1d4ed8", fill=True,
                            tooltip=f"База СО: {town}").add_to(m)
    active = {i["object"] for i in incidents if i["stage"] < 3}
    for o in objects:
        folium.Marker(
            (o["latitude"], o["longitude"]), tooltip=escape(f"{o['name']}: {o['status']}"),
            icon=folium.Icon(color=COLORS.get(o["status"], "green"),
                             icon="warning-sign" if o["name"] in active else "flash")).add_to(m)
    return m


def render(user, role, priority, channel, passport):
    s = st.session_state
    now = dt.datetime.now(ZoneInfo("Europe/Kyiv"))
    hello = "Доброго ранку" if 5 <= now.hour < 12 else "Добрий день" if 12 <= now.hour < 18 else "Добрий вечір"
    st.markdown(f"#### {hello}, {escape(user['display_name'])}")
    st.caption(f"{now:%d.%m.%Y, %H:%M} за Києвом")

    incidents = s.get("incidents", [])
    bad = [o for o in s.objects if o["status"] != "Нормальна"]
    values = [("Об'єктів мережі", len(s.objects)), ("З відхиленнями", len(bad)),
              ("Активні аварії", sum(i["stage"] < 3 for i in incidents)),
              ("Відкриті заявки", sum(r["Статус"] not in ("Виконано", "Відхилено") for r in s.client_requests))]
    live = [(icon, value, label) for icon, (label, value) in zip(("📍", "⚠️", "🚨", "📨"), values)]
    cards(passport)
    cards(live)

    map_col, weather_col = st.columns([2.3, 1])
    with weather_col:
        st.markdown("#### Погода для виїзних бригад")
        town = st.selectbox("Місто", list(BASES), key="home_town")
        try:
            w = weather(*BASES[town])
            for n, col in enumerate([st, st, st]):
                with col.container(border=True):
                    st.metric(["Сьогодні", "Завтра", "Післязавтра"][n],
                              f"{round(w['temperature_2m_min'][n])}…{round(w['temperature_2m_max'][n])} °C")
                    gust, rain = w["wind_gusts_10m_max"][n], w["precipitation_sum"][n]
                    st.write(f"Пориви до {gust:.0f} м/с, опади {rain:.1f} мм")
                    if gust >= 15:
                        st.warning("Сильний вітер: можливі обриви")
                    if rain > 0 and w["temperature_2m_min"][n] <= 1 and w["temperature_2m_max"][n] >= -3:
                        st.warning("Ризик ожеледі на проводах")
            st.caption("Прогноз: Open-Meteo. Пороги попереджень орієнтовні.")
        except Exception:
            st.info("Прогноз погоди зараз недоступний. Інші дані на сторінці працюють.")

    with map_col:
        st.markdown("#### Карта")
        view = st.radio("Масштаб", ["Вінницька область", "Україна"], horizontal=True, key="home_view")
        if folium:
            st_folium(draw(view, s.objects, incidents), height=640, use_container_width=True,
                      returned_objects=[], key=f"home_map_{view}")
            st.caption("Зелений: норма. Жовтий: попередження. Червоний: аварія. Синє коло: база СО. "
                       "Межі: OpenStreetMap.")
        else:
            st.info("Щоб побачити карту, встановіть folium і streamlit-folium.")

    st.markdown("#### Швидкі дії")
    a, b, c = st.columns(3)
    a.link_button("Карта повітряних тривог", "https://alerts.in.ua", use_container_width=True)
    b.link_button("Укренерго", "https://ua.energy", use_container_width=True)
    report = f"Ситуація на {now:%d.%m.%Y %H:%M}\n" + "\n".join(f"{k}: {v}" for k, v in values)
    c.download_button("Завантажити зведення", report, "zvedennia.txt", key="home_report",
                      use_container_width=True)
    if role in ("admin", "dispatcher"):
        with st.expander("Оповістити всі бригади"):
            text = st.selectbox("Повідомлення", [
                "Повітряна тривога: припиніть роботи за умови безпечного стану та прямуйте в укриття.",
                "Штормове попередження: дотримуйтесь техніки безпеки.",
                "Ожеледь: будьте обережні на дорогах і під час робіт на висоті."], key="home_msg")
            if st.button("Надіслати всім", type="primary", key="home_send"):
                s.notification_counter += 1
                s.notifications.insert(0, {
                    "id": f"NOTICE-{s.notification_counter}", "Час": f"{now:%d.%m.%Y %H:%M}",
                    "_dt": dt.datetime.now(), "Відправник": user["display_name"], "Отримувач": "Усі бригади",
                    "Пріоритет": priority, "Канал": channel, "Тема": "Оповіщення", "Повідомлення": text,
                    "Статус": "Доставлено", "Прочитано_ким": []})
                st.success("Сповіщення створено в системі.")
    st.caption("Екстрені служби: 101 пожежна, 102 поліція, 103 швидка, 112 єдиний номер.")
