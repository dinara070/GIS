import os, tempfile
import pytest
os.environ["DISPATCH_STATE_FILE"] = os.path.join(tempfile.mkdtemp(), "s.pkl")
from streamlit.testing.v1 import AppTest


def session(role):
    at = AppTest.from_file("app.py", default_timeout=90)
    at.session_state["authenticated"] = True
    at.session_state["current_user"] = {"login": role, "role": role, "display_name": role, "subdivision": "Тест"}
    return at.run()


def test_sessions_share_data():
    a, b = session("admin"), session("dispatcher")
    assert not a.exception and not b.exception
    a.session_state["log_data"].append({**a.session_state["log_data"][0]})
    n = len(a.session_state["log_data"])
    b.run()
    assert len(b.session_state["log_data"]) == n
    a.session_state["request_counter"] = 5000
    a.run(); b.run()
    assert b.session_state["request_counter"] == 5000
    assert os.path.getsize(os.environ["DISPATCH_STATE_FILE"]) > 0


def test_board_search():
    at = session("dispatcher")
    at.text_input(key="board_query").set_value("ТП-245").run()
    assert not at.exception
    assert any(m.value.startswith("**Об'єкти:") for m in at.markdown)


@pytest.mark.parametrize("role", ["admin", "dispatcher", "brigade", "crm"])
def test_every_role_renders(role):
    assert not session(role).exception


def test_new_actions():
    at = session("admin")
    log_n, late = len(at.session_state["log_data"]), at.metric
    at.text_input(key="x_lt").set_value("Перевірка").run()
    at.button(key="x_ladd").click().run()
    assert not at.exception and len(at.session_state["log_data"]) == log_n + 1
    at.button(key="x_done0").click().run()
    assert not at.exception
    assert any(j["Статус"] == "Виконано" for j in at.session_state["schedule_data"])


def test_board_dispatch():
    at = session("dispatcher")
    n = len(at.session_state["notifications"])
    at.button(key="board_send").click().run()
    assert not at.exception and len(at.session_state["notifications"]) == n + 1
