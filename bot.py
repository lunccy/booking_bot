import asyncio
import logging
import sqlite3
import os
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID")) 
bot = Bot(token=TOKEN)
dp = Dispatcher()

# --- БАЗА ДАННЫХ ---
def init_db():
    conn = sqlite3.connect("booking.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            price INTEGER
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            name TEXT,
            phone TEXT,
            service TEXT,
            date TEXT,
            time TEXT
        )
    """)
    cursor.execute("SELECT COUNT(*) FROM services")
    if cursor.fetchone()[0] == 0:
        cursor.executemany("INSERT INTO services (name, price) VALUES (?, ?)", [
            ("Стрижка", 1500),
            ("Стрижка + борода", 2500),
            ("Борода", 1000)
        ])
    conn.commit()
    conn.close()

# --- СОСТОЯНИЯ ---
class BookingStates(StatesGroup):
    choosing_service = State()
    entering_name = State()
    entering_phone = State()
    choosing_date = State()
    choosing_time = State()

# --- ФУНКЦИЯ КЛАВИАТУРЫ ДАТ ---
async def send_date_keyboard(message_or_callback, state: FSMContext, start_date: datetime, edit=False):
    dates = [start_date + timedelta(days=i) for i in range(3)]
    
    date_buttons = []
    for d in dates:
        date_str = d.strftime("%d.%m")
        full_date = d.strftime("%d.%m.%Y")
        date_buttons.append(
            InlineKeyboardButton(text=date_str, callback_data=f"pickdate_{full_date}")
        )
    
    prev_date = (start_date - timedelta(days=3)).strftime("%d.%m.%Y")
    next_date = (start_date + timedelta(days=3)).strftime("%d.%m.%Y")
    nav_buttons = [
        InlineKeyboardButton(text="◀ Назад", callback_data=f"navdate_{prev_date}"),
        InlineKeyboardButton(text="Вперед ▶", callback_data=f"navdate_{next_date}")
    ]
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        date_buttons,
        nav_buttons
    ])
    
    text = "📅 Выбери дату (листай стрелками):"
    
    if edit and isinstance(message_or_callback, types.CallbackQuery):
        await message_or_callback.message.edit_text(text, reply_markup=keyboard)
    else:
        await message_or_callback.answer(text, reply_markup=keyboard)

# --- КОМАНДА /start ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привет! 👋 Это бот для записи в барбершоп.\n"
        "Нажми /book, чтобы записаться на услугу."
    )

# --- КОМАНДА /book ---
@dp.message(Command("book"))
async def cmd_book(message: types.Message, state: FSMContext):
    conn = sqlite3.connect("booking.db")
    cursor = conn.cursor()
    cursor.execute("SELECT id, name, price FROM services")
    services = cursor.fetchall()
    conn.close()

    keyboard_buttons = []
    for service_id, name, price in services:
        keyboard_buttons.append([
            InlineKeyboardButton(text=f"{name} — {price}₽", callback_data=f"service_{service_id}")
        ])

    keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
    await message.answer("Выбери услугу:", reply_markup=keyboard)
    await state.set_state(BookingStates.choosing_service)

# --- ВЫБОР УСЛУГИ ---
@dp.callback_query(BookingStates.choosing_service, F.data.startswith("service_"))
async def process_service(callback: types.CallbackQuery, state: FSMContext):
    service_id = int(callback.data.split("_")[1])
    
    conn = sqlite3.connect("booking.db")
    cursor = conn.cursor()
    cursor.execute("SELECT name, price FROM services WHERE id = ?", (service_id,))
    service = cursor.fetchone()
    conn.close()

    if not service:
        await callback.answer("Услуга не найдена")
        return

    await state.update_data(service_name=service[0])
    await callback.message.edit_text(f"Ты выбрал: {service[0]} ({service[1]}₽).\nТеперь напиши свое имя:")
    await state.set_state(BookingStates.entering_name)
    await callback.answer()

# --- ВВОД ИМЕНИ ---
@dp.message(BookingStates.entering_name)
async def process_name(message: types.Message, state: FSMContext):
    await state.update_data(name=message.text)
    await message.answer("Отлично! Теперь напиши свой номер телефона:")
    await state.set_state(BookingStates.entering_phone)

# --- ВВОД ТЕЛЕФОНА ---
@dp.message(BookingStates.entering_phone)
async def process_phone(message: types.Message, state: FSMContext):
    if len(message.text) < 10 or not message.text.isdigit():
        await message.answer("Пожалуйста, введи корректный номер телефона (только цифры, минимум 10).")
        return

    await state.update_data(phone=message.text)
    today = datetime.now()
    await send_date_keyboard(message, state, today)
    await state.set_state(BookingStates.choosing_date)

# --- НАВИГАЦИЯ ПО ДАТАМ ---
@dp.callback_query(BookingStates.choosing_date, F.data.startswith("navdate_"))
async def process_nav_date(callback: types.CallbackQuery, state: FSMContext):
    new_start_str = callback.data.split("_")[1]
    new_start = datetime.strptime(new_start_str, "%d.%m.%Y")
    await send_date_keyboard(callback, state, new_start, edit=True)
    await callback.answer()

# --- ВЫБОР КОНКРЕТНОЙ ДАТЫ ---
@dp.callback_query(BookingStates.choosing_date, F.data.startswith("pickdate_"))
async def process_pick_date(callback: types.CallbackQuery, state: FSMContext):
    date_str = callback.data.split("_")[1]
    await state.update_data(date=date_str)
    
    # Получаем все занятые времена на эту дату
    conn = sqlite3.connect("booking.db")
    cursor = conn.cursor()
    cursor.execute("SELECT time FROM appointments WHERE date = ?", (date_str,))
    booked_times = [row[0] for row in cursor.fetchall()]
    conn.close()
    
    # Все возможные слоты
    all_times = ["10:00", "12:00", "14:00", "16:00", "18:00"]
    
    keyboard_buttons = []
    for t in all_times:
        if t in booked_times:
            # Если время занято, создаем кнопку, которая не нажимается (или с крестиком)
            keyboard_buttons.append([
                InlineKeyboardButton(text=f"❌ {t} (занято)", callback_data="booked_noop")
            ])
        else:
            keyboard_buttons.append([
                InlineKeyboardButton(text=t, callback_data=f"time_{t}")
            ])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
    await callback.message.edit_text(f"Дата: {date_str}. Выбери свободное время:", reply_markup=keyboard)
    await state.set_state(BookingStates.choosing_time)
    await callback.answer()

@dp.callback_query(F.data == "booked_noop")
async def noop_handler(callback: types.CallbackQuery):
    await callback.answer("Это время уже занято. Выбери другое.", show_alert=True)

# --- ВЫБОР ВРЕМЕНИ И СОХРАНЕНИЕ ---
@dp.callback_query(BookingStates.choosing_time, F.data.startswith("time_"))
async def process_time(callback: types.CallbackQuery, state: FSMContext):
    time_str = callback.data.split("_")[1]
    data = await state.get_data()
    
    conn = sqlite3.connect("booking.db")
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO appointments (user_id, name, phone, service, date, time)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        callback.from_user.id,
        data.get("name"),
        data.get("phone"),
        data.get("service_name"),
        data.get("date"),
        time_str
    ))
    conn.commit()
    conn.close()
    
    result_text = (
        f"✅ <b>Запись подтверждена!</b>\n\n"
        f"✂️ Услуга: {data.get('service_name')}\n"
        f"👤 Имя: {data.get('name')}\n"
        f"📞 Телефон: {data.get('phone')}\n"
        f"📅 Дата: {data.get('date')}\n"
        f"🕐 Время: {time_str}\n\n"
        f"Ждем тебя!"
    )
    
    await callback.message.edit_text(result_text, parse_mode="HTML")
    await state.clear()
    await callback.answer("Запись сохранена! 🎉")

# --- КОМАНДА /admin ---
@dp.message(Command("admin"))
async def cmd_admin(message: types.Message):
    # Проверяем, что команду пишет владелец
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ У тебя нет доступа к этой команде.")
        return
    
    await show_admin_page(message, 0)

# Функция, которая показывает одну запись по её индексу
async def show_admin_page(message: types.Message, page: int):
    conn = sqlite3.connect("booking.db")
    cursor = conn.cursor()
    cursor.execute("SELECT id, name, phone, service, date, time FROM appointments")
    appointments = cursor.fetchall()
    conn.close()

    if not appointments:
        await message.answer("Записей пока нет.")
        return

    # Проверяем, чтобы индекс не вышел за пределы списка
    if page < 0:
        page = 0
    if page >= len(appointments):
        page = len(appointments) - 1

    app_id, name, phone, service, date, time = appointments[page]
    total = len(appointments)

    text = (
        f"📋 <b>Запись {page + 1} из {total}</b>\n\n"
        f"👤 <b>{name}</b>\n"
        f"📞 {phone}\n"
        f"✂️ {service}\n"
        f"📅 {date} в {time}\n"
    )

    # Создаем кнопки навигации и отмены
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data=f"admin_page_{page - 1}"),
            InlineKeyboardButton(text=f"❌ Отменить", callback_data=f"cancel_{app_id}"),
            InlineKeyboardButton(text="Вперед ➡️", callback_data=f"admin_page_{page + 1}")
        ]
    ])

    # Если это ответ на нажатие кнопки, редактируем сообщение, иначе отправляем новое
    if isinstance(message, types.CallbackQuery):
        await message.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@dp.callback_query(F.data.startswith("admin_page_"))
async def process_admin_page(callback: types.CallbackQuery):
    page = int(callback.data.split("_")[2])
    await show_admin_page(callback, page)
    await callback.answer()

@dp.callback_query(F.data.startswith("cancel_"))
async def process_cancel(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔ Доступ запрещен.", show_alert=True)
        return
    app_id = int(callback.data.split("_")[1])
    
    conn = sqlite3.connect("booking.db")
    cursor = conn.cursor()
    cursor.execute("DELETE FROM appointments WHERE id = ?", (app_id,))
    conn.commit()
    conn.close()
    
    await callback.answer("Запись удалена.", show_alert=True)
    # После удаления возвращаемся к админке (на первую страницу)
    await show_admin_page(callback, 0)

# --- ЗАПУСК ---
async def main():
    init_db()
    print("Бот для записи запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())