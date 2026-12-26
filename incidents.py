"""Аварії: реєстрація -> виїзд -> на місці -> відновлено, з хронометражем."""
import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import shared_store

TARGET_HOURS = {"Критична": 2, "Висока": 4, "Середня": 8, "Низька": 24}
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


def register(o, brigade, consumers, cause, hours, priority, channel, author):
    s = st.session_state
    s.incident_counter += 1
    before = next((i["before"] for i in s.incidents
                   if i["object"] == o["name"] and i["stage"] < 3), o["status"])
    i = {"id": f"AV-{s.incident_counter:04d}", "object": o["name"], "brigade": brigade,
         "consumers": consumers, "cause": cause, "before": before, "stage": 0, "times": {STAGES[0]: now()},
         "due": now() + dt.timedelta(hours=hours), "notes": []}
    s.incidents.insert(0, i)
    o["status"] = "АВАРІЯ"
    s.notification_counter += 1
    s.notifications.insert(0, {
        "id": f"NOTICE-{s.notification_counter}", "Час": f"{now():%d.%m.%Y %H:%M}", "_dt": dt.datetime.now(),
        "Відправник": author, "Отримувач": brigade, "Пріоритет": priority, "Канал": channel,
        "Тема": f"{i['id']}: аварія на {o['name']}", "Повідомлення": cause, "Статус": "Доставлено",
        "Прочитано_ким": []})
    journal(i, f"зареєстровано, {brigade}")


def restore_status(i):
    s = st.session_state
    if any(x["object"] == i["object"] and x["stage"] < 3 for x in s.incidents):
        return  # на об'єкті ще є відкрита аварія
    for o in s.objects:
        if o["name"] == i["object"]:
            o["status"] = "Нормальна" if i["before"] == "АВАРІЯ" else i["before"]


def cancel(i):
    i["stage"], i["cancelled"] = 3, True
    journal(i, "скасовано як помилкову")
    restore_status(i)


def advance(i):
    s = st.session_state
    i["stage"] += 1
    i["times"][STAGES[i["stage"]]] = now()
    journal(i, STAGES[i["stage"]].lower())
    restore_status(i)


def act_text(i):
    steps = "\n".join(f"  {k}: {v:%d.%m.%Y %H:%M}" for k, v in i["times"].items())
    return (f"АКТ про аварійне відключення {i['id']}\n\nОб'єкт: {i['object']}\nБригада: {i['brigade']}\n"
            f"Знеструмлено споживачів: {i['consumers']}\nОпис: {i['cause']}\n\nХронологія:\n{steps}\n\n"
            f"Тривалість: {minutes(i)} хв\n"
            + "".join(f"Нотатка: {n}\n" for n in i.get("notes", [])) + "\nДиспетчер: ____________\nБригадир: ____________\n")


@st.fragment(run_every="30s")
def render(user, role, brigades, priority, channel, stock_check, stock_show):
    shared_store.sync()
    s = st.session_state
    staff = role in ("admin", "dispatcher")
    mine = [i for i in s.incidents if staff or i["brigade"] == user["subdivision"]]
    active = [i for i in mine if i["stage"] < 3]
    done = [i for i in mine if i["stage"] == 3 and not i.get("cancelled")]
    by = {o["name"]: o for o in s.objects}
    late = [i for i in active if i.get("due") and now() > i["due"]]

    st.header("Аварії та відновлення живлення")
    cols = st.columns(4)
    cols[0].metric("Активні аварії", len(active))
    cols[1].metric("Без живлення, споживачів", sum(i["consumers"] for i in active))
    cols[2].metric("Прострочені", len(late))
    cols[3].metric("Середній час відновлення",
                   f"{sum(map(minutes, done)) / len(done):.0f} хв" if done else "—")
    work, stats = st.tabs(["Оперативна робота", "Статистика та акти"])

    with work:
        if staff:
            with st.expander("Зареєструвати аварію", expanded=not active):
                left, right = st.columns(2)
                name = left.selectbox("Об'єкт", list(by), key="inc_obj")
                load = {b: sum(x["brigade"] == b and x["stage"] < 3 for x in s.incidents) for b in brigades}
                brigade = right.selectbox("Бригада", brigades, key="inc_brigade",
                                          format_func=lambda b: f"{b} · викликів: {load[b]}")
                consumers = left.number_input("Знеструмлено споживачів", 0, 100000, 0, key="inc_n")
                level = by[name].get("criticality", "Середня") if name else "Середня"
                hours = right.number_input("Відновити за, год", 1, 72, TARGET_HOURS.get(level, 8),
                                           key=f"inc_h_{level}")
                cause = st.text_input("Що сталося", key="inc_cause",
                                      placeholder="Наприклад: обрив проводу після вітру")
                if name:
                    stock_show(stock_check(by[name]), "перед виїздом")
                if st.button("Зареєструвати та викликати бригаду", type="primary", key="inc_add"):
                    if not (name and cause.strip()):
                        st.warning("Опишіть, що сталося.")
                    elif any(x["object"] == name and x["cause"] == cause.strip() for x in active):
                        st.warning("Така аварія на цьому об'єкті вже відкрита.")
                    else:
                        register(by[name], brigade, consumers, cause.strip(), hours, priority,
                                 channel, user["display_name"])
                        st.rerun()

        if not active:
            st.success("Активних аварій немає.")
        points = [{"lat": by[i["object"]]["latitude"], "lon": by[i["object"]]["longitude"]}
                  for i in active if i["object"] in by]
        if points:
            st.map(pd.DataFrame(points), color="#ef4444", size=700, height=300)

        for i in sorted(active, key=lambda x: (x not in late, -x["consumers"])):
            key = i["id"]
            with st.container(border=True):
                st.text(f"{key}   {i['object']}   {i['brigade']}")
                st.text(i["cause"])
                st.progress((i["stage"] + 1) / len(STAGES),
                            text=f"{STAGES[i['stage']]} · триває {minutes(i)} хв · споживачів: {i['consumers']}")
                due = i.get("due")
                if due:
                    left_min = int((due - now()).total_seconds() // 60)
                    if left_min < 0:
                        st.error(f"Плановий строк перевищено на {-left_min} хв")
                    else:
                        st.info(f"Планове відновлення до {due:%d.%m %H:%M}, залишилося {left_min} хв")
                for line in i.get("notes", []):
                    st.text(line)
                a, b = st.columns([4, 1])
                note = a.text_input("Нотатка з місця", key=f"inc_note_{key}")
                if b.button("Додати", key=f"inc_addnote_{key}") and note.strip():
                    i.setdefault("notes", []).append(f"{now():%H:%M} {user['display_name']}: {note.strip()}")
                    st.rerun()
                a, b = st.columns([4, 1])
                if a.button(f"Далі: {STAGES[i['stage'] + 1].lower()}", key=f"inc_next_{key}", type="primary"):
                    advance(i)
                    st.rerun()
                if staff:
                    with b.popover("Скасувати"):
                        st.write("Лише для помилково зареєстрованих.")
                        if st.button("Так, скасувати аварію", key=f"inc_cancel_{key}"):
                            cancel(i)
                            st.rerun()
                    with st.expander("Повідомлення для споживачів"):
                        until = f" Орієнтовно відновимо до {due:%H:%M %d.%m}." if due and now() < due else ""
                        st.code(f"Шановні споживачі! В районі об'єкта {i['object']} триває аварійне "
                                f"відключення. Бригада працює над відновленням.{until}",
                                language=None, wrap_lines=True)

    with stats:
        if not done:
            st.info("Статистика з'явиться після першої закритої аварії.")
            return
        rows = pd.DataFrame([{"№": i["id"], "Об'єкт": i["object"], "Бригада": i["brigade"],
                              "Споживачів": i["consumers"], "Тривалість, хв": minutes(i),
                              "Вчасно": "—" if not i.get("due") else
                              "так" if i["times"][STAGES[-1]] <= i["due"] else "ні"} for i in done])
        st.dataframe(rows, hide_index=True, use_container_width=True)
        st.markdown("**Середня тривалість за бригадами, хв**")
        st.bar_chart(rows.groupby("Бригада")["Тривалість, хв"].mean())
        total = st.number_input("Усього споживачів у мережі (для SAIDI / SAIFI)", 0, 2000000, 0, key="inc_total")
        if total:
            a, b = st.columns(2)
            a.metric("SAIDI за ці аварії, хв", f"{(rows['Споживачів'] * rows['Тривалість, хв']).sum() / total:.2f}")
            b.metric("SAIFI за ці аварії", f"{rows['Споживачів'].sum() / total:.4f}")
        by_id = {i["id"]: i for i in done}
        pick = st.selectbox("Акт по аварії", list(by_id), key="inc_act")
        st.download_button("Завантажити акт", act_text(by_id[pick]), f"akt_{pick}.txt", key="inc_dl")
