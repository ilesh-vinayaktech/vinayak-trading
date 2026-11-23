from algo.portal import telegram


def test_every_message_carries_the_button_keyboard_and_the_menu_matches_the_help(monkeypatch):
    sent = []

    def fake_api(method, payload, timeout=20):
        sent.append((method, payload))
        return {"ok": True}

    monkeypatch.setattr(telegram, "make_api", lambda token: fake_api)
    assert telegram.sender("t")(42, "hi") is True
    method, payload = sent[0]
    assert method == "sendMessage" and payload["chat_id"] == 42 and payload["text"] == "hi"
    buttons = [b["text"] for row in payload["reply_markup"]["keyboard"] for b in row]
    assert buttons == ["/orders", "/status", "/pnl", "/positions", "/signals", "/watch", "/help"]
    assert payload["reply_markup"]["resize_keyboard"] is True
    assert {"/" + c["command"] for c in telegram.COMMANDS_MENU} >= set(buttons) | {"/stop"}
