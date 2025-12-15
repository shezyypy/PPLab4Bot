import os
import json
import asyncio
import logging
from typing import Dict, Any, Optional

import aiohttp
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
from aiogram.exceptions import TelegramBadRequest

froim auth_data import token

# Настройки
BOT_TOKEN = token

# Каталог для хранения данных пользователя
DATA_DIR = "data"
os.makedirs(DATA_DIR, exist_ok=True)
SUBS_FILE = os.path.join(DATA_DIR, "subscriptions.json")

# Кэш цен криптовалют (symbol -> (timestamp, price))
PRICE_CACHE: Dict[str, tuple] = {}
CACHE_TTL = 15  # Время жизни кэша в секундах

# Базовый URL Binance
BINANCE_BASE = "https://api.binance.com"

# Настройка логирования
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)
logger.info("Бот запускается...")

# Создание бота и диспетчера
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


# Утилиты JSON
def load_json(path: str, default):
    """Загрузка JSON с обработкой ошибок"""
    try:
        if not os.path.exists(path):
            save_json(path, default)
            return default
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                data = {}
                save_json(path, data)
            return data
    except Exception as e:
        logger.warning("Не удалось загрузить JSON %s: %s", path, e)
        return default


def save_json(path: str, data) -> None:
    """Сохранение JSON с обработкой ошибок"""
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("Не удалось сохранить JSON %s: %s", path, e)


def load_subscriptions() -> Dict[str, Any]:
    """Загрузка подписок пользователей"""
    return load_json(SUBS_FILE, {})


def save_subscriptions(data: Dict[str, Any]):
    """Сохранение подписок пользователей"""
    save_json(SUBS_FILE, data)


# Binance API
async def fetch_price(symbol: str, session: aiohttp.ClientSession) -> Optional[float]:
    """
    Получение цены криптовалюты в USDT через Binance API.
    Используется кэширование для уменьшения количества запросов.
    """
    s = symbol.upper()
    now = asyncio.get_event_loop().time()
    try:
        if s in PRICE_CACHE:
            ts, price = PRICE_CACHE[s]
            if now - ts < CACHE_TTL:
                return price
        url = f"{BINANCE_BASE}/api/v3/ticker/price?symbol={s}USDT"
        async with session.get(url, timeout=10) as resp:
            if resp.status == 200:
                data = await resp.json()
                price = float(data["price"])
                PRICE_CACHE[s] = (now, price)
                return price
    except Exception as e:
        logger.warning("Не удалось получить цену %s: %s", s, e)
    return None


def format_price(price: float) -> str:
    """Форматирование цены для отображения"""
    if price >= 1:
        return f"{price:,.2f}"
    return f"{price:.6f}".rstrip('0').rstrip('.')


# Обработчики команд
@dp.message(Command(commands=["start", "help"]))
async def cmd_start(message: types.Message):
    """Приветственное сообщение и клавиатура"""
    try:
        kb = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="/price BTC")],
                [KeyboardButton(text="/subscribe BTC 1"), KeyboardButton(text="/unsubscribe BTC")],
            ],
            resize_keyboard=True
        )
        await message.answer(
            "Привет! Я бот, который берёт цены с Binance в USDT и может уведомлять по подписке.\n\n"
            "Команды:\n"
            "/price <SYMBOL> — получить цену в USDT\n"
            "/subscribe <SYMBOL> [INTERVAL_MINUTES] — подписка с интервалом\n"
            "/unsubscribe <SYMBOL> — удалить подписку\n"
            "/subscriptions — ваши подписки\n\n"
            "Пример: /subscribe BTC 1 (раз в минуту)",
            reply_markup=kb
        )
    except Exception as e:
        logger.error("Ошибка в обработчике /start: %s", e)


@dp.message(Command("price"))
async def cmd_price(message: types.Message):
    """Обработчик команды /price"""
    try:
        args = message.text.strip().split(maxsplit=1)
        if len(args) < 2:
            return await message.reply("Использование: /price <SYMBOL>")

        symbol = args[1].upper()
        async with aiohttp.ClientSession() as session:
            price_usd = await fetch_price(symbol, session)

        if price_usd is None:
            return await message.reply(f"❌ Символ {symbol} не найден на Binance.")

        text = f"💸 Цена {symbol}: <b>{format_price(price_usd)} USDT</b>"
        await message.reply(text, parse_mode="HTML")
    except Exception as e:
        logger.error("Ошибка в обработчике /price: %s", e)
        await message.reply("Произошла ошибка при получении цены. Попробуйте позже.")


@dp.message(Command("subscribe"))
async def cmd_subscribe(message: types.Message):
    """Обработчик команды /subscribe"""
    try:
        args = message.text.strip().split()
        if len(args) < 2:
            return await message.reply("Использование: /subscribe <SYMBOL> [INTERVAL_MINUTES]")

        symbol = args[1].upper()
        interval = 60  # Значение по умолчанию: 60 минут
        if len(args) >= 3:
            try:
                interval = max(1, int(args[2]))
            except Exception:
                interval = 60

        async with aiohttp.ClientSession() as session:
            price = await fetch_price(symbol, session)
            if price is None:
                return await message.reply(f"❌ Символ {symbol} не найден на Binance.")

        subs = load_subscriptions()
        uid = str(message.from_user.id)
        if uid not in subs:
            subs[uid] = {}
        subs[uid][symbol] = {"interval": interval * 60, "last_sent": 0.0}
        save_subscriptions(subs)
        await message.reply(f"✅ Подписка на {symbol} добавлена. Интервал: {interval} мин.")
    except Exception as e:
        logger.error("Ошибка в обработчике /subscribe: %s", e)
        await message.reply("Произошла ошибка при добавлении подписки.")


@dp.message(Command("unsubscribe"))
async def cmd_unsubscribe(message: types.Message):
    """Обработчик команды /unsubscribe"""
    try:
        args = message.text.strip().split(maxsplit=1)
        if len(args) < 2:
            return await message.reply("Использование: /unsubscribe <SYMBOL>")

        symbol = args[1].upper()
        subs = load_subscriptions()
        uid = str(message.from_user.id)
        if uid in subs and symbol in subs[uid]:
            subs[uid].pop(symbol)
            save_subscriptions(subs)
            await message.reply(f"✅ Подписка на {symbol} удалена.")
        else:
            await message.reply("У вас нет такой подписки.")
    except Exception as e:
        logger.error("Ошибка в обработчике /unsubscribe: %s", e)
        await message.reply("Произошла ошибка при удалении подписки.")


@dp.message(Command("subscriptions"))
async def cmd_subscriptions(message: types.Message):
    """Обработчик команды /subscriptions"""
    try:
        subs = load_subscriptions()
        uid = str(message.from_user.id)
        user_subs = subs.get(uid, {})
        if not user_subs:
            return await message.reply("У вас нет подписок.")
        text = "Ваши подписки:\n" + "\n".join(
            f"• {s} (раз в {v['interval'] // 60} мин)" for s, v in user_subs.items()
        )
        await message.reply(text)
    except Exception as e:
        logger.error("Ошибка в обработчике /subscriptions: %s", e)
        await message.reply("Произошла ошибка при выводе подписок.")


# Фоновый оповещатель
_notifier_task: Optional[asyncio.Task] = None


async def notifier_loop():
    """Фоновый цикл, отправляющий уведомления о ценах по подпискам"""
    while True:
        try:
            subs = load_subscriptions()
            if not subs:
                await asyncio.sleep(5)
                continue
            async with aiohttp.ClientSession() as session:
                now = asyncio.get_event_loop().time()
                for uid, user_subs in subs.items():
                    for s, info in user_subs.items():
                        try:
                            if now - info.get("last_sent", 0) < info.get("interval", 60):
                                continue
                            price_usd = await fetch_price(s, session)
                            if price_usd is None:
                                continue
                            text = f"🔔 {s}: {format_price(price_usd)} USDT"
                            try:
                                await bot.send_message(int(uid), text)
                                info["last_sent"] = now
                            except TelegramBadRequest:
                                logger.warning("Не удалось отправить сообщение пользователю %s", uid)
                        except Exception as e:
                            logger.warning("Ошибка уведомления для %s: %s", s, e)
            save_subscriptions(subs)
            await asyncio.sleep(10)
        except Exception as e:
            logger.error("Ошибка фонового уведомления: %s", e)
            await asyncio.sleep(10)


# Запуск / остановка
@dp.startup()
async def on_startup():
    global _notifier_task
    try:
        _notifier_task = asyncio.create_task(notifier_loop())
        logger.info("Фоновый оповещатель запущен")
    except Exception as e:
        logger.error("Ошибка запуска фонового оповещателя: %s", e)


@dp.shutdown()
async def on_shutdown():
    global _notifier_task
    if _notifier_task:
        _notifier_task.cancel()
        try:
            await _notifier_task
        except Exception:
            pass
    await bot.session.close()
    logger.info("Бот завершил работу")


# Основной запуск
if __name__ == "__main__":
    try:
        dp.run_polling(bot)
    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем")
    except Exception as e:
        logger.error("Ошибка основного цикла бота: %s", e)
