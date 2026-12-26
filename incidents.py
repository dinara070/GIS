"""Аварії: реєстрація -> виїзд -> на місці -> відновлено, з хронометражем."""
import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

STAGES = ["Зареєстровано", "Бригада виїхала", "Бригада на місці", "Живлення відновлено"]


def now():
    return dt.datetime.now(ZoneInfo("Europe/Kyiv")).replace(tzinfo=None)


def init():
    st.session_state.setdefault("incidents", [])
    st.session_state.setdefault("incident_counter", 0)


def minutes(i):
    return int((i["times"].get(STAGES[-1], now()) - i["times"][STAGES[0]]).total_seconds() // 60)


def journal(i, text):
    st.session_state.log_data.insert(0, {
        "Час": f"{now():%d.%m %H:%M}", "Тип": "Аварія", "Об'єкт": i["object"],
        "Опис": f"{i['id']}: {text}", "Критичність": "Критична"})


def register(o, brigade, consumers, cause, priority, channel, author):
    s = st.session_state
    s.incident_counter += 1
    before = next((i["before"] for i in s.incidents
                   if i["object"] == o["name"] and i["stage"] < 3), o["status"])
    i = {"id": f"AV-{s.incident_counter:04d}", "object": o["name"], "brigade": brigade,
         "consumers": consumers, "cause": cause, "before": before, "stage": 0, "times": {STAGES[0]: now()}}
    s.incidents.insert(0, i)
    o["status"] = "АВАРІЯ"
    s.notification_counter += 1
    s.notifications.insert(0, {
        "id": f"NOTICE-{s.notification_counter}", "Час": f"{now():%d.%m.%Y %H:%M}", "_dt": dt.datetime.now(),
        "Відправник": author, "Отримувач": brigade, "Пріоритет": priority, "Канал": channel,
        "Тема": f"{i['id']}: аварія на {o['name']}", "Повідомлення": cause, "Статус": "Доставлено",
        "Прочитано_ким": []})
    journal(i, f"зареєстровано, {brigade}")


def advance(i):
    s = st.session_state
    i["stage"] += 1
    i["times"][STAGES[i["stage"]]] = now()
    journal(i, STAGES[i["stage"]].lower())
    busy = any(x["object"] == i["object"] and x["stage"] < 3 for x in s.incidents)
    if not busy:  # остання аварія на об'єкті закрита
        for o in s.objects:
            if o["name"] == i["object"]:
                # якщо до реєстрації вже була АВАРІЯ, після відновлення це норма
                o["status"] = "Нормальна" if i["before"] == "АВАРІЯ" else i["before"]


def act_text(i):
    steps = "\n".join(f"  {k}: {v:%d.%m.%Y %H:%M}" for k, v in i["times"].items())
    return (f"АКТ про аварійне відключення {i['id']}\n\nОб'єкт: {i['object']}\nБригада: {i['brigade']}\n"
            f"Знеструмлено споживачів: {i['consumers']}\nОпис: {i['cause']}\n\nХронологія:\n{steps}\n\n"
            f"Тривалість: {minutes(i)} хв\n\nДиспетчер: ____________\nБригадир: ____________\n")


def render(user, role, brigades, priority, channel):
    s = st.session_state
    staff = role in ("admin", "dispatcher")
    mine = [i for i in s.incidents if staff or i["brigade"] == user["subdivision"]]
    active = [i for i in mine if i["stage"] < 3]
    done = [i for i in mine if i["stage"] == 3]

    st.header("Аварії та відновлення живлення")
    a, b, c = st.columns(3)
    a.metric("Активні аварії", len(active))
    b.metric("Без живлення, споживачів", sum(i["consumers"] for i in active))
    c.metric("Середній час відновлення", f"{sum(map(minutes, done)) / len(done):.0f} хв" if done else "—")

    if staff:
        with st.expander("Зареєструвати аварію", expanded=not active):
            by = {o["name"]: o for o in s.objects}
            name = st.selectbox("Об'єкт", list(by), key="inc_obj")
            brigade = st.selectbox("Бригада", brigades, key="inc_brigade")
            consumers = st.number_input("Знеструмлено споживачів", 0, 100000, 0, key="inc_n")
            cause = st.text_input("Що сталося", key="inc_cause")
            if st.button("Зареєструвати та викликати бригаду", type="primary", key="inc_add"):
                if name and cause.strip():
                    register(by[name], brigade, consumers, cause.strip(), priority, channel,
                             user["display_name"])
                    st.rerun()
                st.warning("Опишіть, що сталося.")

    if not active:
        st.success("Активних аварій немає.")
    for i in active:
        with st.container(border=True):
            st.text(f"{i['id']}   {i['object']}   {i['brigade']}")
            st.text(i["cause"])
            st.progress((i["stage"] + 1) / len(STAGES),
                        text=f"{STAGES[i['stage']]} · триває {minutes(i)} хв · споживачів: {i['consumers']}")
            if st.button(f"Далі: {STAGES[i['stage'] + 1].lower()}", key=f"inc_next_{i['id']}"):
                advance(i)
                st.rerun()

    if done:
        st.subheader("Закриті аварії")
        st.dataframe(pd.DataFrame([{"№": i["id"], "Об'єкт": i["object"], "Бригада": i["brigade"],
                                    "Споживачів": i["consumers"], "Тривалість, хв": minutes(i)} for i in done]),
                     hide_index=True, use_container_width=True)
        by_id = {i["id"]: i for i in done}
        pick = st.selectbox("Акт по аварії", list(by_id), key="inc_act")
        st.download_button("Завантажити акт", act_text(by_id[pick]), f"akt_{pick}.txt", key="inc_dl")
