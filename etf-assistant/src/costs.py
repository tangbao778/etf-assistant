"""真实摩擦成本（m00448）。

佣金 = max(5.0, 成交额 * commission_rate)，默认 commission_rate=0.00025
过户费 = 成交额 * 0.00001，仅 510300 / 510500 计
ETF 无印花税
单边 = 佣金 + 过户费；往返 = 单边 * 2

校验：830 元一笔 -> 单边 5.0083，往返 10.0166（0.602%）。
"""
COMMISSION_RATE = 0.00025
MIN_COMMISSION = 5.0
TRANSFER_RATE = 0.00001
TRANSFER_SYMBOLS = {"510300", "510500"}


def one_way(amount: float, symbol: str,
            commission_rate: float = COMMISSION_RATE,
            min_commission: float = MIN_COMMISSION) -> float:
    """单边成本：佣金 + 过户费（ETF 无印花税）。"""
    if amount <= 0:
        return 0.0
    commission = max(min_commission, amount * commission_rate)
    transfer = amount * TRANSFER_RATE if symbol in TRANSFER_SYMBOLS else 0.0
    return round(commission + transfer, 4)


def round_trip(amount: float, symbol: str,
               commission_rate: float = COMMISSION_RATE,
               min_commission: float = MIN_COMMISSION) -> float:
    return round(2 * one_way(amount, symbol, commission_rate, min_commission), 4)
