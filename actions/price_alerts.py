"""Voice entry point for durable Nifty index price alerts."""

from core import price_alerts
from core.trading_alerts import AlertUnavailable


def handle(parameters, player=None):
    args = parameters or {}
    action = args.get("action", "status")
    try:
        if action == "add":
            conditions = [(direction, args[direction]) for direction in ("above", "below") if direction in args]
            if not conditions:
                return "Specify the Nifty alert level and whether it is above or below."
            rows = price_alerts.save_levels(conditions)
            intro = "Saved for completed one-minute Nifty closes while Sierra runs. Verify coverage separately."
        elif action == "cancel":
            identifier = args.get("id")
            if type(identifier) is not int or not price_alerts.cancel_level(identifier):
                return "No pending price alert with that ID."
            return f"Cancelled Nifty price alert #{identifier}."
        else:
            rows = price_alerts.current_levels()
            intro = "Nifty price alerts for the current session."
    except AlertUnavailable as error:
        return str(error)
    if not rows:
        return "No Nifty price alerts are saved for this trading session."
    text = intro + "\n" + "\n".join(price_alerts.describe(row) for row in rows)
    if player:
        player.show_content("Nifty Price Alerts", text)
    return text


TOOL = {
    "name": "price_alerts",
    "description": (
        "Only for Nifty 50 index, never Bank Nifty, other instruments, intrabar touches or different timeframes. Ask for clarification if needed. Create, check or cancel saved Nifty 50 index price alerts. Use for explicit 'alert me if it breaks', "
        "'crosses', 'sustains above/below', or 'what happened to my price alert' requests in any language. "
        "Map upper and lower levels to above and below. Uses completed one-minute closes for the current "
        "regular session and emits one notification per level. Tell the user the returned status and never "
        "promise monitoring unless this tool actually saved the alert."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["add", "status", "cancel"]},
            "above": {"type": "NUMBER", "description": "Alert on a close strictly above this Nifty level."},
            "below": {"type": "NUMBER", "description": "Alert on a close strictly below this Nifty level."},
            "id": {"type": "INTEGER", "description": "Alert ID to cancel."},
        },
        "required": ["action"],
    },
    "handler": handle,
}
