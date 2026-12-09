"""Show local FYERS alert history without placing orders."""

from core import trading_alerts


def show_trading_alerts(parameters, player=None):
    action = parameters.get("action", "latest")
    if action == "status":
        config = trading_alerts.load_strategy()
        state = "enabled" if config.get("enabled") else "disabled"
        return f"FYERS 1-minute strategy is {state}. Settings: {trading_alerts.CONFIG}"
    snapshots = trading_alerts.recent(5 if action == "history" else 1)
    if not snapshots:
        return "No completed FYERS checks saved. Ask for trading status for the settings path."
    result = "\n\n".join(trading_alerts.describe(snapshot) for snapshot in snapshots)
    if player:
        player.show_content("FYERS Trading Alerts", result)
    return result


TOOL = {
    "name": "trading_alerts",
    "description": (
        "Read the latest saved FYERS 1-minute option alert, recent checks, or configuration status. "
        "Always report the timestamp and exact rule results. Matched custom rules are not a buy/sell instruction."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["latest", "history", "status"]},
        },
    },
    "handler": show_trading_alerts,
}
