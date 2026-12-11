from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from telebot.types import ReplyKeyboardRemove

from bot import configure_bot_commands, create_bot
from config import load_settings
from services.access_control import (
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_REVOKED,
    approve_user,
    create_invite,
    extract_invite_code,
    is_owner,
    is_user_allowed,
    list_invites,
    list_users,
    redeem_invite,
    revoke_invite,
    set_user_status,
)


def _fake_user(user_id: int, first_name: str = "Ali", username: str | None = "ali_user"):
    return SimpleNamespace(
        id=user_id,
        first_name=first_name,
        last_name=None,
        username=username,
        is_bot=False,
    )


def _fake_message(
    user_id: int,
    text: str | None = None,
    *,
    chat_id: int | None = None,
    content_type: str = "text",
    message_id: int = 10,
    first_name: str = "Ali",
    username: str | None = "ali_user",
):
    resolved_chat_id = user_id if chat_id is None else chat_id
    return SimpleNamespace(
        message_id=message_id,
        chat=SimpleNamespace(id=resolved_chat_id, type="private"),
        from_user=_fake_user(user_id, first_name=first_name, username=username),
        text=text,
        content_type=content_type,
        photo=None,
        document=None,
        video=None,
        json={},
    )


def _fake_callback(
    user_id: int,
    data: str,
    *,
    chat_id: int | None = None,
    message_id: int = 50,
    call_id: str = "cb-1",
):
    resolved_chat_id = user_id if chat_id is None else chat_id
    return SimpleNamespace(
        id=call_id,
        from_user=_fake_user(user_id, first_name="Owner", username="owner_user"),
        data=data,
        message=SimpleNamespace(
            message_id=message_id,
            chat=SimpleNamespace(id=resolved_chat_id, type="private"),
        ),
    )


def test_load_settings_parses_owner_and_approved_ids(monkeypatch, tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("OWNER_IDS", "111, 222, 111")
    monkeypatch.setenv("APPROVED_USER_IDS", "333,444")
    monkeypatch.setenv("ACCESS_STORE_PATH", "  data/custom_access.json  ")

    settings = load_settings(env_path=str(empty_env))
    assert settings.owner_ids == (111, 222)
    assert settings.approved_user_ids == (333, 444)
    assert settings.access_store_path == "data/custom_access.json"


def test_load_settings_owner_id_fallback_and_validation(monkeypatch, tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.delenv("OWNER_IDS", raising=False)
    monkeypatch.setenv("OWNER_ID", "999")
    assert load_settings(env_path=str(empty_env)).owner_ids == (999,)

    monkeypatch.setenv("OWNER_IDS", "not_a_number")
    with pytest.raises(ValueError, match="OWNER_IDS"):
        load_settings(env_path=str(empty_env))

    monkeypatch.setenv("OWNER_IDS", "-10")
    with pytest.raises(ValueError, match="OWNER_IDS"):
        load_settings(env_path=str(empty_env))


def test_extract_invite_code_handles_start_redeem_and_ignores_ertak(tmp_path):
    store = tmp_path / "access.json"
    inv = create_invite(created_by=1, store_path=store)
    code = inv["code"]

    assert extract_invite_code(f"/start invite_{code}", store_path=store) == code
    assert extract_invite_code(f"/start {code.lower()}", store_path=store) == code
    assert extract_invite_code(f"/redeem {code}", store_path=store) == code
    assert extract_invite_code(code, store_path=store) == code
    assert extract_invite_code("AQL999999", store_path=store) == "AQL999999"

    assert extract_invite_code("/start ertak_46797a76e2", store_path=store) is None
    assert extract_invite_code("/start", store_path=store) is None
    assert extract_invite_code("Salom", store_path=store) is None


def test_access_store_strict_and_instant_flows(tmp_path):
    store = tmp_path / "access.json"
    owner_id = 1001

    assert is_owner(owner_id, (owner_id,)) is True
    assert is_owner(2002, (owner_id,)) is False
    assert is_owner(owner_id, ()) is False
    assert is_user_allowed(2002, owner_ids=(owner_id,), store_path=store) is False

    strict_inv = create_invite(created_by=owner_id, max_uses=1, requires_approval=True, store_path=store)
    res_pending = redeem_invite(
        strict_inv["code"],
        2002,
        username="user2",
        full_name="User Two",
        store_path=store,
    )
    assert res_pending.outcome == STATUS_PENDING
    assert is_user_allowed(2002, owner_ids=(owner_id,), store_path=store) is False

    # Re-sending while pending must not exhaust another invite or fail
    res_again = redeem_invite(strict_inv["code"], 2002, store_path=store)
    assert res_again.outcome == "already_pending"

    # A second user cannot use an exhausted 1-use invite
    res_exhausted = redeem_invite(strict_inv["code"], 2003, store_path=store)
    assert res_exhausted.outcome == "exhausted"

    # Owner approves user 2002
    approve_user(2002, approved_by=owner_id, store_path=store)
    assert is_user_allowed(2002, owner_ids=(owner_id,), store_path=store) is True
    assert len(list_users(status=STATUS_APPROVED, store_path=store)) == 1

    # Owner revokes user 2002
    set_user_status(2002, STATUS_REVOKED, actor_id=owner_id, store_path=store)
    assert is_user_allowed(2002, owner_ids=(owner_id,), store_path=store) is False

    # Instant invite grants immediate approval
    instant_inv = create_invite(created_by=owner_id, max_uses=2, requires_approval=False, store_path=store)
    res_instant = redeem_invite(instant_inv["code"], 2004, full_name="Instant User", store_path=store)
    assert res_instant.outcome == STATUS_APPROVED
    assert is_user_allowed(2004, owner_ids=(owner_id,), store_path=store) is True

    # Revoking invite blocks further use
    revoke_invite(instant_inv["code"], store_path=store)
    assert list_invites(include_inactive=False, store_path=store) == []
    assert redeem_invite(instant_inv["code"], 2005, store_path=store).outcome == "revoked"


def test_middleware_blocks_unapproved_and_preserves_approved_features(tmp_path):
    store = tmp_path / "access.json"
    owner_id = 100
    guest_id = 200
    approved_id = 300
    approve_user(approved_id, approved_by=owner_id, full_name="Approved User", store_path=store)

    bot = create_bot(
        "123456:TEST_TOKEN",
        owner_ids=(owner_id,),
        access_store_path=store,
    )
    bot.threaded = False
    bot.send_message = MagicMock()
    bot.reply_to = MagicMock()
    bot.answer_callback_query = MagicMock()

    # Unapproved user blocked on /start, /start ertak_..., /ai, and callbacks
    for text in ("/start", "/start ertak_12345", "/ai", "Salom Aqlvoy"):
        bot.send_message.reset_mock()
        bot.reply_to.reset_mock()
        bot.process_new_messages([_fake_message(guest_id, text)])
        bot.reply_to.assert_not_called()
        bot.send_message.assert_called_once()
        sent_text = bot.send_message.call_args.args[1]
        assert "taklifnoma" in sent_text
        assert isinstance(bot.send_message.call_args.kwargs["reply_markup"], ReplyKeyboardRemove)

    bot.process_new_callback_query([_fake_callback(guest_id, "help:image")])
    bot.answer_callback_query.assert_called_once()
    assert bot.answer_callback_query.call_args.kwargs["show_alert"] is True

    # Approved user retains full existing /start functionality
    bot.reply_to.reset_mock()
    bot.process_new_messages([_fake_message(approved_id, "/start")])
    bot.reply_to.assert_called_once()
    assert "Assalomu alaykum" in bot.reply_to.call_args.args[1]


def test_two_step_invite_and_owner_approval_flow(tmp_path):
    store = tmp_path / "access.json"
    owner_id = 100
    guest_id = 555

    bot = create_bot(
        "123456:TEST_TOKEN",
        owner_ids=(owner_id,),
        access_store_path=store,
    )
    bot.threaded = False
    bot.get_me = MagicMock(return_value=SimpleNamespace(username="AqlvoyTestBot"))
    bot.send_message = MagicMock()
    bot.reply_to = MagicMock()
    bot.edit_message_text = MagicMock()
    bot.answer_callback_query = MagicMock()

    # Owner generates strict invite via /invite
    bot.process_new_messages([_fake_message(owner_id, "/invite")])
    invite_msg = bot.send_message.call_args.args[1]
    assert "https://t.me/AqlvoyTestBot?start=invite_" in invite_msg
    invites = list_invites(store_path=store)
    assert len(invites) == 1
    code = invites[0]["code"]

    # Guest opens invite deep-link -> enters pending & owner receives Tasdiqlash/Rad etish buttons
    bot.send_message.reset_mock()
    bot.process_new_messages(
        [_fake_message(guest_id, f"/start invite_{code}", first_name="Madina", username="madina")]
    )
    assert any(
        call.args[0] == guest_id and "tasdiqlanganingizdan" in call.args[1].lower()
        for call in bot.send_message.call_args_list
    )
    owner_notifications = [
        call for call in bot.send_message.call_args_list if call.args[0] == owner_id
    ]
    assert len(owner_notifications) == 1
    markup = owner_notifications[0].kwargs["reply_markup"]
    callbacks = [btn.callback_data for row in markup.keyboard for btn in row]
    assert f"access:approve:{guest_id}" in callbacks
    assert f"access:reject:{guest_id}" in callbacks
    assert is_user_allowed(guest_id, owner_ids=(owner_id,), store_path=store) is False

    # Guest still cannot use /help while pending
    bot.reply_to.reset_mock()
    bot.send_message.reset_mock()
    bot.process_new_messages([_fake_message(guest_id, "/help")])
    bot.reply_to.assert_not_called()
    assert "ko'rib chiqilmoqda" in bot.send_message.call_args.args[1]

    # Non-owner approved user cannot trigger access:approve callback or /admin
    other_approved = 777
    approve_user(other_approved, approved_by=owner_id, store_path=store)
    bot.answer_callback_query.reset_mock()
    bot.process_new_callback_query([_fake_callback(other_approved, f"access:approve:{guest_id}")])
    assert bot.answer_callback_query.call_args.kwargs["show_alert"] is True
    assert is_user_allowed(guest_id, owner_ids=(owner_id,), store_path=store) is False

    bot.reply_to.reset_mock()
    bot.process_new_messages([_fake_message(other_approved, "/admin")])
    assert "faqat bot egasi" in bot.reply_to.call_args.args[1]

    # Owner approves guest via callback -> guest notified and unlocked
    bot.send_message.reset_mock()
    bot.process_new_callback_query([_fake_callback(owner_id, f"access:approve:{guest_id}", chat_id=owner_id)])
    assert is_user_allowed(guest_id, owner_ids=(owner_id,), store_path=store) is True
    assert any(
        call.args[0] == guest_id and "tasdiqladi" in call.args[1]
        for call in bot.send_message.call_args_list
    )

    # Now guest can use /help
    bot.reply_to.reset_mock()
    bot.process_new_messages([_fake_message(guest_id, "/help")])
    bot.reply_to.assert_called_once()
    assert "Yordam va buyruqlar" in bot.reply_to.call_args.args[1]


def test_owner_instant_invite_and_rejection_flow(tmp_path):
    store = tmp_path / "access.json"
    owner_id = 100
    instant_guest = 601
    rejected_guest = 602

    bot = create_bot(
        "123456:TEST_TOKEN",
        owner_ids=(owner_id,),
        access_store_path=store,
    )
    bot.threaded = False
    bot.get_me = MagicMock(return_value=SimpleNamespace(username="AqlvoyTestBot"))
    bot.send_message = MagicMock()
    bot.reply_to = MagicMock()
    bot.edit_message_text = MagicMock()
    bot.answer_callback_query = MagicMock()

    # Owner creates instant invite via /invite_instant
    bot.process_new_messages([_fake_message(owner_id, "/invite_instant")])
    instant_code = list_invites(store_path=store)[0]["code"]

    bot.send_message.reset_mock()
    bot.process_new_messages([_fake_message(instant_guest, instant_code)])
    assert is_user_allowed(instant_guest, owner_ids=(owner_id,), store_path=store) is True

    # Strict invite -> reject flow
    bot.process_new_messages([_fake_message(owner_id, "/invite")])
    strict_code = list_invites(store_path=store)[0]["code"]
    bot.process_new_messages([_fake_message(rejected_guest, f"/start {strict_code}")])
    bot.process_new_callback_query([_fake_callback(owner_id, f"access:reject:{rejected_guest}", chat_id=owner_id)])

    assert list_users(status=STATUS_REJECTED, store_path=store)[0]["user_id"] == rejected_guest
    assert is_user_allowed(rejected_guest, owner_ids=(owner_id,), store_path=store) is False


def test_owner_id_exclusively_grants_admin_panel(tmp_path):
    store = tmp_path / "access.json"
    owner_id = 111222333
    approved_non_owner = 777001
    unapproved_user = 888002
    approve_user(approved_non_owner, approved_by=owner_id, full_name="Member", store_path=store)

    bot = create_bot(
        "123456:TEST_TOKEN",
        owner_ids=(owner_id,),
        access_store_path=store,
    )
    bot.threaded = False
    bot.send_message = MagicMock()
    bot.reply_to = MagicMock()

    # Owner gets /admin panel
    bot.process_new_messages([_fake_message(owner_id, "/admin", first_name="Owner")])
    bot.reply_to.assert_called_once()
    assert "Aqlvoy ruxsat boshqaruv paneli" in bot.reply_to.call_args.args[1]
    assert bot.reply_to.call_args.kwargs.get("reply_markup") is not None

    # Approved non-owner is denied /admin
    bot.reply_to.reset_mock()
    bot.process_new_messages([_fake_message(approved_non_owner, "/admin")])
    bot.reply_to.assert_called_once()
    assert "faqat bot egasi" in bot.reply_to.call_args.args[1]

    # Unapproved user is blocked at middleware level
    bot.reply_to.reset_mock()
    bot.send_message.reset_mock()
    bot.process_new_messages([_fake_message(unapproved_user, "/admin")])
    bot.reply_to.assert_not_called()
    assert "taklifnoma" in bot.send_message.call_args.args[1]


def test_empty_owner_ids_fails_closed_and_commands_scoped(tmp_path):
    store = tmp_path / "access.json"
    bot = create_bot("123456:TEST_TOKEN", owner_ids=(), access_store_path=store)
    bot.threaded = False
    bot.send_message = MagicMock()
    bot.reply_to = MagicMock()

    bot.process_new_messages([_fake_message(999, "/admin")])
    bot.reply_to.assert_not_called()
    assert "taklifnoma" in bot.send_message.call_args.args[1]

    bot.set_my_commands = MagicMock()
    configure_bot_commands(bot, owner_ids=(12345,))
    assert bot.set_my_commands.call_count == 2


def test_invite_message_uses_html_for_underscored_bot_username(tmp_path):
    store = tmp_path / "access.json"
    owner_id = 100
    bot = create_bot("123456:TEST_TOKEN", owner_ids=(owner_id,), access_store_path=store)
    bot.threaded = False
    bot.get_me = MagicMock(return_value=SimpleNamespace(username="Bilim_r_v_bot"))
    bot.send_message = MagicMock()

    bot.process_new_messages([_fake_message(owner_id, "/invite")])
    bot.send_message.assert_called_once()
    msg_text = bot.send_message.call_args.args[1]
    assert bot.send_message.call_args.kwargs.get("parse_mode") == "HTML"
    assert "https://t.me/Bilim_r_v_bot?start=invite_" in msg_text
    assert "<code>" in msg_text
