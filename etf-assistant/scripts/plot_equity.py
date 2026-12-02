"""把 backtest_v2_equity.json 画成净值曲线 PNG（不依赖 matplotlib，只用 Pillow）。

用法: python scripts/plot_equity.py [cost]
输出: docs/equity.png
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "backtest_v2_equity.json"
OUT = ROOT / "docs" / "equity.png"

W, H = 1400, 880
PAD_L, PAD_R, PAD_T, PAD_B = 90, 150, 90, 190
COLORS = {
    "A": (214, 90, 74),
    "B": (46, 125, 110),
    "C": (196, 150, 60),
    "D": (120, 120, 120),
    "E": (60, 96, 160),
}
LABELS = {
    "A": "A 原版出场（T+1 重排）",
    "B": "B 保守出场（T+1 重排）",
    "C": "C 保守出场（每月重排）",
    "D": "基准 D：4 只等权买入持有",
    "E": "基准 E：黄金买入持有",
}
BENCH_KEY = {"D": "bench_D", "E": "bench_E"}


def cjk(size: int):
    for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def trading_dates(start: date, end: date, n: int):
    """生成 n 个工作日（跳过周六日），用于横轴刻度。"""
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    if len(out) == n:
        return out
    total = (end - start).days
    return [start + timedelta(days=round(total * i / (n - 1))) for i in range(n)]


def main():
    cost = sys.argv[1] if len(sys.argv) > 1 else "0.003"
    d = json.loads(SRC.read_text(encoding="utf-8"))
    start, end = (date.fromisoformat(x) for x in d["window"])

    series = [(k, d[k][cost]) for k in ("A", "B", "C") if cost in d[k]]
    n = len(series[0][1])
    xs_dates = trading_dates(start, end, n)

    lo = min(min(v) for _, v in series) * 0.97
    hi = max(max(v) for _, v in series) * 1.03
    for k, bk in BENCH_KEY.items():
        if cost in d[bk]:
            hi = max(hi, d[bk][cost] * 1.03)

    img = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(img)
    f_t, f_s = cjk(34), cjk(17)

    def px(i):
        return PAD_L + (W - PAD_L - PAD_R) * i / (n - 1)

    def py(v):
        return H - PAD_B - (H - PAD_T - PAD_B) * (v - lo) / (hi - lo)

    dr.text((PAD_L, 26),
            f"净值曲线 · 2018-01-02 ~ {end} · 往返成本 {float(cost) * 100:.2f}%",
            font=f_t, fill=(30, 30, 30))

    step = 0.5
    v = round(lo / step) * step
    while v <= hi:
        y = py(v)
        dr.line([(PAD_L, y), (W - PAD_R, y)], fill=(235, 235, 235))
        dr.text((PAD_L - 16, y - 10), f"{v:.1f}", font=f_s,
                fill=(110, 110, 110), anchor="ra")
        v += step

    for yr in sorted({dt.year for dt in xs_dates}):
        i = next(i for i, dt in enumerate(xs_dates) if dt.year == yr)
        x = px(i)
        dr.line([(x, PAD_T), (x, H - PAD_B)], fill=(245, 245, 245))
        dr.text((x, H - PAD_B + 14), str(yr), font=f_s,
                fill=(110, 110, 110), anchor="ma")

    dr.line([(PAD_L, H - PAD_B), (W - PAD_R, H - PAD_B)], fill=(150, 150, 150))
    dr.line([(PAD_L, PAD_T), (PAD_L, H - PAD_B)], fill=(150, 150, 150))
    dr.text((PAD_L, H - PAD_B + 44),
            "注：基准 D/E 仅有终点净值，画为水平参考线，非真实逐日路径。",
            font=f_s, fill=(130, 130, 130))

    for k, bk in BENCH_KEY.items():
        if cost in d[bk]:
            y = py(d[bk][cost])
            dr.line([(PAD_L, y), (W - PAD_R, y)], fill=COLORS[k], width=2)
            dr.text((W - PAD_R + 12, y - 11), f"{k} {d[bk][cost]:.2f}x",
                    font=f_s, fill=COLORS[k])

    for k, vals in series:
        dr.line([(px(i), py(v)) for i, v in enumerate(vals)],
                fill=COLORS[k], width=3)

    col_w = (W - PAD_L - PAD_R) // 2
    for i, k in enumerate(("A", "B", "C", "D", "E")):
        if k in BENCH_KEY and cost not in d[BENCH_KEY[k]]:
            continue
        if k not in BENCH_KEY and cost not in d[k]:
            continue
        lx = PAD_L + (i // 3) * col_w
        ly = H - 104 + (i % 3) * 28
        dr.line([(lx, ly + 9), (lx + 26, ly + 9)], fill=COLORS[k], width=4)
        dr.text((lx + 32, ly), LABELS[k], font=f_s, fill=(70, 70, 70))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
