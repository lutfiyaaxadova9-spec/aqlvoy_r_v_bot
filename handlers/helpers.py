import logging

from telebot import TeleBot

logger = logging.getLogger(__name__)


def safe_delete_message(bot: TeleBot, chat_id: int, message_id: int) -> None:
    """Xabarni xavfsiz tarzda o'chiradi (xato bo'lsa, logga yozadi)."""
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        logger.debug("Holat xabarini o'chirib bo'lmadi: %s", message_id)


def safe_edit_message(
    bot: TeleBot,
    chat_id: int,
    message_id: int,
    text: str,
    reply_markup=None,
) -> None:
    """Xabarni tahrirlaydi; imkoni bo'lmasa yangi xabar yuboradi."""
    try:
        bot.edit_message_text(
            text,
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=reply_markup,
        )
    except Exception:
        bot.send_message(chat_id, text, reply_markup=reply_markup)
