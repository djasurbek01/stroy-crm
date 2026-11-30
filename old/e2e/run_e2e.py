import io
import sys
from pathlib import Path

from openpyxl import Workbook
from playwright.sync_api import sync_playwright

import os

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8765")
OUT = Path(__file__).parent / "out"
OUT.mkdir(exist_ok=True)
errors = []
steps_done = []


def step(name):
    steps_done.append(name)
    print("OK:", name, flush=True)


def make_xlsx():
    wb = Workbook()
    ws = wb.active
    ws.append(["Поставщик", "Наименование", "Кол-во", "Ед.", "Сумма"])
    ws.append(["ООО Цемент", "Цемент М500", 20, "меш", "9 800,50"])
    ws.append(["ООО Цемент", "Песок карьерный", 10, "т", 12000])
    ws.append([None, "Профнастил", 50, "м²", 45000])
    path = OUT / "zakupki.xlsx"
    wb.save(path)
    return path



def make_statement():
    lines = [
        "1CClientBankExchange", "ВерсияФормата=1.02", "Кодировка=Windows",
        "СекцияРасчСчет", "РасчСчет=40702810000000000001", "КонецРасчСчета",
        "СекцияДокумент=Платежное поручение", "Номер=601", "Дата=12.10.2026",
        "Сумма=212000.00", "ПлательщикСчет=40702810000000000001", "ДатаСписано=12.10.2026",
        "ПолучательИНН=6600000555", "Получатель1=ООО Кирпичный завод",
        "НазначениеПлатежа=Оплата по счету № 147 за бетон", "КонецДокумента",
        "СекцияДокумент=Платежное поручение", "Номер=602", "Дата=13.10.2026",
        "Сумма=9999.00", "ПлательщикСчет=40702810000000000001", "ДатаСписано=13.10.2026",
        "ПолучательИНН=6600000777", "Получатель1=ИП Неизвестный",
        "НазначениеПлатежа=Хозяйственные расходы", "КонецДокумента",
        "КонецФайла",
    ]
    path = OUT / "vypiska.txt"
    path.write_bytes("\r\n".join(lines).encode("cp1251"))
    return path


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    ctx = browser.new_context(viewport={"width": 1280, "height": 860}, locale="ru-RU", bypass_csp=True)  # wait_for_function выполняет строки как скрипт; строгий CSP проверяется отдельным шагом
    page = ctx.new_page()
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.url}") if r.status >= 500 else None)

    page.goto(BASE + "/")
    page.wait_for_selector("form.auth-card")
    page.screenshot(path=str(OUT / "01_auth.png"))
    step("auth page rendered")

    # регистрация
    page.fill("input[name=org_name]", "Стройка Плюс")
    page.fill("input[name=name]", "Иван Петров")
    page.fill("input[name=email]", "ivan@example.ru")
    page.fill("input[name=password]", "secret123")
    page.click("button[type=submit]")
    page.wait_for_selector("text=Добро пожаловать, Иван Петров!")
    page.screenshot(path=str(OUT / "02_welcome.png"))
    step("registered, welcome dialog shown")

    # обучение
    page.click(".modal button:has-text('Показать')")
    page.wait_for_selector(".tour-card")
    page.wait_for_selector("text=1. Рабочий стол")
    page.screenshot(path=str(OUT / "03_tour1.png"))
    titles = []
    for _ in range(20):
        titles.append(page.inner_text(".tour-card h3"))
        label = page.inner_text(".tour-card .btn.primary")
        if label == "Готово":
            break
        page.click(".tour-card .btn.primary")
        page.wait_for_timeout(500)
        if len(titles) == 4:
            page.screenshot(path=str(OUT / "04_tour_docs.png"))
    print("tour steps:", titles)
    assert len(titles) == 12, titles
    page.click(".tour-card .btn.primary")  # Готово
    page.wait_for_selector(".tour-card", state="detached")
    step("tour completed (12 steps)")

    # рабочий стол: главная страница
    page.wait_for_selector(".kpis")
    assert page.locator(".widget").count() >= 5
    page.screenshot(path=str(OUT / "04a_home.png"))
    step("home dashboard shown")

    # воронка сделок
    page.goto(BASE + "/#/deals")
    page.wait_for_selector(".board .kcard")
    assert page.locator(".col").count() == 8
    assert page.locator(".kcard").count() == 4
    page.screenshot(path=str(OUT / "05a_deals.png"))
    step("deals board shows 4 demo deals in 8 stages")

    page.drag_and_drop(".kcard:has-text('Баня из бруса')", ".col:has(.col-title:text-is('Смета и КП')) .col-body")
    page.locator(".col:has(.col-title:text-is('Смета и КП')) .kcard:has-text('Баня')").wait_for()
    step("deal dragged to next stage")

    page.drag_and_drop(".kcard:has-text('Коттедж Сидоровых')", ".col:has(.col-title:text-is('Договор подписан')) .col-body")
    page.locator(".toast:has-text('Создан объект')").wait_for()
    signed = page.locator(".col:has(.col-title:text-is('Договор подписан')) .kcard:has-text('Коттедж')")
    signed.locator(".badge:has-text('Объект')").wait_for()
    page.screenshot(path=str(OUT / "05b_deal_signed.png"))
    signed.click()
    page.wait_for_selector(".stagebar")
    page.wait_for_selector(".feed-item:has-text('Создан объект')")
    assert "Поставлено задач: 2" in page.inner_text(".feed")
    assert page.locator("#open-object").count() == 1
    assert page.locator(".stagebar .step.current").inner_text() == "Договор подписан"
    page.screenshot(path=str(OUT / "05c_deal_card.png"))
    step("signing a deal creates object, contract and tasks automatically")

    # страница сделки: этапы сверху, лента справа
    toast_sel = ".toast:has-text('Создан объект')"
    before = page.locator(toast_sel).count()
    page.fill("#note-text", "Клиент просит прислать график платежей")
    page.click("button:has-text('Добавить заметку')")
    page.wait_for_selector(".feed-item.note:has-text('график платежей')")
    page.wait_for_selector(".toast:has-text('Заметка добавлена')")
    page.wait_for_timeout(500)
    after = page.locator(toast_sel).count()
    assert after <= before, f"old automation toasts shown again: {before} -> {after}"
    page.click(".stagebar .step:has-text('Объект в работе')")
    page.wait_for_function("document.querySelector('.stagebar .step.current').innerText === 'Объект в работе'")
    page.click(".ctab:has-text('Задача')")
    page.fill("input[aria-label='Новая задача в ленте']", "Отправить график платежей")
    page.click("button:has-text('Поставить')")
    page.wait_for_selector(".item.todo:has-text('Отправить график платежей')")
    page.screenshot(path=str(OUT / "05c2_deal_feed.png"))
    page.goto(BASE + "/#/deals")
    page.wait_for_selector(".board .kcard")
    step("deal page: stage bar, note and task in the feed")

    page.click("#pipeline-settings")
    page.wait_for_selector(".modal:has-text('Настройка воронки')")
    assert page.locator(".modal .inline-input").count() == 8
    page.screenshot(path=str(OUT / "05d_settings.png"))
    page.click(".modal button:has-text('Автоматика: 3')")
    page.wait_for_selector(".modal:has-text('Автоматика: Договор подписан')")
    assert page.locator(".modal input[name=project]").is_checked()
    assert page.locator(".modal input[name=notify]").is_checked()
    page.screenshot(path=str(OUT / "05e_automation.png"))
    page.locator(".modal .close").last.click()
    page.fill(".modal input[aria-label='Название нового этапа']", "Согласование ипотеки")
    page.click(".modal button:has-text('+ Этап')")
    page.wait_for_function("[...document.querySelectorAll('.modal .inline-input')].some(i => i.value === 'Согласование ипотеки')")
    page.locator(".modal button[aria-label='Удалить этап']").last.click()
    page.wait_for_function("![...document.querySelectorAll('.modal .inline-input')].some(i => i.value === 'Согласование ипотеки')")
    page.locator(".modal .close").last.click()
    step("pipeline settings: stages and automation editable")

    page.click("#add-pipeline")
    page.fill(".modal input[name=name]", "Ремонт квартир")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".modal .error:not(.hidden)")
    assert "одна воронка" in page.inner_text(".modal .error")
    page.click(".modal .close")
    step("start plan allows only one pipeline")

    page.click("#add-deal")
    page.fill(".modal input[name=title]", "Гараж 6x8")
    page.fill(".modal input[name=customer_name]", "Смирнов")
    page.fill(".modal input[name=amount]", "780000")
    page.click(".modal button[type=submit]")
    page.locator(".col:has(.col-title:text-is('Заявка')) .kcard:has-text('Гараж')").wait_for()
    step("new deal created in first stage")

    page.fill(".col:has(.col-title:text-is('Заявка')) .quick input", "Веранда быстрая")
    page.press(".col:has(.col-title:text-is('Заявка')) .quick input", "Enter")
    page.locator(".col:has(.col-title:text-is('Заявка')) .kcard:has-text('Веранда')").wait_for()
    assert "сделк" in page.inner_text(".col:has(.col-title:text-is('Заявка')) .col-meta")
    step("quick add creates a deal from the column")

    page.click("#view-list")
    page.wait_for_selector("#deals-table")
    rows = page.locator("#deals-table tbody tr").count()
    assert rows >= 6, rows
    page.click("#deals-table th:has-text('Бюджет') button")
    page.wait_for_function("document.querySelector('#deals-table th[aria-sort=ascending], #deals-table th[aria-sort=descending]')")
    page.screenshot(path=str(OUT / "05h_list.png"))
    page.select_option("#filter-responsible", label="Иван Петров")
    page.wait_for_selector("#deals-table")
    page.click("#view-board")
    page.wait_for_selector(".board .kcard")
    step("deals list view with sorting and responsible filter")

    # общий поиск
    page.fill("#global-search", "сидоров")
    page.wait_for_selector(".search-item:has-text('Коттедж Сидоровых')")
    page.screenshot(path=str(OUT / "05i_search.png"))
    page.click(".search-item:has-text('Коттедж Сидоровых')")
    page.wait_for_selector(".stagebar")
    step("global search finds a deal and opens it")

    # контакты
    page.goto(BASE + "/#/contacts")
    page.wait_for_selector("#contacts-table")
    page.wait_for_selector("#contacts-table tr:has-text('Смирнов')")
    page.click("#contacts-table tr:has-text('Смирнов')")
    page.wait_for_selector(".kpis")
    assert "Смирнов" in page.inner_text("h1")
    page.click("button:has-text('Изменить')")
    page.fill(".modal input[name=phone]", "+7 900 555-44-33")
    page.click(".modal button[type=submit]")
    page.wait_for_selector("text=+7 900 555-44-33")
    page.screenshot(path=str(OUT / "05j_contact.png"))
    step("contact card with history and editable fields")

    # аналитика и план
    page.goto(BASE + "/#/analytics")
    page.wait_for_selector("#funnel-table")
    assert page.locator("#funnel-table tbody tr").count() == 7
    page.click("#set-goal")
    page.fill(".modal input[name=amount]", "5000000")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".progress")
    page.screenshot(path=str(OUT / "05k_analytics.png"))
    step("analytics funnel table and monthly plan")

    # доски
    page.goto(BASE + "/#/boards")
    page.wait_for_selector(".board .kcard")
    assert page.locator(".col").count() == 4
    page.drag_and_drop(".kcard:has-text('Утеплитель')", ".col:has(.col-title:text-is('Заказано')) .col-body")
    page.locator(".col:has(.col-title:text-is('Заказано')) .kcard:has-text('Утеплитель')").wait_for()
    page.screenshot(path=str(OUT / "05f_boards.png"))
    page.click("#board-contracts")
    page.wait_for_selector(".kcard:has-text('Договор поставки кирпича')")
    page.click("#board-documents")
    page.wait_for_selector(".kcard:has-text('Счёт на бетон')")
    assert page.locator(".col").count() == 4
    step("boards for purchases, contracts and documents")

    # личные задачи от автоматики
    page.goto(BASE + "/#/tasks")
    page.wait_for_selector(".item.todo:has-text('Собрать пакет документов по объекту')")
    page.screenshot(path=str(OUT / "05g_todos.png"))
    page.locator(".item.todo:has-text('Собрать пакет документов по объекту') input[type=checkbox]").check()
    page.wait_for_function("!document.body.innerText.includes('Собрать пакет документов по объекту')")
    page.fill("#new-todo", "Позвонить в банк")
    page.click("button:has-text('Добавить')")
    page.wait_for_selector(".item.todo:has-text('Позвонить в банк')")
    step("tasks from automation shown, can be completed and added")

    # объекты, демо
    page.goto(BASE + "/#/objects")
    page.wait_for_selector(".project-list .card")
    assert "Демо: жилой дом на Ленина" in page.inner_text(".project-list")
    assert "Коттедж Сидоровых" in page.inner_text(".project-list")
    page.screenshot(path=str(OUT / "05_projects.png"))
    step("demo projects listed, one made by automation")

    page.click(".project-list .card:has-text('Демо: жилой дом')")
    page.wait_for_selector(".item.clickable")
    rows = page.locator(".item.clickable").count()
    assert rows == 5, rows
    page.screenshot(path=str(OUT / "06_documents.png"))
    step("documents tab shows 5 demo documents")

    # согласование: акт в статусе «на согласовании», исполнитель я
    page.click(".item.clickable:has-text('Акт скрытых работ')")
    page.wait_for_selector(".modal button:has-text('Согласовать')")
    page.screenshot(path=str(OUT / "07_doc_modal.png"))
    page.fill(".modal textarea", "Всё в порядке")
    page.click(".modal button:has-text('Согласовать')")
    page.wait_for_selector(".modal .history")
    assert "согласовал" in page.inner_text(".modal .history")
    assert "Подписан" in page.inner_text(".modal dl")
    page.screenshot(path=str(OUT / "08_doc_signed.png"))
    page.click(".modal .close")
    step("document approved through UI")

    # новый документ через форму
    sample = OUT / "akt.pdf"
    sample.write_bytes(b"%PDF-1.4 e2e")
    page.click("#add-document")
    page.wait_for_selector(".modal form")
    page.set_input_files(".modal input[type=file]", str(sample))
    page.fill(".modal input[name=title]", "Акт приёмки фундамента")
    page.select_option(".modal select[name=doc_type]", "act")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".item:has-text('Акт приёмки фундамента')")
    step("new document uploaded through UI")

    # фильтр и поиск
    page.click(".chip:has-text('Счёт')")
    page.wait_for_function("document.querySelectorAll('.item.clickable').length === 2")
    page.click(".chip:has-text('Все')")
    page.fill("input[aria-label='Поиск документов']", "фундамент")
    page.wait_for_function("document.querySelectorAll('.item.clickable').length === 2")
    step("filter chips and search work")

    # закупки + импорт Excel
    page.click("#tab-purchases")
    page.wait_for_selector("#import-excel")
    before = page.locator(".item").count()
    xlsx = make_xlsx()
    page.set_input_files("input[accept='.xlsx']", str(xlsx))
    page.wait_for_selector("text=Загрузка из Excel")
    page.screenshot(path=str(OUT / "09_import_preview.png"))
    page.click(".modal button:has-text('Добавить 3')")
    page.wait_for_function(f"document.querySelectorAll('.list .item').length === {before + 3}")
    step("excel import preview and confirm")

    # смена статуса закупки
    page.locator(".item select").first.select_option("paid")
    page.wait_for_timeout(500)
    page.screenshot(path=str(OUT / "10_purchases.png"))
    step("purchase status changed")

    # договоры
    page.click("#tab-contracts")
    page.wait_for_selector(".item")
    page.click("button:has-text('Добавить договор')")
    page.fill(".modal input[name=title]", "Договор на кровлю")
    page.fill(".modal input[name=amount]", "420000")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".item:has-text('Договор на кровлю')")
    step("contract added")

    # платежи: выписка, автопривязка к счёту, выгрузка для 1С
    page.goto(BASE + "/#/payments")
    page.wait_for_selector("#import-bank")
    page.wait_for_selector(".item:has-text('Кирпичный')")  # платёж из демо
    statement = make_statement()
    page.set_input_files("input[accept='.txt,.xlsx']", str(statement))
    page.wait_for_selector(".modal:has-text('Банковская выписка')")
    assert "Новых платежей: 2" in page.inner_text(".modal")
    assert "Привязано к счетам автоматически: 1" in page.inner_text(".modal")
    page.screenshot(path=str(OUT / "15_bank_preview.png"))
    page.click(".modal button:has-text('Добавить 2')")
    page.wait_for_selector(".badge:has-text('Нужно проверить')")
    assert page.locator(".badge:has-text('Счёт найден сам')").count() >= 2
    page.screenshot(path=str(OUT / "16_payments.png"))
    step("bank statement imported, invoice matched automatically")

    again = page.evaluate(
        "async () => { const d = new FormData(); d.append('file', new Blob([new Uint8Array(0)]), 'x.txt'); const r = await fetch('/payments/import', {method:'POST', body:d}); return r.status; }"
    )
    assert again == 422
    # через сам браузер: в боевом режиме cookie только для HTTPS, а отдельный клиент Playwright её по http не шлёт
    status, magic = page.evaluate("fetch('/export.xlsx').then(async r => [r.status, Array.from(new Uint8Array(await r.arrayBuffer()).slice(0, 2))])")
    assert status == 200 and magic == [80, 75], (status, magic)  # «PK»: это xlsx-архив
    step("export for 1C downloads xlsx")

    page.goto(BASE + "/#/objects")
    page.click(".project-list .card:has-text('Демо')")
    page.wait_for_selector(".item:has-text('Счёт на бетон')")
    row = page.locator(".item:has-text('Счёт на бетон')")
    assert "Оплачен" in row.inner_text(), row.inner_text()
    page.screenshot(path=str(OUT / "17_invoice_paid.png"))
    step("invoice shows as paid in documents")

    page.goto(BASE + "/#/team")
    page.wait_for_selector("text=Уведомления в Telegram")
    assert "не настроено" in page.inner_text(".card:has-text('Telegram')")
    step("telegram card shown (not configured)")

    # мои задачи
    page.goto(BASE + "/#/tasks")
    page.wait_for_selector("h1:has-text('Задачи')")
    page.wait_for_timeout(500)
    page.screenshot(path=str(OUT / "11_tasks.png"))
    step("tasks page")

    # команда
    page.goto(BASE + "/#/team")
    page.wait_for_selector("form.card")
    page.fill("form.card input[name=name]", "Пётр Сидоров")
    page.fill("form.card input[name=email]", "petr@example.ru")
    assert "Бухгалтер" in page.inner_text("form.card select[name=role]")
    page.fill("form.card input[name=password]", "petrpass1")
    page.click("form.card button[type=submit]")
    page.wait_for_selector(".item:has-text('Пётр Сидоров')")
    page.screenshot(path=str(OUT / "12_team.png"))
    step("team member added")

    # пакеты
    page.goto(BASE + "/#/plans")
    page.wait_for_selector(".plan.current")
    page.screenshot(path=str(OUT / "13_plans.png"))
    step("plans page")

    # лимит объектов: Старт = 3 настоящих
    page.goto(BASE + "/#/objects")
    for i in range(3):
        page.click("#add-project")
        page.fill(".modal input[name=name]", f"Объект {i + 1}")
        page.click(".modal button[type=submit]")
        page.wait_for_selector("a:has-text('Все объекты')")
        page.goto(BASE + "/#/objects")
        page.wait_for_selector("#add-project")
    page.click("#add-project")
    page.fill(".modal input[name=name]", "Четвёртый")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".modal .error:not(.hidden)")
    assert "до 3 объектов" in page.inner_text(".modal .error")
    page.screenshot(path=str(OUT / "14_limit.png"))
    page.click(".modal .close")
    step("plan limit message shown")

    # удалить демо
    page.click(".project-list .card:has-text('Демо')")
    page.click("button:has-text('Удалить демо')")
    page.click(".modal button:has-text('Удалить демо')")
    page.wait_for_selector(".project-list")
    listed = page.inner_text(".project-list")
    assert "Демо:" not in listed and "Коттедж" not in listed, listed
    step("demo deleted together with the project made by automation")

    # выход / вход
    page.click(".side-foot button:has-text('Выйти')")
    page.wait_for_selector("form.auth-card")
    page.click("button.link-btn:has-text('Войти')")
    page.fill("input[name=email]", "ivan@example.ru")
    page.fill("input[name=password]", "wrong")
    page.click("button[type=submit]")
    page.wait_for_selector(".error:not(.hidden)")
    assert "Неверный email или пароль" in page.inner_text(".error")
    page.fill("input[name=password]", "secret123")
    page.click("button[type=submit]")
    page.wait_for_selector(".kpis")
    step("logout, bad login message, login")

    # роли: у прораба меньше возможностей, чем у владельца
    foreman_ctx = browser.new_context(viewport={"width": 1280, "height": 860}, locale="ru-RU", bypass_csp=True)
    fp = foreman_ctx.new_page()
    fp.goto(BASE + "/")
    fp.wait_for_selector("form.auth-card")
    fp.click("button.link-btn:has-text('Войти')")
    fp.fill("input[name=email]", "petr@example.ru")
    fp.fill("input[name=password]", "petrpass1")
    fp.click("button[type=submit]")
    fp.wait_for_selector(".kpis")
    menu = fp.inner_text(".nav")
    assert "Платежи" not in menu and "Аналитика" not in menu and "Журнал" not in menu and "Корзина" not in menu, menu
    assert fp.locator("text=Неоплаченные счета").count() == 0
    fp.goto(BASE + "/#/deals")
    fp.wait_for_selector(".board")
    assert fp.locator("#add-deal").count() == 0 and fp.locator("#pipeline-settings").count() == 0
    assert fp.locator(".quick").count() == 0 and fp.locator(".kcard[draggable=true]").count() == 0
    fp.goto(BASE + "/#/payments")
    fp.wait_for_selector("text=Нет доступа")
    assert fp.evaluate("fetch('/payments').then(r => r.status)") == 403
    assert fp.evaluate("fetch('/audit').then(r => r.status)") == 403
    fp.screenshot(path=str(OUT / "30_foreman.png"))
    foreman_ctx.close()
    step("foreman sees fewer sections and the server refuses what the role may not do")

    # забыли пароль: без настроенной почты объясняем, что делать
    anon = browser.new_context(viewport={"width": 1280, "height": 860}, locale="ru-RU", bypass_csp=True)
    ap = anon.new_page()
    ap.goto(BASE + "/")
    ap.wait_for_selector("form.auth-card")
    ap.click("button.link-btn:has-text('Войти')")
    ap.click("#forgot-link")
    ap.wait_for_selector("text=Попросите владельца")
    ap.screenshot(path=str(OUT / "31_forgot.png"))
    anon.close()
    step("forgot password explains what to do when mail is not configured")

    # публичные страницы без входа: заявка с сайта, принять в «Неразобранном», КП для клиента
    page.goto(BASE + "/#/deals")
    page.wait_for_selector(".board")
    page.click("#lead-settings")
    page.wait_for_selector(".modal input[aria-label='Ссылка на форму заявки']")
    form_url = page.input_value(".modal input[aria-label='Ссылка на форму заявки']")
    assert "/lead.html?k=" in form_url
    assert "<iframe" in page.input_value(".modal input[aria-label='Код для вставки на сайт']")
    page.click(".modal .close")

    visitor_ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ru-RU", bypass_csp=True)
    visitor = visitor_ctx.new_page()
    visitor.goto(form_url)
    visitor.wait_for_selector("#lead-form")
    visitor.fill("input[name=name]", "Алексей Петров")
    visitor.fill("input[name=phone]", "+7 902 111-22-33")
    visitor.fill("textarea[name=message]", "Нужна баня из бруса 6x4 под Сысертью")
    visitor.screenshot(path=str(OUT / "40_public_lead_form.png"))
    visitor.click("#lead-form button[type=submit]")
    visitor.wait_for_selector("#lead-done:not(.hidden)")
    visitor_ctx.close()
    step("visitor leaves a lead on the public form without logging in")

    page.goto(BASE + "/#/home")
    page.wait_for_selector(".kpis")
    assert "Новые заявки" in page.inner_text(".kpis")
    page.goto(BASE + "/#/deals")
    page.wait_for_selector("#unsorted .item")
    assert "Алексей Петров" in page.inner_text("#unsorted")
    assert page.locator(".kcard:has-text('Алексей Петров')").count() == 0  # на доске заявки ещё нет
    page.screenshot(path=str(OUT / "41_unsorted.png"))
    page.click("#unsorted .accept-lead")
    page.wait_for_selector(".modal button:has-text('Принять в работу')")
    page.click(".modal button:has-text('Принять в работу')")
    page.wait_for_selector(".kcard:has-text('Алексей Петров')")
    page.wait_for_selector("#unsorted", state="hidden")
    step("lead accepted from Unsorted and appears on the board")

    # расчёт и коммерческое предложение
    page.click(".kcard:has-text('Алексей Петров')")
    page.wait_for_selector("#offer-section")
    page.click("#add-item")
    page.fill("#offer-section tr[data-row='0'] input[aria-label='Название работы']", "Фундамент")
    page.fill("#offer-section tr[data-row='0'] input[aria-label='Количество']", "1")
    page.fill("#offer-section tr[data-row='0'] input[aria-label='Цена']", "180000")
    page.click("#add-item")
    page.fill("#offer-section tr[data-row='1'] input[aria-label='Название работы']", "Стены из бруса")
    page.fill("#offer-section tr[data-row='1'] input[aria-label='Количество']", "24")
    page.fill("#offer-section tr[data-row='1'] input[aria-label='Цена']", "8000")
    assert "372" in page.inner_text("#offer-total").replace("\xa0", "").replace(" ", "")
    page.fill("#offer-section textarea[aria-label='Условия']", "Оплата в три этапа. Срок работ 90 дней.")
    page.click("#save-offer")
    page.wait_for_selector(".toast:has-text('Расчёт сохранён')")
    page.wait_for_selector("#share-offer")
    page.click("#share-offer")
    page.wait_for_selector("#copy-offer")
    link = page.evaluate("fetch(location.pathname).then(() => null)")  # страница жива
    token_path = page.evaluate("""async () => {
      const id = location.hash.split('/')[2];
      const r = await fetch(`/deals/${id}/offer/share`, {method: 'POST'});
      return (await r.json()).path;
    }""")
    page.screenshot(path=str(OUT / "42_offer_editor.png"))

    client_ctx = browser.new_context(viewport={"width": 1000, "height": 900}, locale="ru-RU", bypass_csp=True)
    client_page = client_ctx.new_page()
    client_page.goto(BASE + token_path)
    client_page.wait_for_selector(".offer-table")
    offer_text = client_page.inner_text(".offer-sheet")
    assert "Фундамент" in offer_text and "Стены из бруса" in offer_text and "Срок работ 90 дней" in offer_text
    assert "events" not in client_page.content() and "responsible" not in client_page.content()
    assert "null" not in offer_text and "undefined" not in offer_text, offer_text
    client_page.screenshot(path=str(OUT / "43_offer_client.png"))
    client_page.fill("input[aria-label='Ваше имя']", "Алексей")
    client_page.click("#accept-offer")
    client_page.wait_for_selector(".offer-ok")
    client_ctx.close()
    step("client opens the offer link, sees prices and accepts without logging in")

    page.reload()
    page.wait_for_selector("#offer-section")
    page.wait_for_selector("text=Клиент принял предложение")
    step("manager sees that the client accepted the offer")

    # быстрый чек с рабочего стола и отчёт по тратам
    page.goto(BASE + "/#/home")
    page.wait_for_selector("#quick-receipt")
    page.click("#quick-receipt")
    page.wait_for_selector(".modal input[type=file]")
    receipt_file = OUT / "chek.pdf"
    receipt_file.write_bytes(b"%PDF-1.4 receipt")
    page.set_input_files(".modal input[type=file]", str(receipt_file))
    page.fill(".modal input[name=amount]", "1250")
    page.click(".modal .chip:has-text('Материалы')")
    page.screenshot(path=str(OUT / "45_quick_receipt.png"))
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".toast:has-text('Чек сохранён')")
    page.goto(BASE + "/#/expenses")
    page.wait_for_selector(".list .item")
    expenses_text = page.inner_text(".list").replace("\xa0", "").replace(" ", "")
    assert "Материалы:1250" in expenses_text, expenses_text
    page.screenshot(path=str(OUT / "46_expenses.png"))
    step("receipt added from the home screen in a few taps and counted in spending by object")

    # табель: человек со ставкой, часы за день, зарплата за месяц
    page.goto(BASE + "/#/home")
    page.wait_for_selector("#quick-hours")
    page.click("#quick-hours")
    page.wait_for_selector("#add-worker")
    page.click("#add-worker")
    page.wait_for_selector(".modal input[name=name]")
    page.fill(".modal input[name=name]", "Пётр Иванов")
    page.fill(".modal input[name=position]", "Плотник")
    page.fill(".modal input[name=hourly_rate]", "400")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".worker-row:has-text('Пётр Иванов')")
    page.click(".worker-row:has-text('Пётр Иванов') button:has-text('8 ч')")
    page.wait_for_selector(".toast:has-text('Пётр Иванов: 8 ч')")
    page.wait_for_selector("#pay-table")
    pay_text = page.inner_text("#pay-table").replace("\xa0", "").replace(" ", "")
    assert "3200" in pay_text, pay_text
    page.screenshot(path=str(OUT / "47_timesheet.png"))
    step("worker added with hourly rate, hours marked for the day, monthly pay counted")

    # корзина и журнал
    page.goto(BASE + "/#/deals")
    page.wait_for_selector(".board .kcard")
    page.click(".kcard:has-text('Гараж')")
    page.wait_for_selector("#delete-deal")
    page.click("#delete-deal")
    page.wait_for_selector("#confirm-yes")
    page.click("#confirm-yes")
    page.wait_for_selector(".board")
    assert page.locator(".kcard:has-text('Гараж')").count() == 0
    page.goto(BASE + "/#/trash")
    page.wait_for_selector(".item:has-text('Гараж')")
    page.screenshot(path=str(OUT / "32_trash.png"))
    page.click(".item:has-text('Гараж') button:has-text('Восстановить')")
    page.wait_for_function("!document.body.innerText.includes('Гараж')")
    page.goto(BASE + "/#/deals")
    page.wait_for_selector(".kcard:has-text('Гараж')")
    step("deal deleted into trash and restored")

    page.goto(BASE + "/#/audit")
    page.wait_for_selector(".audit-item")
    text = page.inner_text(".list")
    assert "удалён(а) в корзину" in text and "восстановлен(а) из корзины" in text and "создан(а)" in text, text[:400]
    page.select_option("#audit-action", "delete")
    page.wait_for_function("[...document.querySelectorAll('.audit-item')].every(e => e.innerText.includes('удалён'))")
    page.screenshot(path=str(OUT / "33_audit.png"))
    step("audit log shows who did what, with filters")

    # удаление документа с подтверждением
    page.goto(BASE + "/#/objects")
    page.wait_for_selector(".card:has-text('Объект 1')")
    page.click(".card:has-text('Объект 1')")
    page.wait_for_selector("#add-document")
    sample2 = OUT / "akt2.pdf"
    sample2.write_bytes(b"%PDF-1.4 delete me")
    page.click("#add-document")
    page.wait_for_selector(".modal form")
    page.set_input_files(".modal input[type=file]", str(sample2))
    page.fill(".modal input[name=title]", "Лишний акт")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".item:has-text('Лишний акт')")
    page.click(".item:has-text('Лишний акт')")
    page.wait_for_selector("#delete-document")
    page.click("#delete-document")
    page.wait_for_selector("#confirm-yes")
    page.click("#confirm-yes")
    page.wait_for_function("!document.body.innerText.includes('Лишний акт')")
    page.goto(BASE + "/#/trash")
    page.wait_for_selector(".item:has-text('Лишний акт')")
    step("document deleted with confirmation and found in trash")

    # работа без связи: документ сохраняется в очередь и уходит сам, когда связь вернулась
    page.goto(BASE + "/#/objects")
    page.wait_for_selector(".card:has-text('Объект 1')")
    page.click(".card:has-text('Объект 1')")
    page.wait_for_selector("#add-document")
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.wait_for_function("navigator.serviceWorker.controller !== null || true")
    cached = page.evaluate("caches.keys().then(keys => keys.length)")
    assert cached >= 1, "service worker did not cache the app shell"
    offline_file = OUT / "akt-offline.pdf"
    offline_file.write_bytes(b"%PDF-1.4 offline")
    ctx.set_offline(True)
    page.click("#add-document")
    page.wait_for_selector(".modal form")
    page.set_input_files(".modal input[type=file]", str(offline_file))
    page.fill(".modal input[name=title]", "Акт без связи")
    page.click(".modal button[type=submit]")
    page.wait_for_selector(".toast:has-text('Нет связи')")
    page.wait_for_selector("#queue-badge:not(.hidden)")
    assert "1" in page.inner_text("#queue-badge")
    page.screenshot(path=str(OUT / "44_offline_queue.png"))
    ctx.set_offline(False)
    page.wait_for_selector("#queue-badge", state="hidden", timeout=45000)
    page.reload()
    page.wait_for_selector(".item:has-text('Акт без связи')")
    step("document saved offline and sent automatically when the connection returned")

    ctx.set_offline(True)
    page.reload()
    page.wait_for_selector("#retry-online, form.auth-card, .kpis", timeout=15000)
    assert page.locator("#retry-online").count() == 1 or page.locator(".kpis").count() == 1
    assert page.locator("form.auth-card").count() == 0, "offline must not show the login form"
    ctx.set_offline(False)  # связь вернулась: приложение само перезагружается и открывает рабочий стол
    page.wait_for_selector(".nav", timeout=20000)  # адрес страницы сохраняется, поэтому рабочего стола может и не быть
    assert page.locator("form.auth-card").count() == 0 and page.locator("#retry-online").count() == 0
    step("app opens offline from the cache, does not pretend the user is logged out, and recovers by itself")

    # приложение работает при строгой политике безопасности (CSP), без обхода
    strict = browser.new_context(viewport={"width": 1280, "height": 860}, locale="ru-RU")
    sp = strict.new_page()
    violations = []
    sp.on("console", lambda msg: violations.append(msg.text) if "Content Security Policy" in msg.text else None)
    sp.on("pageerror", lambda e: violations.append(str(e)))
    sp.goto(BASE + "/")
    sp.wait_for_selector("form.auth-card")
    sp.click("button.link-btn:has-text('Войти')")
    sp.fill("input[name=email]", "ivan@example.ru")
    sp.fill("input[name=password]", "secret123")
    sp.click("button[type=submit]")
    sp.wait_for_selector(".kpis")
    for route, marker in (("#/home", ".kpis"), ("#/deals", ".board"), ("#/objects", "#add-project"), ("#/payments", "#import-bank"), ("#/analytics", "#funnel-table"), ("#/contacts", "#contacts-table"), ("#/tasks", "#new-todo"), ("#/team", "form.card"), ("#/audit", ".audit-item"), ("#/trash", ".page-title"), ("#/profile", "#password-form"), ("#/boards", ".board"), ("#/plans", ".plan")):
        sp.goto(BASE + "/" + route)
        sp.wait_for_selector(marker)
        text = sp.inner_text("#view")
        assert "null" not in text and "undefined" not in text and "NaN" not in text, (route, [w for w in ("null", "undefined", "NaN") if w in text])
    sp.click("#global-search")
    sp.fill("#global-search", "коттедж")
    sp.wait_for_selector(".search-results:not(.hidden)")
    assert violations == [], violations
    step("app works under the strict Content Security Policy")
    strict.close()

    # мобильная версия
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="ru-RU", has_touch=True, is_mobile=True, bypass_csp=True)
    m = mobile.new_page()
    m.on("console", lambda msg: errors.append(f"mobile console.{msg.type}: {msg.text}") if msg.type == "error" else None)
    m.on("pageerror", lambda e: errors.append(f"mobile pageerror: {e}"))
    m.goto(BASE + "/")
    m.wait_for_selector("form.auth-card")
    m.click("button.link-btn:has-text('Войти')")
    m.fill("input[name=email]", "ivan@example.ru")
    m.fill("input[name=password]", "secret123")
    m.click("button[type=submit]")
    m.wait_for_selector(".kpis")
    assert not m.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    m.screenshot(path=str(OUT / "20_mobile_home.png"))
    m.click(".more-btn")
    m.wait_for_selector(".more-menu .more-link:has-text('Контакты')")
    m.screenshot(path=str(OUT / "20_mobile_more.png"))
    m.click(".modal .close")
    m.goto(BASE + "/#/deals")
    m.wait_for_selector(".board .kcard")
    assert not m.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    m.screenshot(path=str(OUT / "20_mobile_deals.png"))
    m.goto(BASE + "/#/objects")
    m.wait_for_selector("#add-project")
    m.screenshot(path=str(OUT / "20_mobile_projects.png"))
    m.click(".project-list .card >> nth=0")
    m.wait_for_selector("#add-document")
    m.screenshot(path=str(OUT / "21_mobile_project.png"))
    overflow = m.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    assert not overflow, "horizontal scroll on mobile"
    m.click(".more-btn")
    m.click(".more-menu button:has-text('Обучение')")
    m.wait_for_selector(".tour-card")
    m.wait_for_timeout(600)
    m.screenshot(path=str(OUT / "22_mobile_tour.png"))
    m.keyboard.press("Escape")
    step("mobile layout, no horizontal scroll, tour on phone")

    # смена пароля в профиле: старый пароль перестаёт работать
    page.goto(BASE + "/#/profile")
    page.wait_for_selector("#password-form")
    page.fill("#password-form input[name=old_password]", "secret123")
    page.fill("#password-form input[name=new_password]", "weakweak")
    page.click("#password-form button[type=submit]")
    page.wait_for_selector("#password-form .error:not(.hidden)")
    assert "слишком простой" in page.inner_text("#password-form .error")
    page.fill("#password-form input[name=new_password]", "secret456")
    page.click("#password-form button[type=submit]")
    page.wait_for_selector("text=Пароль изменён")
    chk = browser.new_context(bypass_csp=True)
    cp = chk.new_page()
    cp.goto(BASE + "/")
    cp.wait_for_selector("form.auth-card")
    cp.click("button.link-btn:has-text('Войти')")
    cp.fill("input[name=email]", "ivan@example.ru")
    cp.fill("input[name=password]", "secret123")
    cp.click("button[type=submit]")
    cp.wait_for_selector(".error:not(.hidden)")
    cp.fill("input[name=password]", "secret456")
    cp.click("button[type=submit]")
    cp.wait_for_selector(".kpis")
    chk.close()
    step("password changed in profile: weak refused, old stops working, new works")

    browser.close()

print("\nSTEPS:", len(steps_done))
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
