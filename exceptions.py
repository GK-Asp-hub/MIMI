class AuthError(Exception):
    """Ошибка авторизации."""
    pass

class TicketCreateError(Exception):
    """Ошибка при создании заявки."""
    pass

class BotError(Exception):
    """Ошибка при работе бота."""
    pass
