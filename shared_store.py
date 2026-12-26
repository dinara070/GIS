"""Спільні дані для всіх користувачів + збереження на диск між перезапусками."""
import os
import pickle
import threading

import streamlit as st

PATH = os.environ.get("DISPATCH_STATE_FILE", "dispatch_state.pkl")
KEYS = (
    "incidents", "incident_counter",
    "notifications", "notification_counter", "client_requests", "request_counter",
    "objects", "log_data", "schedule_data", "inventory", "inventory_counter",
    "permits", "permit_counter", "safety_briefings", "safety_briefing_counter",
    "ppe_inventory", "ppe_counter", "danger_zones", "danger_zone_counter",
    "protected_facilities", "protected_facility_counter", "lms_test_attempts",
    "lms_test_counter", "gis_object_counter", "gis_edit_log", "crm_debtors",
    "gpv_current_level", "gpv_schedule", "gpv_last_update", "gpv_update_log",
)


@st.cache_resource
def _store():
    data = {}
    if os.path.exists(PATH):
        try:
            with open(PATH, "rb") as f:  # лише власний файл застосунку
                data = pickle.load(f)
        except Exception as e:
            os.replace(PATH, PATH + ".broken")
            print(f"Стан пошкоджено, збережено копію: {e}")
    return data, threading.Lock()


def sync():
    """Викликати на початку (після ініціалізації даних) і в кінці скрипта."""
    data, lock = _store()
    ss = st.session_state
    seen = ss.setdefault("_shared_seen", {})
    with lock:
        for k in KEYS:
            if k not in ss:
                continue
            cur = ss[k]
            old = seen.get(k)
            # ця сесія замінила значення -> публікуємо, інакше беремо спільне
            changed = k in seen and (cur != old if isinstance(cur, (int, str)) else cur is not old)
            if changed or k not in data:
                data[k] = cur
            else:
                ss[k] = data[k]
            seen[k] = ss[k]
        try:
            with open(PATH + ".tmp", "wb") as f:
                pickle.dump(data, f)
            os.replace(PATH + ".tmp", PATH)
        except Exception as e:
            print(f"Не вдалося зберегти стан: {e}")
