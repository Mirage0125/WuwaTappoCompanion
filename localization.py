# -*- coding: utf-8 -*-
"""Small, offline localization layer for Wuwa Tappo Companion."""
from __future__ import annotations

import re
from tkinter import StringVar
from typing import Callable

_TRANSLATIONS_EN = dict([["Автофарм + автокликер","Autofarm + autoclicker"],["Только автофарм","Autofarm only"],["Только автокликер","Autoclicker only"],["ВКЛ","ON"],["ВЫКЛ","OFF"],["Главная","Home"],["Авто","Auto"],["Настройки","Settings"],["Логи","Logs"],["Обзор состояния и статистики","Status overview"],["Клики","Clicks"],["Никнейм","Nickname"],["Баланс и сундуки","Balance & chests"],["Баланс","Balance"],["Клики в Tappo","Tappo clicks"],["Верхний сундук","Upper chest"],["Нижний сундук","Lower chest"],["Подключение к оригинальному Tappo","Connection to original Tappo"],["Запустить Wuwa Tappo","Launch Wuwa Tappo"],["Выбрать файл…","Choose file…"],["Проверить зависшую запись CDP","Check stale CDP setting"],["Для баланса и таймеров запускай Tappo этой кнопкой. Windows может запросить UAC.","Launch Tappo with this button to read the balance and timers. Windows may show a UAC prompt."],["CDP работает локально, но без отдельной фильтрации другие программы на этом компьютере потенциально могут обратиться к его порту.","CDP runs locally. Without per-application filtering, other programs on this PC may be able to access its port."],["Управление автофармом и автокликером","Autofarm & autoclicker controls"],["Выбери, какие задачи Companion должен выполнять. Режим можно менять перед каждым запуском.","Choose which tasks Companion should run. You can change the mode before each start."],["Режим работы","Operating mode"],["Сундуки и клики одновременно","Chests + clicks"],["Обе задачи работают вместе","Run both tasks together"],["Сбор сундуков без движения курсора","Collect chests without moving the cursor"],["Курсор остаётся свободен","The cursor stays free"],["Накопление кликов без открытия сундуков","Accumulate clicks without opening chests"],["Сундуки не открываются","Chests are not opened"],["Точка и интервал","Target & interval"],["Точка","Target"],["Выбрать","Select"],["Сбросить","Clear"],["Интервал (мс)","Interval (ms)"],["100 мс ≈ 10 кликов/с","100 ms ≈ 10 clicks/sec"],["Глобальная остановка","Global stop"],["Состояние","Status"],["Автофарм не двигает курсор. Автокликер использует выбранную точку или CDP; активное окно Tappo не требуется.","Autofarm does not move the cursor. The autoclicker uses the selected point or CDP; Tappo does not need to be the active window."],["Параметры Companion","Companion settings"],["Горячая клавиша остановки фарма","Farm stop hotkey"],["Выбери клавишу или сочетание Ctrl/Alt/Shift. «По умолчанию» возвращает End.","Choose a key or a Ctrl/Alt/Shift combination. “Default” restores End."],["По умолчанию","Default"],["Автомасштаб интерфейса","Automatic UI scaling"],["Размер элементов автоматически подстраивается под окно в диапазоне 85–125%.","The interface automatically scales to the window size between 85% and 125%."],["Запускать Companion вместе с Windows","Start Companion with Windows"],["Добавляет Companion в Автозагрузку Windows.","Adds Companion to Windows startup."],["Автоматически запускать выбранный режим","Automatically start the selected mode"],["После авторизации в Tappo включит последний выбранный режим.","Starts the last selected mode after you sign in to Tappo."],["Язык интерфейса","Interface language"],["Сейчас доступен русский язык.","Choose Russian or English for the interface."],["Путь к WuwaTappo.exe","WuwaTappo.exe path"],["Исполняемый файл оригинального Tappo","Original Tappo executable"],["Файл ещё не выбран","No file selected"],["Обновления Companion","Companion updates"],["Проверяет стабильные релизы GitHub и показывает состояние загрузки.","Checks stable GitHub releases and shows download status."],["Проверить обновления","Check for updates"],["Перезагрузить компаньона","Restart Companion"],["Сейчас работает автофарм. Перезапустить Companion и остановить текущую операцию?","Autofarm is running. Restart Companion and stop the current operation?"],["Перезапустить Companion сейчас? Открытый Wuwa Tappo останется запущенным.","Restart Companion now? The already open Wuwa Tappo will stay open."],["Перезагрузка Companion","Restart Companion"],["Установщик уже запущен · Companion закроется после проверки готовности","The updater has started · Companion will close after the readiness check"],["Сначала дождись завершения проверки или загрузки обновления","Wait for the update check or download to finish first"],["Дождись завершения запуска или перезапуска Wuwa Tappo","Wait for Wuwa Tappo to finish launching or restarting"],["Перезапускаю Companion…","Restarting Companion…"],["Автоматически устанавливать обновления","Install updates automatically"],["По умолчанию Companion только проверяет обновления. Автоустановка включается вручную и требует подтверждённого запуска установщика.","By default, Companion only checks for updates. Automatic installation is opt-in and starts only after the installer confirms it is ready."],["Подключение и безопасность","Connection & security"],["CDP-порт временный и локальный. Пока Tappo открыт, другие программы на этом компьютере потенциально могут обратиться к нему: отдельной фильтрации приложений в этой версии пока нет.","The CDP port is temporary and local. While Tappo is open, other programs on this PC may be able to access it; this version does not filter access by application."],["Очистка удаляет только зависшую старую запись CDP после сбоя и доступна при полностью закрытом Tappo. Путь к WuwaTappo.exe и остальные настройки Companion сохраняются.","Cleanup removes only a stale CDP setting left after a failure, and is available only when Tappo is fully closed. Your WuwaTappo.exe path and other Companion settings are preserved."],["Проверить и очистить зависшую запись CDP","Check and clean up stale CDP setting"],["Диагностика запуска и работы Companion","Companion launch and runtime diagnostics"],["Обновить","Refresh"],["Копировать всё","Copy all"],["Открыть папку логов","Open logs folder"],["Копировать выделенное","Copy selected"],["Копировать текст","Copy text"],["Выделить всё","Select all"],["ЗАПУСТИТЬ АВТОФАРМ + АВТОКЛИКЕР","START AUTOFARM + AUTOCLICKER"],["СТОП","STOP"],["companion.log · текущая сессия","companion.log · current session"],[" · резервная запись"," · backup log"],["Ошибок и событий в текущей сессии пока нет. Новые записи появятся здесь автоматически.","There are no errors or events in this session yet. New entries will appear here automatically."],["Не удалось скопировать логи","Could not copy logs"],["Не удалось открыть папку логов","Could not open logs folder"],["Wuwa Tappo уже запущен","Wuwa Tappo is already running"],["Tappo оставлен запущенным самостоятельно · подключение Companion недоступно","Tappo was left running independently · Companion cannot connect"],["Связь восстановлена","Connection restored"],["CDP не ответил","CDP did not respond"],["Tappo не запущен","Tappo is not running"],["Tappo запущен вне Companion","Tappo was started outside Companion"],["Запустите Tappo через Companion","Launch Tappo through Companion"],["Ожидаю подключения к Tappo","Waiting for Tappo connection"],["Нет соединения","No connection"],["Нет связи · таймеры продолжают локальный отсчёт","Connection lost · timers continue locally"],["Ожидание обнаружения сундуков в Tappo","Waiting for chests to be detected in Tappo"],["Не выполнен вход","Not signed in"],["Никнейм не найден","Nickname not found"],["Не определён","Unknown"],["Войди в Tappo","Sign in to Tappo"],["Обновлено только что · источник: интерфейс оригинального Tappo","Updated just now · source: original Tappo interface"],["Проверяю GitHub…","Checking GitHub…"],["Проверка…","Checking…"],["Некорректная версия релиза","Invalid release version"],["Доступна версия","Version available"],["Обновлений нет · последняя","Up to date · latest"],["Для EXE нужна полная новая сборка · Update.zip не устанавливается в EXE","An EXE requires a full new build · Update.zip cannot update an EXE"],["Автообновление пропущено: текущая установка собрана в EXE","Auto-update skipped: this installation is an EXE build"],["Автоустановка выключена; Companion оставлен открытым","Automatic installation is off; Companion will stay open"],["Автоустановка доступна только в Windows 10/11","Automatic installation is available only on Windows 10/11"],["Скачиваю обновление","Downloading update"],["Обновление скачано · ожидание закрытия Tappo","Update downloaded · waiting for Tappo to close"],["Автоустановка Update.zip отключена для EXE-сборки · требуется полный EXE-релиз","Update.zip installation is disabled for EXE builds · a full EXE release is required"],["Доступно обновление Wuwa Tappo Companion","Wuwa Tappo Companion update available"],["Открыть страницу обновления на GitHub?","Open the update page on GitHub?"],["Скачивание и установка будут выполняться вручную.","The download and installation will be performed manually."],["Страница обновления","Update page"],["Очистка пока недоступна","Cleanup is currently unavailable"],["Активная настройка сохранена","Active setting preserved"],["Зависшие настройки не найдены","No stale settings found"],["Проверка старой настройки","Check old setting"],["Значение изменилось после проверки; удаление отменено.","The value changed after it was checked; deletion was cancelled."],["Не найден Cleanup_Legacy_CDP.ps1 в комплекте приложения.","Cleanup_Legacy_CDP.ps1 was not found in the application package."],["Нет изменений.","No changes."],["Результат проверки","Check result"],["Выбери WuwaTappo.exe","Select WuwaTappo.exe"],["Исполняемые файлы","Executable files"],["Неподходящий файл","Unsupported file"],["Путь сохранён","Path saved"],["Кнопка запуска Companion нажата","Companion launch button clicked"],["Подготавливаю запуск Wuwa Tappo…","Preparing to launch Wuwa Tappo…"],["Не найден компонент запуска","Launch component missing"],["Ожидаю подтверждение UAC Windows…","Waiting for Windows UAC confirmation…"],["Запуск отменён","Launch cancelled"],["Wuwa Tappo не запускался","Wuwa Tappo was not started"],["Подтверждение UAC получено · проверяю запуск Tappo и CDP…","UAC confirmed · checking Tappo and CDP startup…"],["Временная настройка HKLM будет удалена после закрытия Tappo","The temporary HKLM setting will be removed after Tappo closes"],["Укажи целое число миллисекунд.","Enter an integer number of milliseconds."],["Автозапуск включён","Startup enabled"],["Обнаружен уже запущенный Tappo · ожидаю решения о перезапуске через Companion","An existing Tappo process was detected · waiting for the Companion restart decision"],["Нужно выбрать Wuwa Tappo","Select Wuwa Tappo"],["Автокликер выключен в выбранном режиме","Autoclicker is disabled in the selected mode"],["Автосбор отключён в выбранном режиме","Chest collection is disabled in the selected mode"],["Точка не выбрана · CDP определит чибика автоматически","No point selected · CDP will detect the pet automatically"],["Точка и интервал не используются · курсор свободен","Target and interval are not used · cursor stays free"],["Неизвестная ошибка запуска","Unknown launch error"],["неизвестен","unknown"],["Wuwa Tappo не запущен","Wuwa Tappo is not running"],["только что","just now"],["Войди в оригинальный Tappo и проверь наличие локального профиля Global","Sign in to the original Tappo and check that the local Global profile exists"],["Остановлено: Wuwa Tappo закрыт","Stopped: Wuwa Tappo is closed"],["Кликни по области питомца Wuwa Tappo","Click the Wuwa Tappo pet area"],["Esc — отмена выбора","Esc — cancel selection"],["Сначала останови работу","Stop the current task first"],["Горячую клавишу можно менять после остановки Companion.","The hotkey can be changed after Companion stops."],["Выбор горячей клавиши","Choose hotkey"],["Нажми нужную клавишу или комбинацию","Press a key or key combination"],["Ожидаю нажатие…","Waiting for a key press…"],["Можно использовать Ctrl, Alt или Shift. Esc — отмена.","You can use Ctrl, Alt, or Shift. Esc — cancel."],["Теперь нажми основную клавишу…","Now press the main key…"],["Только Windows","Windows only"],["AFK-фарм доступен в Windows 10/11.","AFK farming is available on Windows 10/11."],["Горячая клавиша занята","Hotkey is already in use"],["Предыдущий обработчик горячей клавиши ещё не завершился.","The previous hotkey handler has not finished yet."],["Не удалось зарегистрировать горячую клавишу","Could not register hotkey"],["Сначала запусти оригинальный Wuwa Tappo.","Start the original Wuwa Tappo first."],["Нет подключения к Tappo","No connection to Tappo"],["Нужен способ клика","A click method is required"],["Некорректный интервал","Invalid interval"],["Автокликер выключен","Autoclicker is disabled"],["Автокликер работает · курсор используется для кликов","Autoclicker running · cursor is being used for clicks"],["Автосбор включён · проверяю готовность сундуков","Chest collection enabled · checking chest readiness"],["АВТОФАРМ + АВТОКЛИКЕР РАБОТАЮТ","AUTOFARM + AUTOCLICKER RUNNING"],["Только автофарм · курсор свободен","Autofarm only · cursor is free"],["Автосбор включён · клики не генерируются","Chest collection enabled · no clicks are generated"],["АВТОФАРМ РАБОТАЕТ · КУРСОР СВОБОДЕН","AUTOFARM RUNNING · CURSOR FREE"],["Только автокликер · сбор сундуков отключён","Autoclicker only · chest collection disabled"],["Автосбор сундуков отключён в этом режиме","Chest collection is disabled in this mode"],["АВТОКЛИКЕР РАБОТАЕТ","AUTOCLICKER RUNNING"],["Автосбор приостановлен · войди в оригинальный Wuwa Tappo","Chest collection paused · sign in to the original Wuwa Tappo"],["Tappo не подтвердил открытие за отведённое время","Tappo did not confirm the chest opening in time"],["подтверждение не получено","no confirmation received"],["Готовый сундук · Tappo пока не отдал баланс кликов","Chest is ready · Tappo has not provided the click balance yet"],["Автосбор приостановлен · Tappo просит войти в аккаунт","Chest collection paused · Tappo requests sign-in"],["Автосбор ждёт, пока Tappo покажет баланс кликов","Chest collection is waiting for Tappo to show the click balance"],["неизвестный ответ Tappo","unknown Tappo response"],["Сбор сундуков приостановлен · Tappo не подтвердил открытие после 5 попыток","Chest collection paused · Tappo did not confirm the opening after 5 attempts"],["Автофарм ждёт баланс 1 000 · автокликер выключен","Autofarm is waiting for a balance of 1,000 · autoclicker disabled"],["Фарм кликов работает · коплю 1 000 для следующего сундука","Click farming is running · saving 1,000 for the next chest"],["Автофарм работает · ожидаю готовности сундуков · курсор свободен","Autofarm running · waiting for chests to become ready · cursor is free"],["Автофарм и автокликер работают · ожидаю готовности сундуков","Autofarm and autoclicker running · waiting for chests to become ready"],["Автосбор сундуков остановлен","Chest collection stopped"],["нижний сундук","lower chest"],["верхний сундук","upper chest"],["Пауза · оригинальный Wuwa Tappo не запущен","Paused · the original Wuwa Tappo is not running"],["Автокликер работает · проверяю, засчитывает ли Tappo физические клики","Autoclicker running · checking whether Tappo counts physical clicks"],["Автокликер работает через CDP · положение чибика обновляется автоматически","Autoclicker running through CDP · pet position updates automatically"],["Резервная экранная точка не выбрана.","Backup screen point is not selected."],["Tappo не засчитал физические клики · автоматически включаю CDP","Tappo did not count physical clicks · enabling CDP automatically"],["Tappo ещё не готов к CDP-кликам","Tappo is not ready for CDP clicks yet"],["Автокликер перешёл на CDP · курсор не перемещается · чибик отслеживается","Autoclicker switched to CDP · cursor does not move · pet tracking is active"],["CDP-резерв ждёт восстановления связи","CDP backup is waiting for the connection to recover"],["Отправлено Companion: {count:,}","Sent by Companion: {count:,}"],["Ошибка AFK-фарма","AFK farming error"],["Работа Companion остановлена","Companion stopped"],["Автосбор отключён в последнем режиме","Chest collection was disabled in the last mode"],["Русский","Russian"],["English","English"]])

_DYNAMIC_PATTERNS = (
    (re.compile(r"^X: (-?\d+)\s+Y: (-?\d+)$"), lambda m: f"X: {m.group(1)}    Y: {m.group(2)}"),
    (re.compile(r"^Отправлено Companion: ([\d ,]+)$"), lambda m: f"Sent by Companion: {m.group(1)}"),
    (re.compile(r"^Синхронизировано: (.*?) · Списано: (.*?)$"), lambda m: f"Synced: {m.group(1)} · Spent: {m.group(2)}"),
    (re.compile(r"^CDP подключён · порт (\d+) · требуется вход в Tappo$"), lambda m: f"CDP connected · port {m.group(1)} · sign in to Tappo"),
    (re.compile(r"^Подключено к оригинальному Tappo · локальный порт (\d+)$"), lambda m: f"Connected to the original Tappo app · local port {m.group(1)}"),
    (re.compile(r"^Осталось (\d{2}:\d{2})$"), lambda m: f"Time remaining: {m.group(1)}"),
    (re.compile(r"^Клавиша (.+)$"), lambda m: f"Hotkey: {m.group(1)}"),
    (re.compile(r"^(.+) — глобальная остановка AFK-фарма$"), lambda m: f"{m.group(1)} — global AFK farming stop"),
    (re.compile(r"^(.+) — глобальная остановка Companion$"), lambda m: f"{m.group(1)} — global Companion stop"),
    (re.compile(r"^(.+) — немедленная остановка AFK-фарма$"), lambda m: f"{m.group(1)} — stop AFK farming immediately"),
    (re.compile(r"^(.+) — остановить выбранные задачи Companion$"), lambda m: f"{m.group(1)} — stop selected Companion tasks"),
    (re.compile(r"^Файл обновлён: (.*?) · (.*?)$"), lambda m: f"File updated: {m.group(1)} · {m.group(2)}"),
    (re.compile(r"^CDP подключён · порт (\d+) · требуется вход в Tappo$"), lambda m: f"CDP connected · port {m.group(1)} · sign in to Tappo"),
    (re.compile(r"^Попытка сбора: нижний сундук · (\d+)/(\d+)$"), lambda m: f"Collecting lower chest · attempt {m.group(1)}/{m.group(2)}"),
    (re.compile(r"^Попытка сбора: верхний сундук · (\d+)/(\d+)$"), lambda m: f"Collecting upper chest · attempt {m.group(1)}/{m.group(2)}"),
    (re.compile(r"^Ошибка сбора: (нижний|верхний) сундук · (.*?) · попытка (\d+)/(\d+)$"), lambda m: f"Chest collection error: {('lower' if m.group(1)=='нижний' else 'upper')} chest · {m.group(2)} · attempt {m.group(3)}/{m.group(4)}"),
    (re.compile(r"^Сбор (нижний|верхний) сундук приостановлен после (\d+) неудачных попыток$"), lambda m: f"Collection of the {('lower' if m.group(1)=='нижний' else 'upper')} chest paused after {m.group(2)} failed attempts"),
)


_TRANSLATIONS_EN.update(dict([
    ("Ожидание файла кликов", "Waiting for click file"),
    ("Ожидаю подключения Tappo…", "Waiting for Tappo connection…"),
    ("Запустите Tappo через Companion", "Launch Tappo through Companion"),
    ("Tappo уже запущен через Companion", "Tappo is already running through Companion"),
    ("Ожидание обнаружения сундуков в Tappo", "Waiting for chests to be detected in Tappo"),
    ("Запуск уже выполняется…", "Launch is already in progress…"),
    ("Запуск отменён · файл WuwaTappo.exe не выбран", "Launch cancelled · WuwaTappo.exe was not selected"),
    ("Автоустановка включена · будет установлено только проверенное стабильное обновление", "Automatic installation enabled · only a verified stable update will be installed"),
    ("Автоустановка обновлений выключена · Companion не будет закрываться для установки", "Automatic update installation disabled · Companion will not close to install updates"),
    ("Автоматическая установка обновлений выключена пользователем", "Automatic update installation disabled by the user"),
    ("Очистка пока недоступна", "Cleanup is currently unavailable"),
    ("Активная настройка сохранена", "Active setting preserved"),
    ("Зависшие настройки не найдены", "No stale settings found"),
    ("Значение изменилось после проверки; удаление отменено.", "The value changed after it was checked; deletion was cancelled."),
    ("Не найден Cleanup_Legacy_CDP.ps1 в комплекте приложения.", "Cleanup_Legacy_CDP.ps1 was not found in the application package."),
    ("Нет изменений.", "No changes."),
    ("Результат проверки", "Check result"),
    ("Выбери WuwaTappo.exe", "Select WuwaTappo.exe"),
    ("Исполняемые файлы", "Executable files"),
    ("Неподходящий файл", "Unsupported file"),
    ("Путь сохранён", "Path saved"),
    ("Подготавливаю запуск Wuwa Tappo…", "Preparing to launch Wuwa Tappo…"),
    ("Не найден компонент запуска", "Launch component missing"),
    ("Ожидаю подтверждение UAC Windows…", "Waiting for Windows UAC confirmation…"),
    ("Подтверждение UAC получено · проверяю запуск Tappo и CDP…", "UAC confirmed · checking Tappo and CDP startup…"),
    ("Временная настройка HKLM будет удалена после закрытия Tappo", "The temporary HKLM setting will be removed after Tappo closes"),
    ("Укажи целое число миллисекунд.", "Enter an integer number of milliseconds."),
    ("Автозапуск включён", "Startup enabled"),
    ("Нужно выбрать Wuwa Tappo", "Select Wuwa Tappo"),
    ("Автокликер выключен в выбранном режиме", "Autoclicker is disabled in the selected mode"),
    ("Автосбор отключён в выбранном режиме", "Chest collection is disabled in the selected mode"),
    ("Точка не выбрана · CDP определит чибика автоматически", "No point selected · CDP will detect the pet automatically"),
    ("Точка и интервал не используются · курсор свободен", "Target and interval are not used · cursor stays free"),
    ("Неизвестная ошибка запуска", "Unknown launch error"),
    ("неизвестен", "unknown"),
    ("только что", "just now"),
    ("Войди в оригинальный Tappo и проверь наличие локального профиля Global", "Sign in to the original Tappo and check that the local Global profile exists"),
    ("Остановлено: Wuwa Tappo закрыт", "Stopped: Wuwa Tappo is closed"),
    ("Кликни по области питомца Wuwa Tappo", "Click the Wuwa Tappo pet area"),
    ("Esc — отмена выбора", "Esc — cancel selection"),
    ("Сначала останови работу", "Stop the current task first"),
    ("Горячую клавишу можно менять после остановки Companion.", "The hotkey can be changed after Companion stops."),
    ("Выбор горячей клавиши", "Choose hotkey"),
    ("Нажми нужную клавишу или комбинацию", "Press a key or key combination"),
    ("Ожидаю нажатие…", "Waiting for a key press…"),
    ("Можно использовать Ctrl, Alt или Shift. Esc — отмена.", "You can use Ctrl, Alt, or Shift. Esc — cancel."),
    ("Теперь нажми основную клавишу…", "Now press the main key…"),
    ("Только Windows", "Windows only"),
    ("AFK-фарм доступен в Windows 10/11.", "AFK farming is available on Windows 10/11."),
    ("Горячая клавиша занята", "Hotkey is already in use"),
    ("Предыдущий обработчик горячей клавиши ещё не завершился.", "The previous hotkey handler has not finished yet."),
    ("Сначала запусти оригинальный Wuwa Tappo.", "Start the original Wuwa Tappo first."),
    ("Нет подключения к Tappo", "No connection to Tappo"),
    ("Нужен способ клика", "A click method is required"),
    ("Некорректный интервал", "Invalid interval"),
    ("Автокликер выключен", "Autoclicker is disabled"),
    ("Автокликер работает · курсор используется для кликов", "Autoclicker running · cursor is being used for clicks"),
    ("Автосбор включён · проверяю готовность сундуков", "Chest collection enabled · checking chest readiness"),
    ("АВТОФАРМ + АВТОКЛИКЕР РАБОТАЮТ", "AUTOFARM + AUTOCLICKER RUNNING"),
    ("Только автофарм · курсор свободен", "Autofarm only · cursor is free"),
    ("Автосбор включён · клики не генерируются", "Chest collection enabled · no clicks are generated"),
    ("АВТОФАРМ РАБОТАЕТ · КУРСОР СВОБОДЕН", "AUTOFARM RUNNING · CURSOR FREE"),
    ("Только автокликер · сбор сундуков отключён", "Autoclicker only · chest collection disabled"),
    ("Автосбор сундуков отключён в этом режиме", "Chest collection is disabled in this mode"),
    ("АВТОКЛИКЕР РАБОТАЕТ", "AUTOCLICKER RUNNING"),
    ("Автосбор приостановлен · войди в оригинальный Wuwa Tappo", "Chest collection paused · sign in to the original Wuwa Tappo"),
    ("Tappo не подтвердил открытие за отведённое время", "Tappo did not confirm the chest opening in time"),
    ("подтверждение не получено", "no confirmation received"),
    ("Готовый сундук · Tappo пока не отдал баланс кликов", "Chest is ready · Tappo has not provided the click balance yet"),
    ("Автосбор приостановлен · Tappo просит войти в аккаунт", "Chest collection paused · Tappo requests sign-in"),
    ("Автосбор ждёт, пока Tappo покажет баланс кликов", "Chest collection is waiting for Tappo to show the click balance"),
    ("неизвестный ответ Tappo", "unknown Tappo response"),
    ("Сбор сундуков приостановлен · Tappo не подтвердил открытие после 5 попыток", "Chest collection paused · Tappo did not confirm the opening after 5 attempts"),
    ("Автофарм ждёт баланс 1 000 · автокликер выключен", "Autofarm is waiting for a balance of 1,000 · autoclicker disabled"),
    ("Фарм кликов работает · коплю 1 000 для следующего сундука", "Click farming is running · saving 1,000 for the next chest"),
    ("Автофарм работает · ожидаю готовности сундуков · курсор свободен", "Autofarm running · waiting for chests to become ready · cursor is free"),
    ("Автофарм и автокликер работают · ожидаю готовности сундуков", "Autofarm and autoclicker running · waiting for chests to become ready"),
    ("Автосбор сундуков остановлен", "Chest collection stopped"),
    ("нижний сундук", "lower chest"),
    ("верхний сундук", "upper chest"),
    ("Пауза · оригинальный Wuwa Tappo не запущен", "Paused · the original Wuwa Tappo is not running"),
    ("Автокликер работает · проверяю, засчитывает ли Tappo физические клики", "Autoclicker running · checking whether Tappo counts physical clicks"),
    ("Автокликер работает через CDP · положение чибика обновляется автоматически", "Autoclicker running through CDP · pet position updates automatically"),
    ("Резервная экранная точка не выбрана.", "Backup screen point is not selected."),
    ("Tappo не засчитал физические клики · автоматически включаю CDP", "Tappo did not count physical clicks · enabling CDP automatically"),
    ("Tappo ещё не готов к CDP-кликам", "Tappo is not ready for CDP clicks yet"),
    ("Автокликер перешёл на CDP · курсор не перемещается · чибик отслеживается", "Autoclicker switched to CDP · cursor does not move · pet tracking is active"),
    ("CDP-резерв ждёт восстановления связи", "CDP backup is waiting for the connection to recover"),
    ("Ошибка AFK-фарма", "AFK farming error"),
    ("Работа Companion остановлена", "Companion stopped"),
    ("Автосбор отключён в последнем режиме", "Chest collection was disabled in the last mode"),
    ("Готов к открытию", "Ready to open"),
    ("Готово · проверь Tappo", "Ready · check Tappo"),
    ("Ожидание таймера Tappo", "Waiting for Tappo timer"),
    ("Ожидание обнаружения", "Waiting for detection"),
    ("таймер сундука обновлён", "chest timer refreshed"),
    ("Tappo подтвердил расход кликов", "Tappo confirmed the click cost"),
]))

_EXTRA_DYNAMIC_PATTERNS = (
    (re.compile(r"^CDP подключён · порт (\d+) · требуется вход в Tappo$"),
     lambda match: f"CDP connected · port {match.group(1)} · sign in to Tappo"),
)


def translate_text(value: object, language: str = "ru") -> str:
    text = str(value if value is not None else "")
    if str(language).casefold() not in {"en", "english"}:
        return text
    translated = _TRANSLATIONS_EN.get(text)
    if translated is not None:
        return translated
    for pattern, replacement in _DYNAMIC_PATTERNS + _EXTRA_DYNAMIC_PATTERNS:
        match = pattern.fullmatch(text)
        if match:
            return replacement(match)
    translated = text
    fragments = (
        ("Автосбор сундуков", "Chest collection"),
        ("Автосбор", "Chest collection"),
        ("Автофарм", "Autofarm"),
        ("Автокликер", "Autoclicker"),
        ("нижний сундук", "lower chest"),
        ("верхний сундук", "upper chest"),
        ("ожидание готовности", "waiting until ready"),
        ("ожидаю готовности", "waiting until ready"),
        ("ожидаю подключения", "waiting for connection"),
        ("Связь восстановлена", "Connection restored"),
        ("повторная попытка", "retry"),
        ("попытка", "attempt"),
        ("Ошибка подключения", "Connection error"),
        ("ошибка связи", "connection error"),
        ("не удалось", "could not"),
        ("не запущен", "not running"),
        ("запущен", "running"),
        ("ожидаю", "waiting"),
        ("ожидание", "waiting"),
        ("подтвердил", "confirmed"),
        ("подтверждение", "confirmation"),
        ("приостановлен", "paused"),
        ("остановлен", "stopped"),
        ("готов", "ready"),
        ("баланс", "balance"),
        ("клики", "clicks"),
        ("курсор свободен", "cursor is free"),
        ("курсора", "cursor"),
        ("таймер", "timer"),
        ("Tappo просит войти в аккаунт", "Tappo requests sign-in"),
        ("в оригинальный Wuwa Tappo", "to the original Wuwa Tappo"),
        ("в Companion", "in Companion"),
        ("Tappo", "Tappo"),
    )
    for source, target in fragments:
        translated = translated.replace(source, target)
    return translated


_TRANSLATIONS_EN.update(dict([
    ("Автопроверка при запуске", "Automatic check on startup"),
    ("Автосбор сундуков не запущен", "Chest collection is not running"),
    ("AFK-фарм остановлен", "AFK farming stopped"),
    ("Проверяю Wuwa Tappo…", "Checking Wuwa Tappo…"),
    ("Войдите в WuwaTappo", "Sign in to WuwaTappo"),
    ("Точка не выбрана", "No target selected"),
    ("Автокликер набирает клики, автофарм параллельно собирает сундуки. Курсор занят кликами.", "The autoclicker accumulates clicks while autofarm collects chests. The cursor is used for clicks."),
    ("Обе функции работают параллельно. Курсор занят автокликером.", "Both features run in parallel. The cursor is used by the autoclicker."),
    ("Только сбор готовых сундуков. Companion не двигает мышь и не генерирует клики — можно работать за компьютером.", "Collect ready chests only. Companion does not move the mouse or generate clicks, so you can keep using your PC."),
    ("Только накопление кликов. Автоматическое открытие сундуков отключено; физический способ может занимать курсор.", "Accumulate clicks only. Automatic chest opening is disabled; physical clicking may use the cursor."),
    ("ЗАПУСТИТЬ ТОЛЬКО АВТОКЛИКЕР", "START AUTOCLICKER ONLY"),
    ("ЗАПУСТИТЬ ТОЛЬКО АВТОФАРМ", "START AUTOFARM ONLY"),
    ("Оригинальный Wuwa Tappo запущен", "Original Wuwa Tappo started"),
    ("Автосбор сундуков не запущен", "Chest collection is not running"),
    ("Путь к WuwaTappo.exe не сохранён или недействителен; открываю диалог выбора", "The WuwaTappo.exe path is missing or invalid; opening the file picker"),
    ("Автозагрузка Windows доступна только в Windows.", "Windows startup is only available on Windows."),
    ("Запуск Wuwa Tappo уже выполняется · повторный запуск не нужен", "Wuwa Tappo is already starting · no second launch is needed"),
    ("Запуск отменён · Wuwa Tappo не запускался", "Launch cancelled · Wuwa Tappo was not started"),
    ("Закрой Tappo и запусти здесь", "Close Tappo and launch it here"),
    ("Не найден выбранный файл WuwaTappo.exe", "The selected WuwaTappo.exe file could not be found"),
    ("Точка не выбрана", "No target selected"),
    ("Ожидаю закрытия уже запущенного Wuwa Tappo…", "Waiting for the already running Wuwa Tappo to close…"),
    ("Сначала полностью закрой Wuwa Tappo и дождись завершения запуска в Companion.", "Close Wuwa Tappo completely first and wait for the Companion launch process to finish."),
    ("Проверь журнал запуска и путь к локальной папке Companion.", "Check the launch log and the local Companion folder path."),
    ("Установлена версия: {VERSION}", "Installed version: {VERSION}"),
    ("Отправлено Companion: 0", "Sent by Companion: 0"),
]))

_TRANSLATIONS_EN.update(dict([
    ("Да", "Yes"),
    ("Нет", "No"),
    ("ОК", "OK"),
    # Prefer complete, natural translations for Companion/Tappo status labels.
    ("Подключение к оригинальному Tappo", "Original Tappo connection"),
    ("Запустите Tappo через Companion", "Launch Tappo from Companion"),
    ("Tappo уже запущен через Companion", "Tappo has already been launched by Companion"),
    ("Wuwa Tappo запущен через Companion", "Wuwa Tappo was launched by Companion"),
]))

class LocalizedStringVar(StringVar):
    """StringVar that keeps the source text and updates its display on locale changes."""
    def __init__(self, master=None, value="", translator: Callable[[object], str] | None = None):
        self._source_text = str(value if value is not None else "")
        self._translator = translator or (lambda item: str(item))
        super().__init__(master=master, value=self._translator(self._source_text))

    def set(self, value):
        self._source_text = str(value if value is not None else "")
        super().set(self._translator(self._source_text))

    def retranslate(self):
        super().set(self._translator(self._source_text))
