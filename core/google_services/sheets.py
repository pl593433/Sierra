"""Google Sheets API connector."""
from statistics import mean

from .operations import Operation as Op, Service, body


def analyze(call, args):
    values = call("spreadsheets.values.get", valueRenderOption="UNFORMATTED_VALUE", **args)
    rows = values.get("values", [])
    columns = []
    for index in range(max((len(row) for row in rows), default=0)):
        nonempty = [row[index] for row in rows if len(row) > index and row[index] not in ("", None)]
        numbers = [cell for cell in nonempty if type(cell) in (int, float)]
        column = {"position_in_range": index + 1, "nonempty": len(nonempty), "numeric_count": len(numbers)}
        if numbers:
            column.update(minimum=min(numbers), maximum=max(numbers), mean=mean(numbers), total=sum(numbers))
        columns.append(column)
    return {"range": values.get("range"), "rows_with_data": len(rows), "columns": columns}


SERVICE = Service('sheets', 'Google Sheets', 'sheets', 'v4', (
    Op('create', 'Create a Google spreadsheet, optionally with initial spreadsheet data.', 'spreadsheets.create', 'spreadsheets', write=True, inputs=body('Spreadsheet JSON with properties.title and optional sheets with properties.title and rowData')),
    Op('read', 'Read cells for spreadsheet analysis; range is A1 notation.', 'spreadsheets.values.get', 'spreadsheets.readonly', 'spreadsheetId range valueRenderOption'),
    Op('analyze', 'Calculate numeric count, minimum, maximum, average and total per column in an A1 range.',
       'spreadsheets.values.get', 'spreadsheets.readonly', 'spreadsheetId range', handler=analyze),
    Op('update', 'Update cells or insert formulas; set USER_ENTERED for formulas.', 'spreadsheets.values.update', 'spreadsheets', 'spreadsheetId range valueInputOption', write=True, inputs=body('ValueRange JSON with values as a two-dimensional array')),
    Op('append', 'Append rows to a Google spreadsheet.', 'spreadsheets.values.append', 'spreadsheets', 'spreadsheetId range valueInputOption insertDataOption', write=True, inputs=body('ValueRange JSON with values as a two-dimensional array')),
))
