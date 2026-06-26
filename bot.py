import os
import asyncio
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes, ConversationHandler
)

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# States
(
    MAIN_MENU,
    ENTER_PLAYERS,
    ENTER_BALANCE,
    ENTER_FIRST_BET,
    CONFIRM_FIRST_BET,
    ENTER_SECOND_BET,
    CONFIRM_SECOND_BET,
    ENTER_THIRD_BET,
    CONFIRM_THIRD_BET,
    CHOOSE_WINNER,
    MANAGE_PLAYERS,
    EDIT_PLAYER_NAME,
    ADD_PLAYER,
    ADD_PLAYER_BALANCE,
    EDIT_PLAYER_BALANCE,
) = range(15)

# Game state per chat
games = {}

SUITS = ["♠️", "♥️", "♦️", "♣️"]
CARDS = ["🃏", "🎴"]

def get_game(chat_id):
    if chat_id not in games:
        games[chat_id] = {
            "players": {},       # name -> balance
            "pot": 0,
            "bet_round": 0,
            "folded": set(),
            "temp_bet": 0,
            "temp_players_input": [],
            "temp_balance": 0,
            "editing_player": None,
        }
    return games[chat_id]

def reset_round(game):
    game["pot"] = 0
    game["bet_round"] = 0
    game["folded"] = set()
    game["temp_bet"] = 0

def players_status(game):
    lines = []
    for name, bal in game["players"].items():
        fold_mark = " 🚫 _пас_" if name in game["folded"] else ""
        lines.append(f"  👤 *{name}*: {bal}💰{fold_mark}")
    return "\n".join(lines)

def active_players(game):
    return [n for n in game["players"] if n not in game["folded"]]

def build_main_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🃏 Начать игру", callback_data="start_game")],
    ])

def build_fold_keyboard(game, bet_round_label):
    active = active_players(game)
    buttons = []
    for name in active:
        buttons.append([InlineKeyboardButton(f"🚫 {name} — пас", callback_data=f"fold_{name}")])
    buttons.append([InlineKeyboardButton(f"✅ Продолжить ({bet_round_label})", callback_data="continue_bet")])
    return InlineKeyboardMarkup(buttons)

def build_winner_keyboard(game):
    active = active_players(game)
    buttons = [[InlineKeyboardButton(f"🏆 {name}", callback_data=f"winner_{name}")] for name in active]
    return InlineKeyboardMarkup(buttons)

def build_manage_keyboard(game):
    buttons = []
    for name in list(game["players"].keys()):
        buttons.append([
            InlineKeyboardButton(f"✏️ {name}", callback_data=f"edit_{name}"),
            InlineKeyboardButton(f"💰 Баланс", callback_data=f"balance_{name}"),
            InlineKeyboardButton(f"❌ Удалить", callback_data=f"remove_{name}"),
        ])
    buttons.append([InlineKeyboardButton("➕ Добавить игрока", callback_data="add_player")])
    if len(game["players"]) >= 2:
        buttons.append([InlineKeyboardButton("🎮 Начать раунд", callback_data="new_round_same")])
    buttons.append([InlineKeyboardButton("🔙 В главное меню", callback_data="main_menu")])
    return InlineKeyboardMarkup(buttons)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    get_game(chat_id)
    text = (
        "♠️♥️♦️♣️\n"
        "*Добро пожаловать в покер-бот!* 🎰\n\n"
        "Здесь вы можете управлять ставками и балансами игроков прямо в Telegram.\n\n"
        "Нажмите кнопку ниже, чтобы начать новый раунд! 👇"
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=build_main_menu_keyboard())
    return MAIN_MENU

async def main_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data == "start_game":
        game["temp_players_input"] = []
        text = (
            "👥 *Введите имена игроков*\n\n"
            "Напишите имена игроков через запятую или каждое с новой строки.\n"
            "_Минимум 2 игрока._\n\n"
            "Пример: `Алекс, Мария, Иван`"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return ENTER_PLAYERS

    elif query.data == "main_menu":
        text = (
            "♠️♥️♦️♣️\n"
            "*Главное меню* 🎰\n\n"
            "Нажмите кнопку ниже, чтобы начать новый раунд!"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=build_main_menu_keyboard())
        return MAIN_MENU

async def enter_players(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)

    text = update.message.text.strip()
    if "," in text:
        names = [n.strip() for n in text.split(",") if n.strip()]
    else:
        names = [n.strip() for n in text.split("\n") if n.strip()]

    if len(names) < 2:
        await update.message.reply_text(
            "⚠️ Нужно минимум *2 игрока*!\n\nВведите имена снова:",
            parse_mode="Markdown"
        )
        return ENTER_PLAYERS

    # Store player names (will set balance after)
    game["temp_players_input"] = names
    names_str = "\n".join([f"  • {n}" for n in names])
    text = (
        f"✅ *Игроки добавлены:*\n{names_str}\n\n"
        f"💰 *Введите начальный баланс* для каждого игрока:\n"
        f"_(одно число для всех)_"
    )
    await update.message.reply_text(text, parse_mode="Markdown")
    return ENTER_BALANCE

async def enter_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)

    try:
        balance = int(update.message.text.strip())
        if balance <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Введите целое положительное число!")
        return ENTER_BALANCE

    game["players"] = {name: balance for name in game["temp_players_input"]}
    reset_round(game)

    status = players_status(game)
    text = (
        f"🎲 *Раунд начинается!*\n\n"
        f"*Игроки и балансы:*\n{status}\n\n"
        f"🏦 *Банк:* {game['pot']}💰\n\n"
        f"💵 *Введите сумму первой ставки*\n"
        f"_(она спишется с каждого активного игрока в банк)_"
    )
    await update.message.reply_text(text, parse_mode="Markdown")
    return ENTER_FIRST_BET

async def enter_first_bet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)

    try:
        bet = int(update.message.text.strip())
        if bet <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Введите целое положительное число!")
        return ENTER_FIRST_BET

    active = active_players(game)
    # Check if anyone can pay
    affordable = [n for n in active if game["players"][n] >= bet]
    if not affordable:
        await update.message.reply_text(
            f"⚠️ Ни у кого нет {bet}💰. Введите меньшую ставку:",
            parse_mode="Markdown"
        )
        return ENTER_FIRST_BET

    game["temp_bet"] = bet
    status = players_status(game)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Подтвердить ставку", callback_data="confirm_bet_1")],
        [InlineKeyboardButton("✏️ Изменить ставку", callback_data="change_bet_1")],
    ])
    text = (
        f"*Ставка 1 из 3* 🃏\n\n"
        f"*Игроки и балансы:*\n{status}\n\n"
        f"🏦 *Банк:* {game['pot']}💰\n\n"
        f"💵 Сумма ставки: *{bet}💰* (с каждого активного игрока)\n\n"
        f"Подтвердить или изменить?"
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=keyboard)
    return CONFIRM_FIRST_BET

async def confirm_first_bet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data == "change_bet_1":
        await query.edit_message_text(
            "✏️ Введите новую сумму первой ставки:",
            parse_mode="Markdown"
        )
        return ENTER_FIRST_BET

    if query.data == "confirm_bet_1":
        bet = game["temp_bet"]
        active = active_players(game)

        # Check if all fold before first bet
        if len(active) == 0:
            await query.edit_message_text(
                "🃏 Все игроки спасовали до первой ставки. Деньги не списаны!",
                parse_mode="Markdown",
                reply_markup=build_main_menu_keyboard()
            )
            return MAIN_MENU

        # Deduct bet from active players
        actually_paid = []
        for name in active:
            if game["players"][name] >= bet:
                game["players"][name] -= bet
                game["pot"] += bet
                actually_paid.append(name)

        game["bet_round"] = 1

        status = players_status(game)
        fold_keyboard = build_fold_keyboard(game, "2-я ставка")
        text = (
            f"✅ *Первая ставка принята!*\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"⬇️ Кто-то хочет *спасовать* перед второй ставкой?\n"
            f"Или нажмите ✅ продолжить, чтобы ввести вторую ставку."
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=fold_keyboard)
        return ENTER_SECOND_BET

async def handle_fold_or_continue_2(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data.startswith("fold_"):
        player_name = query.data[5:]
        if player_name in game["players"] and player_name not in game["folded"]:
            game["folded"].add(player_name)

        active = active_players(game)
        # If only 1 active left — they win
        if len(active) == 1:
            winner = active[0]
            game["players"][winner] += game["pot"]
            pot_won = game["pot"]
            game["pot"] = 0
            status = players_status(game)
            text = (
                f"🏆 *{winner} забирает банк!*\n\n"
                f"Все остальные спасовали.\n"
                f"*+{pot_won}💰* начислено {winner}!\n\n"
                f"*Итоговые балансы:*\n{status}\n\n"
                f"Хотите сыграть ещё или изменить список игроков?"
            )
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Новый раунд", callback_data="new_round_same")],
                [InlineKeyboardButton("👥 Управление игроками", callback_data="manage_players_after")],
            ])
            await query.edit_message_text(text, parse_mode="Markdown", reply_markup=keyboard)
            return MANAGE_PLAYERS

        if len(active) == 0:
            text = "🃏 Все спасовали! Деньги остаются в банке или сгорают."
            await query.edit_message_text(text, parse_mode="Markdown", reply_markup=build_main_menu_keyboard())
            return MAIN_MENU

        status = players_status(game)
        fold_keyboard = build_fold_keyboard(game, "2-я ставка")
        text = (
            f"🚫 *{player_name} спасовал!*\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"Кто ещё хочет спасовать? Или продолжить:"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=fold_keyboard)
        return ENTER_SECOND_BET

    if query.data == "continue_bet":
        status = players_status(game)
        text = (
            f"*Ставка 2 из 3* 🃏\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"💵 Введите сумму второй ставки:"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return ENTER_SECOND_BET

async def enter_second_bet_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)

    try:
        bet = int(update.message.text.strip())
        if bet <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Введите целое положительное число!")
        return ENTER_SECOND_BET

    game["temp_bet"] = bet
    status = players_status(game)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Подтвердить ставку", callback_data="confirm_bet_2")],
        [InlineKeyboardButton("✏️ Изменить ставку", callback_data="change_bet_2")],
    ])
    text = (
        f"*Ставка 2 из 3* 🃏\n\n"
        f"*Игроки и балансы:*\n{status}\n\n"
        f"🏦 *Банк:* {game['pot']}💰\n\n"
        f"💵 Сумма ставки: *{bet}💰* (с каждого активного игрока)\n\n"
        f"Подтвердить или изменить?"
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=keyboard)
    return CONFIRM_SECOND_BET

async def confirm_second_bet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data == "change_bet_2":
        status = players_status(game)
        text = (
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"✏️ Введите новую сумму второй ставки:"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return ENTER_SECOND_BET

    if query.data == "confirm_bet_2":
        bet = game["temp_bet"]
        active = active_players(game)

        for name in active:
            if game["players"][name] >= bet:
                game["players"][name] -= bet
                game["pot"] += bet

        game["bet_round"] = 2

        status = players_status(game)
        fold_keyboard = build_fold_keyboard(game, "3-я ставка")
        text = (
            f"✅ *Вторая ставка принята!*\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"⬇️ Кто-то хочет *спасовать* перед третьей ставкой?\n"
            f"Или нажмите ✅ продолжить, чтобы ввести третью ставку."
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=fold_keyboard)
        return ENTER_THIRD_BET

async def handle_fold_or_continue_3(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data.startswith("fold_"):
        player_name = query.data[5:]
        if player_name in game["players"] and player_name not in game["folded"]:
            game["folded"].add(player_name)

        active = active_players(game)
        if len(active) == 1:
            winner = active[0]
            game["players"][winner] += game["pot"]
            pot_won = game["pot"]
            game["pot"] = 0
            status = players_status(game)
            text = (
                f"🏆 *{winner} забирает банк!*\n\n"
                f"Все остальные спасовали.\n"
                f"*+{pot_won}💰* начислено {winner}!\n\n"
                f"*Итоговые балансы:*\n{status}\n\n"
                f"Хотите сыграть ещё или изменить список игроков?"
            )
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Новый раунд", callback_data="new_round_same")],
                [InlineKeyboardButton("👥 Управление игроками", callback_data="manage_players_after")],
            ])
            await query.edit_message_text(text, parse_mode="Markdown", reply_markup=keyboard)
            return MANAGE_PLAYERS

        if len(active) == 0:
            text = "🃏 Все спасовали! Деньги остаются в банке или сгорают."
            await query.edit_message_text(text, parse_mode="Markdown", reply_markup=build_main_menu_keyboard())
            return MAIN_MENU

        status = players_status(game)
        fold_keyboard = build_fold_keyboard(game, "3-я ставка")
        text = (
            f"🚫 *{player_name} спасовал!*\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"Кто ещё хочет спасовать? Или продолжить:"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=fold_keyboard)
        return ENTER_THIRD_BET

    if query.data == "continue_bet":
        status = players_status(game)
        text = (
            f"*Ставка 3 из 3* 🃏\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"💵 Введите сумму третьей (финальной) ставки:"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return ENTER_THIRD_BET

async def enter_third_bet_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)

    try:
        bet = int(update.message.text.strip())
        if bet <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Введите целое положительное число!")
        return ENTER_THIRD_BET

    game["temp_bet"] = bet
    status = players_status(game)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Подтвердить финальную ставку", callback_data="confirm_bet_3")],
        [InlineKeyboardButton("✏️ Изменить ставку", callback_data="change_bet_3")],
    ])
    text = (
        f"*Финальная ставка 3 из 3* 🃏\n\n"
        f"*Игроки и балансы:*\n{status}\n\n"
        f"🏦 *Банк:* {game['pot']}💰\n\n"
        f"💵 Сумма ставки: *{bet}💰* (с каждого активного игрока)\n\n"
        f"Подтвердить или изменить?"
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=keyboard)
    return CONFIRM_THIRD_BET

async def confirm_third_bet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data == "change_bet_3":
        status = players_status(game)
        text = (
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"✏️ Введите новую сумму третьей ставки:"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return ENTER_THIRD_BET

    if query.data == "confirm_bet_3":
        bet = game["temp_bet"]
        active = active_players(game)

        for name in active:
            if game["players"][name] >= bet:
                game["players"][name] -= bet
                game["pot"] += bet

        game["bet_round"] = 3

        status = players_status(game)

        # Now choose winner
        winner_keyboard = build_winner_keyboard(game)
        text = (
            f"✅ *Финальная ставка принята!*\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"🏆 *Выберите победителя!*\n"
            f"Победитель получит весь банк:"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=winner_keyboard)
        return CHOOSE_WINNER

async def choose_winner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data.startswith("winner_"):
        winner = query.data[7:]
        if winner in game["players"]:
            pot_won = game["pot"]
            game["players"][winner] += pot_won
            game["pot"] = 0
            status = players_status(game)
            text = (
                f"🎉🏆 *{winner} побеждает!* 🏆🎉\n\n"
                f"*+{pot_won}💰* добавлено на баланс!\n\n"
                f"*Итоговые балансы:*\n{status}\n\n"
                f"♠️♥️♦️♣️ Отличная игра! Что дальше?"
            )
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Новый раунд", callback_data="new_round_same")],
                [InlineKeyboardButton("👥 Управление игроками", callback_data="manage_players_after")],
            ])
            await query.edit_message_text(text, parse_mode="Markdown", reply_markup=keyboard)
            return MANAGE_PLAYERS

async def manage_players_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    game = get_game(chat_id)

    if query.data == "new_round_same":
        reset_round(game)
        status = players_status(game)
        text = (
            f"🔄 *Новый раунд!* Те же игроки, те же балансы.\n\n"
            f"*Игроки и балансы:*\n{status}\n\n"
            f"🏦 *Банк:* {game['pot']}💰\n\n"
            f"💵 Введите сумму первой ставки:"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return ENTER_FIRST_BET

    if query.data == "manage_players_after":
        status = players_status(game)
        text = (
            f"👥 *Управление игроками*\n\n"
            f"*Текущие игроки:*\n{status}\n\n"
            f"Выберите действие:"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=build_manage_keyboard(game))
        return MANAGE_PLAYERS

    if query.data == "add_player":
        await query.edit_message_text(
            "➕ Введите имя нового игрока:",
            parse_mode="Markdown"
        )
        return ADD_PLAYER

    if query.data.startswith("remove_"):
        name = query.data[7:]
        if name in game["players"]:
            del game["players"][name]
        status = players_status(game)
        text = (
            f"❌ *{name} удалён!*\n\n"
            f"*Текущие игроки:*\n{status if status else '  _(нет игроков)_'}\n\n"
            f"Выберите действие:"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=build_manage_keyboard(game))
        return MANAGE_PLAYERS

    if query.data.startswith("balance_"):
        name = query.data[8:]
        game["editing_player"] = name
        current = game["players"].get(name, 0)
        await query.edit_message_text(
            f"💰 Текущий баланс *{name}*: *{current}💰*\n\nВведите новый баланс:",
            parse_mode="Markdown"
        )
        return EDIT_PLAYER_BALANCE

    if query.data.startswith("edit_"):
        name = query.data[5:]
        game["editing_player"] = name
        await query.edit_message_text(
            f"✏️ Введите новое имя для игрока *{name}*:",
            parse_mode="Markdown"
        )
        return EDIT_PLAYER_NAME

    if query.data == "main_menu":
        text = (
            "♠️♥️♦️♣️\n"
            "*Главное меню* 🎰\n\n"
            "Нажмите кнопку ниже, чтобы начать новый раунд!"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=build_main_menu_keyboard())
        return MAIN_MENU

    if query.data == "start_game":
        game["temp_players_input"] = []
        text = (
            "👥 *Введите имена игроков*\n\n"
            "Напишите имена игроков через запятую или каждое с новой строки.\n"
            "_Минимум 2 игрока._\n\n"
            "Пример: `Алекс, Мария, Иван`"
        )
        await query.edit_message_text(text, parse_mode="Markdown")
        return ENTER_PLAYERS

async def edit_player_name_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)
    new_name = update.message.text.strip()
    old_name = game.get("editing_player")

    if old_name and old_name in game["players"]:
        bal = game["players"].pop(old_name)
        game["players"][new_name] = bal
        game["editing_player"] = None

    status = players_status(game)
    text = (
        f"✅ *{old_name}* переименован в *{new_name}*!\n\n"
        f"*Текущие игроки:*\n{status}\n\n"
        f"Выберите действие:"
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=build_manage_keyboard(game))
    return MANAGE_PLAYERS

async def edit_player_balance_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)
    name = game.get("editing_player")

    try:
        new_balance = int(update.message.text.strip())
        if new_balance < 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Введите целое неотрицательное число!")
        return EDIT_PLAYER_BALANCE

    old_balance = game["players"].get(name, 0)
    game["players"][name] = new_balance
    game["editing_player"] = None

    status = players_status(game)
    text = (
        f"✅ Баланс *{name}* изменён: *{old_balance}💰* → *{new_balance}💰*\n\n"
        f"*Текущие игроки:*\n{status}\n\n"
        f"Выберите действие:"
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=build_manage_keyboard(game))
    return MANAGE_PLAYERS

async def add_player_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)
    new_name = update.message.text.strip()

    if not new_name:
        await update.message.reply_text("⚠️ Введите непустое имя!")
        return ADD_PLAYER

    game["editing_player"] = new_name
    await update.message.reply_text(
        f"💰 Введите стартовый баланс для *{new_name}*:",
        parse_mode="Markdown"
    )
    return ADD_PLAYER_BALANCE

async def add_player_balance_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    game = get_game(chat_id)
    new_name = game.get("editing_player")

    try:
        balance = int(update.message.text.strip())
        if balance <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Введите целое положительное число!")
        return ADD_PLAYER_BALANCE

    game["players"][new_name] = balance
    game["editing_player"] = None

    status = players_status(game)
    text = (
        f"✅ *{new_name}* добавлен с балансом *{balance}💰*!\n\n"
        f"*Текущие игроки:*\n{status}\n\n"
        f"Выберите действие:"
    )
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=build_manage_keyboard(game))
    return MANAGE_PLAYERS

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "❌ Действие отменено. Возвращаемся в главное меню.",
        reply_markup=build_main_menu_keyboard()
    )
    return MAIN_MENU

def start_health_server():
    port_str = os.environ.get("PORT")
    if not port_str:
        return
    port = int(port_str)

    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
        def log_message(self, format, *args):
            pass

    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()
    logger.info(f"Health-сервер запущен на порту {port}")

async def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN не задан!")

    app = Application.builder().token(token).build()

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CallbackQueryHandler(main_menu_callback, pattern="^start_game$"),
        ],
        states={
            MAIN_MENU: [
                CallbackQueryHandler(main_menu_callback, pattern="^(start_game|main_menu)$"),
            ],
            ENTER_PLAYERS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, enter_players),
            ],
            ENTER_BALANCE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, enter_balance),
            ],
            ENTER_FIRST_BET: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, enter_first_bet),
            ],
            CONFIRM_FIRST_BET: [
                CallbackQueryHandler(confirm_first_bet, pattern="^(confirm_bet_1|change_bet_1)$"),
            ],
            ENTER_SECOND_BET: [
                CallbackQueryHandler(handle_fold_or_continue_2, pattern="^(fold_.+|continue_bet)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, enter_second_bet_text),
            ],
            CONFIRM_SECOND_BET: [
                CallbackQueryHandler(confirm_second_bet, pattern="^(confirm_bet_2|change_bet_2)$"),
            ],
            ENTER_THIRD_BET: [
                CallbackQueryHandler(handle_fold_or_continue_3, pattern="^(fold_.+|continue_bet)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, enter_third_bet_text),
            ],
            CONFIRM_THIRD_BET: [
                CallbackQueryHandler(confirm_third_bet, pattern="^(confirm_bet_3|change_bet_3)$"),
            ],
            CHOOSE_WINNER: [
                CallbackQueryHandler(choose_winner, pattern="^winner_.+$"),
            ],
            MANAGE_PLAYERS: [
                CallbackQueryHandler(manage_players_callback, pattern="^(new_round_same|manage_players_after|add_player|remove_.+|balance_.+|edit_.+|main_menu|start_game)$"),
            ],
            EDIT_PLAYER_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_player_name_text),
            ],
            ADD_PLAYER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_player_text),
            ],
            ADD_PLAYER_BALANCE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_player_balance_text),
            ],
            EDIT_PLAYER_BALANCE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_player_balance_text),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        per_chat=True,
        allow_reentry=True,
    )

    app.add_handler(conv_handler)

    start_health_server()

    logger.info("Бот запущен!")
    async with app:
        await app.start()
        await app.updater.start_polling(drop_pending_updates=True)
        await asyncio.Event().wait()
        await app.updater.stop()
        await app.stop()

if __name__ == "__main__":
    asyncio.run(main())
