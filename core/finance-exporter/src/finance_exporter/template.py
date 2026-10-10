"""One-time, operator-reviewed native Sheets template changes (never auto-run)."""

from .data import HEADERS


def grid(sheet_id, row, column, height=1, width=1):
    return {
        "sheetId": sheet_id,
        "startRowIndex": row,
        "endRowIndex": row + height,
        "startColumnIndex": column,
        "endColumnIndex": column + width,
    }


def update(sheet_id, row, column, values):
    def entry(value):
        kind = "formulaValue" if value.startswith("=") else "stringValue"
        return {"userEnteredValue": {kind: value}}

    return {
        "updateCells": {
            "range": grid(sheet_id, row, column, len(values), len(values[0])),
            "rows": [{"values": [entry(v) for v in record]} for record in values],
            "fields": "userEnteredValue",
        }
    }


def criteria(start, end, source="Пополнения", status="Успешно"):
    return (
        f"'{source}'!$A$6:$A;\">=\"&{start};"
        f"'{source}'!$A$6:$A;\"<\"&({end});"
        f"'{source}'!$E$6:$E;\"{status}\""
    )


def unknown(start, end):
    return "COUNTIFS(" + criteria(start, end) + ";'Пополнения'!$L$6:$L;\"Неизвестно\")"


def sum_column(column, start, end):
    return f"SUMIFS('Пополнения'!${column}$6:${column};" + criteria(start, end) + ")"


def period_row(row, monthly):
    start = f"$A{row}"
    end = f"MIN(EDATE({start};1);'Дашборд'!$E$5+1)" if monthly else f"{start}+1"
    common = criteria(start, end)
    date = (
        "=EDATE(DATE(YEAR('Дашборд'!$E$5);MONTH('Дашборд'!$E$5);1);-11)"
        if monthly and row == 6
        else "='Дашборд'!$E$5-30"
        if not monthly and row == 6
        else f"=EDATE(A{row - 1};1)"
        if monthly
        else f"=A{row - 1}+1"
    )
    missing = unknown(start, end)
    return [
        date,
        f"=SUMIFS('Пополнения'!$F$6:$F;{common};'Пополнения'!$D$6:$D;\"Пополнение\")",
        f"=-SUMIFS('Пополнения'!$F$6:$F;{common};'Пополнения'!$D$6:$D;\"Возврат\")",
        f"=IF({missing}>0;NA();{sum_column('G', start, end)})",
        "=SUMIFS('Расходы'!$D$6:$D;" + criteria(start, end, "Расходы", "Оплачен") + ")",
        f"=IF({missing}>0;NA();B{row}-C{row}-D{row}-E{row}-H{row})",
        f"=COUNTIFS({common};'Пополнения'!$D$6:$D;\"Пополнение\")",
        "=" + sum_column("J", start, end),
    ]


def prepare_requests(ids: dict) -> list[dict]:
    """Caller must verify backup, uninitialized state and current template first."""
    raw, dashboard = ids["Пополнения"], ids["Дашборд"]
    result = [
        {
            "updateSpreadsheetProperties": {
                "properties": {"timeZone": "Europe/Moscow", "autoRecalc": "HOUR"},
                "fields": "timeZone,autoRecalc",
            }
        },
        {
            "insertDimension": {
                "range": {
                    "sheetId": dashboard,
                    "dimension": "ROWS",
                    "startIndex": 16,
                    "endIndex": 20,
                },
                "inheritFromBefore": True,
            }
        },
        update(raw, 4, 0, [HEADERS]),
        {
            "copyPaste": {
                "source": grid(raw, 4, 6),
                "destination": grid(raw, 4, 9, 1, 8),
                "pasteType": "PASTE_FORMAT",
            }
        },
        {
            "repeatCell": {
                "range": grid(raw, 4, 9, 1, 8),
                "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP"}},
                "fields": "userEnteredFormat.wrapStrategy",
            }
        },
        {
            "updateDimensionProperties": {
                "range": {
                    "sheetId": raw,
                    "dimension": "COLUMNS",
                    "startIndex": 9,
                    "endIndex": 12,
                },
                "properties": {"pixelSize": 175},
                "fields": "pixelSize",
            }
        },
        {
            "repeatCell": {
                "range": {
                    "sheetId": raw,
                    "startRowIndex": 5,
                    "startColumnIndex": 9,
                    "endColumnIndex": 11,
                },
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {"type": "NUMBER", "pattern": '#,##0.00 "₽"'}
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        update(
            dashboard,
            1,
            0,
            [["Billing и ЮKassa • НПД 4% — расчётный резерв • Расходы — вручную"]],
        ),
        update(dashboard, 4, 1, [["=DATE(YEAR(TODAY());MONTH(TODAY());1)"]]),
        update(dashboard, 4, 4, [["=TODAY()"]]),
        update(dashboard, 8, 6, [["Удержания ЮKassa (с НДС)"]]),
        update(dashboard, 12, 0, [["Результат после резерва НПД"]]),
        update(dashboard, 16, 0, [["Расчётный НПД 4%"]]),
        update(dashboard, 16, 3, [["Операций без удержаний"]]),
        update(dashboard, 18, 0, [["Обновлено (МСК)"]]),
        update(dashboard, 18, 1, [["Ожидается первая выгрузка"]]),
        update(dashboard, 18, 3, [["Состояние выгрузки"]]),
        update(
            dashboard,
            18,
            4,
            [
                [
                    "=IF(ISNUMBER(B19);IF(NOW()-B19>2/24;"
                    '"Данные устарели";"Данные обновлены");"Не запущена")'
                ]
            ],
        ),
        update(dashboard, 17, 1, [["=" + sum_column("J", "$B$5", "$E$5+1")]]),
        update(dashboard, 17, 4, [["=" + unknown("$B$5", "$E$5+1")]]),
        update(
            dashboard,
            13,
            1,
            [
                [
                    '=IF(NOT(ISNUMBER(B19));"Ожидается выгрузка";'
                    'IF(E18>0;"Нет данных по удержаниям";B10-E10-H10-K10-B18))'
                ]
            ],
        ),
        {
            "repeatCell": {
                "range": grid(dashboard, 18, 1),
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {
                            "type": "DATE_TIME",
                            "pattern": "dd.mm.yyyy hh:mm",
                        }
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        {
            "repeatCell": {
                "range": grid(dashboard, 17, 1),
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {"type": "NUMBER", "pattern": '#,##0.00 "₽"'}
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        update(
            dashboard,
            48,
            0,
            [
                [
                    "Расчётный НПД 4% без вычета, не начисление ФНС. "
                    "Не банковский баланс. При неизвестных удержаниях "
                    "чистый результат не показывается."
                ]
            ],
        ),
    ]
    common = criteria("$B$5", "$E$5+1")
    dashboard_values = {
        (
            9,
            1,
        ): f"=SUMIFS('Пополнения'!$F$6:$F;{common};"
        "'Пополнения'!$D$6:$D;\"Пополнение\")",
        (
            9,
            4,
        ): f"=-SUMIFS('Пополнения'!$F$6:$F;{common};'Пополнения'!$D$6:$D;\"Возврат\")",
        (9, 7): '=IF(E18>0;"Не все удержания получены";'
        + sum_column("G", "$B$5", "$E$5+1")
        + ")",
        (9, 10): "=SUMIFS('Расходы'!$D$6:$D;"
        + criteria("$B$5", "$E$5+1", "Расходы", "Оплачен")
        + ")",
        (13, 4): f"=COUNTIFS({common};'Пополнения'!$D$6:$D;\"Пополнение\")",
    }
    result.extend(
        update(dashboard, row, col, [[value]])
        for (row, col), value in dashboard_values.items()
    )
    for title, monthly, count in [("По дням", False, 31), ("По месяцам", True, 12)]:
        sid = ids[title]
        result.append(update(sid, 4, 3, [["Удержания, ₽"]]))
        result.append(update(sid, 4, 5, [["После резерва НПД, ₽"]]))
        result.append(update(sid, 4, 7, [["Расчётный НПД 4%, ₽"]]))
        result.append(
            {
                "copyPaste": {
                    "source": grid(sid, 4, 5, count + 1),
                    "destination": grid(sid, 4, 7, count + 1),
                    "pasteType": "PASTE_FORMAT",
                }
            }
        )
        result.append(
            update(sid, 5, 0, [period_row(row, monthly) for row in range(6, 6 + count)])
        )
    instructions = {
        6: "Пополнения A6:Q заполняются скриптом. Не редактировать вручную: "
        "снимок заменяется по уникальным ID без дублей.",
        7: "Реальные даты оплаты из ЮKassa, часовой пояс Europe/Moscow. "
        "Возвраты — по created_at объекта возврата.",
        12: "Удержания = amount − income_amount, включая НДС комиссии. "
        "Неизвестная сумма не равна нулю; чистый результат за период не показывается.",
        16: "НПД 4% — расчётный резерв, без вычета и сторонних доходов. "
        "Комиссия и расходы не уменьшают базу НПД. Возврат уменьшает резерв "
        "по дате возврата; начисление ФНС может отличаться. Чеки не создаются.",
        17: "Формулы используют открытые диапазоны. Exporter имеет защитный "
        "бюджет строк и запросов; при его превышении история не обрезается.",
        19: "Демо-строки удалены после сверки с исходным шаблоном. "
        "Резервная копия таблицы сохранена в Google Drive.",
    }
    result.extend(
        update(ids["Инструкция"], row - 1, 1, [[value]])
        for row, value in instructions.items()
    )
    result.extend(layout_requests(ids))
    return result


def layout_requests(ids):
    requests = []
    for title, start, end, width in [
        ("Пополнения", 6, 7, 185),
        ("Пополнения", 16, 17, 275),
        ("По дням", 7, 8, 185),
        ("По месяцам", 7, 8, 185),
    ]:
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": ids[title],
                        "dimension": "COLUMNS",
                        "startIndex": start,
                        "endIndex": end,
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize",
                }
            }
        )
    return requests


def ownership_request(sheet_id):
    """Apply only after native formulas, data ranges and demo cleanup are verified."""
    return {
        "createDeveloperMetadata": {
            "developerMetadata": {
                "metadataKey": "balagan_finance_schema",
                "metadataValue": "1",
                "location": {"sheetId": sheet_id},
                "visibility": "DOCUMENT",
            }
        }
    }
