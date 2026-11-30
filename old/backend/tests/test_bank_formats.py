"""Разные виды выписок. Файлов реальных банков у меня нет, поэтому проверяются известные отличия форматов."""
import io
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.bank_import import parse_1c, parse_amount, parse_csv, parse_date, parse_xlsx
from fastapi import HTTPException

ACC = "40702810000000000001"


def block(**doc):
    return ["СекцияДокумент=Платежное поручение"] + [f"{k}={v}" for k, v in doc.items()] + ["КонецДокумента"]


def statement(*docs, accounts=(ACC,), extra_header=()):
    head = ["1CClientBankExchange", "ВерсияФормата=1.03", "Кодировка=Windows", *extra_header]
    for acc in accounts:
        head += ["СекцияРасчСчет", f"РасчСчет={acc}", "ДатаНачала=01.10.2026", "КонецРасчСчет"]
    lines = head + [line for d in docs for line in d] + ["КонецФайла"]
    return "\r\n".join(lines)


# --- числа и даты ---

@pytest.mark.parametrize("raw,expected", [
    ("1234.5", "1234.5"), ("1 234,50", "1234.50"), ("1\xa0234,50", "1234.50"), ("-100", "-100"),
    ("−100,25", "-100.25"), ("–7", "-7"), ("100 р.", "100"), ("1,234.50", "1234.50"), ("₽ 99", "99"),
    (12, "12"), (12.5, "12.5"), (Decimal("3.1"), "3.1"),
])
def test_amounts_in_many_spellings(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", None, "abc", "-", ".", True])
def test_unreadable_amounts_are_none(raw):
    assert parse_amount(raw) is None


@pytest.mark.parametrize("raw,expected", [
    ("12.10.2026", date(2026, 10, 12)), ("2026-10-12", date(2026, 10, 12)), ("20261012", date(2026, 10, 12)),
    ("12.10.26", date(2026, 10, 12)), ("12/10/2026", date(2026, 10, 12)), ("12.10.2026 14:30:00", date(2026, 10, 12)),
    ("не дата", None), ("", None), (None, None),
])
def test_dates_in_many_spellings(raw, expected):
    assert parse_date(raw) == expected


# --- формат для 1С: отличия банков ---

def test_alternative_account_field_names_and_multiline_purpose():
    text = statement(block(
        Номер="5", Дата="12.10.2026", Сумма="1 500,00", ПлательщикРасчСчет=ACC, ПолучательИНН="6600000001",
        Получатель="ООО Кирпич", НазначениеПлатежа1="Оплата по счету", НазначениеПлатежа2="N 147 за кирпич",
    ))
    account, rows, skipped = parse_1c(text)
    assert (account, skipped, len(rows)) == (ACC, 0, 1)
    assert rows[0]["direction"] == "out" and rows[0]["amount"] == Decimal("1500.00")
    assert rows[0]["purpose"] == "Оплата по счету N 147 за кирпич"
    assert rows[0]["party_name"] == "ООО Кирпич" and rows[0]["pay_date"] == date(2026, 10, 12)


def test_several_own_accounts_in_one_file():
    second = "40702810000000000002"
    text = statement(
        block(Номер="1", Дата="10.10.2026", Сумма="100", ПлательщикСчет=ACC, Получатель1="А", ПолучательИНН="1"),
        block(Номер="2", Дата="10.10.2026", Сумма="200", ПлательщикСчет=second, Получатель1="Б", ПолучательИНН="2"),
        block(Номер="3", Дата="10.10.2026", Сумма="300", ПлательщикСчет="40702810999999999999", ДатаПоступило="10.10.2026", Плательщик1="В", ПлательщикИНН="3"),
        accounts=(ACC, second),
    )
    account, rows, _ = parse_1c(text)
    assert account == f"{ACC}, {second}"
    assert [(r["direction"], r["amount"]) for r in rows] == [("out", Decimal(100)), ("out", Decimal(200)), ("in", Decimal(300))]


def test_inn_is_digits_only_and_utf8_with_bom_and_blank_lines_are_accepted():
    text = "﻿\r\n\r\n" + statement(block(Номер="1", Дата="10.10.2026", Сумма="50", ПлательщикСчет=ACC, ПолучательИНН=" 6600-000 001 ", Получатель1="X"))
    _, rows, _ = parse_1c(text)
    assert rows[0]["party_inn"] == "6600000001"


def test_bad_documents_are_counted_not_lost_silently():
    text = statement(
        block(Номер="1", Дата="10.10.2026", Сумма="100", ПлательщикСчет=ACC, Получатель1="Хороший"),
        block(Номер="2", Дата="не дата", Сумма="100", ПлательщикСчет=ACC, Получатель1="Плохая дата"),
        block(Номер="3", Дата="10.10.2026", Сумма="ноль", ПлательщикСчет=ACC, Получатель1="Плохая сумма"),
        block(Номер="4", Дата="10.10.2026", Сумма="0", ПлательщикСчет=ACC, Получатель1="Нулевая"),
        block(Номер="5", Дата="10.10.2026", Сумма="-50", ПлательщикСчет=ACC, Получатель1="Отрицательная"),
    )
    _, rows, skipped = parse_1c(text)
    assert [r["party_name"] for r in rows] == ["Хороший"] and skipped == 4


def test_file_without_account_section_falls_back_to_written_off_date():
    text = "\r\n".join(["1CClientBankExchange"] + block(Номер="1", Дата="10.10.2026", ДатаСписано="10.10.2026", Сумма="10", Получатель1="А") + block(Номер="2", Дата="11.10.2026", ДатаПоступило="11.10.2026", Сумма="20", Плательщик1="Б"))
    account, rows, _ = parse_1c(text)
    assert account == "" and [r["direction"] for r in rows] == ["out", "in"]


def test_not_a_statement_is_refused():
    for bad in ("", "просто текст", "ВерсияФормата=1.02\nСекцияДокумент"):
        with pytest.raises(HTTPException) as info:
            parse_1c(bad)
        assert info.value.detail == "not_1c_statement"


# --- таблицы ---

def make_xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_excel_header_may_be_below_a_preamble():
    data = make_xlsx([
        ["Выписка по счёту 40702810000000000001"],
        ["Период: 01.10.2026 - 31.10.2026"],
        [],
        ["Дата операции", "Контрагент", "ИНН контрагента", "Приход", "Расход", "Назначение платежа"],
        ["12.10.2026", "ООО Кирпич", "6600000001", None, "1 000,50", "Оплата"],
        ["13.10.2026", "ООО Заказчик", "6600000009", "5000", None, "Аванс"],
    ])
    _, rows, skipped = parse_xlsx(data)
    assert skipped == 0 and [(r["direction"], r["amount"]) for r in rows] == [("out", Decimal("1000.50")), ("in", Decimal(5000))]
    assert rows[0]["party_inn"] == "6600000001"


def test_excel_headers_with_units_and_signed_amounts():
    data = make_xlsx([["Дата проводки", "Сумма (руб.)", "Наименование контрагента"], ["12.10.2026", "−2 500,00", "ИП Сидоров"], ["13.10.2026", 700, "ООО Заказчик"]])
    _, rows, _ = parse_xlsx(data)
    assert [(r["direction"], r["amount"], r["party_name"]) for r in rows] == [("out", Decimal("2500.00"), "ИП Сидоров"), ("in", Decimal(700), "ООО Заказчик")]


def test_excel_without_payment_columns_is_refused():
    with pytest.raises(HTTPException) as info:
        parse_xlsx(make_xlsx([["Фамилия", "Телефон"], ["Иванов", "123"]]))
    assert info.value.detail == "no_payment_columns"


# --- CSV ---

@pytest.mark.parametrize("delimiter", [";", ",", "\t"])
def test_csv_with_any_common_delimiter(delimiter):
    sep = delimiter
    text = "\n".join([
        sep.join(["Дата", "Сумма", "Контрагент", "ИНН", "Назначение"]),
        sep.join(["12.10.2026", '"1 000,50"' if sep != "," else '"1 000.50"', "ООО Кирпич", "6600000001", "Оплата, счёт 7"]).replace("Оплата, счёт 7", '"Оплата, счёт 7"'),
        sep.join(["13.10.2026", "-300", "ИП", "6600000002", "Услуги"]),
    ])
    _, rows, skipped = parse_csv(text)
    assert skipped == 0 and len(rows) == 2
    assert rows[0]["amount"] == Decimal("1000.50") and rows[0]["direction"] == "in"
    assert rows[0]["purpose"] == "Оплата, счёт 7"
    assert rows[1]["direction"] == "out" and rows[1]["amount"] == Decimal(300)


def test_csv_garbage_is_refused():
    for bad in ("", "одна колонка\nвторая строка"):
        with pytest.raises(HTTPException):
            parse_csv(bad)


# --- через интерфейс загрузки ---

def test_csv_and_cp1251_files_through_the_api(client):
    from tests.helpers import register

    register(client)
    csv_text = "Дата;Сумма;Контрагент;ИНН;Назначение\r\n12.10.2026;-1 000,50;ООО Кирпич;6600000001;Оплата по счёту 7\r\n"
    for encoding in ("utf-8-sig", "cp1251"):
        response = client.post("/payments/import", params={"dry_run": "true"}, files={"file": ("vypiska.csv", csv_text.encode(encoding), "text/csv")})
        assert response.status_code == 200, (encoding, response.text)
        body = response.json()
        assert body["rows"] == 1 and body["new"] == 1 and body["preview"][0]["amount"] == 1000.5
    bad = client.post("/payments/import", files={"file": ("x.csv", "без таблицы".encode(), "text/csv")})
    assert bad.status_code == 422
