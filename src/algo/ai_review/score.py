# ruff: noqa: E501
"""When is an AI call right? The model is told: up = a rise of more than about 1% over the horizon, down = a fall of more than about 1%, sideways = within about 1% either way. The same thresholds judge it
afterwards, on the stock's own close-to-close return (the market's return is kept beside it, for analysis, not used here)."""

THRESHOLD = 0.01


def hit(direction: str, stock_return: float) -> bool:
    if direction == "up":
        return stock_return > THRESHOLD
    if direction == "down":
        return stock_return < -THRESHOLD
    if direction == "sideways":
        return abs(stock_return) <= THRESHOLD
    raise ValueError(f"unknown direction {direction!r}")
