"""critic 输入契约 + 输出校验（m00235 修复：陈述性数字 vs 建议性阈值分开）。"""
import re

NUM = re.compile(r"-?\d+(?:\.\d+)?%?")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

PROMPT = """你是反方研究员。只能根据下面 JSON 里出现的数字说话。
规则：
1. 百分数保留一位小数，不得取整（6.8% 不能写成 7%）。
2. 只能引用输入中的数字，格式 key=值（例：mom20=6.8%）。
3. “如果再跌 X% 就……”这类非输入数字，整句必须标 [建议]，不参与事实校验。
输出三行：
结论：...
风险：...
建议：...
"""


def build_input(f, signal, plan: dict, weight_pct: float, cost: float | None, p: dict) -> dict:
    return {
        "symbol": f.symbol,
        "date": f.date,
        "close": round(f.close, 3),
        "prev_close": round(f.prev_close, 3),
        "ma20": round(f.ma20, 3),
        "ma60": round(f.ma60, 3),
        "mom20_pct": round(f.mom20 * 100, 1),
        "vol_ratio": round(f.vol_ratio, 2),
        "pos_pct": round(f.pos * 100, 0),
        "direction": signal.direction,
        "plan_lots": plan["lots"],
        "plan_qty": plan["qty"],
        "plan_amount": round(plan["amount"], 2),
        "weight_pct": round(weight_pct, 1),
        "cost_yuan": cost,
        "params": {"ma_fast": p["ma_fast"], "ma_slow": p["ma_slow"],
                   "vol_confirm": p["vol_confirm"], "pos_low": p["pos_low"]},
    }


def _allowed_values(inp) -> set[float]:
    out: set[float] = set()

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, (int, float)) and not isinstance(x, bool):
            out.add(abs(float(x)))

    walk(inp)
    return out


def validate(text: str, inp: dict) -> tuple[bool, list[str]]:
    allowed = _allowed_values(inp)
    bad = []
    for line in text.splitlines():
        if "[建议]" in line:
            continue
        for m in NUM.finditer(DATE.sub("", line)):
            tok = m.group(0)
            val = float(tok.rstrip("%"))
            if tok.endswith("%"):
                val /= 100
            candidates = (val, val * 100)
            if not any(abs(c - a) <= max(0.001, abs(a) * 0.001)
                       for c in candidates for a in allowed):
                bad.append(tok)
    return len(bad) == 0, bad
