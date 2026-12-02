"""推送模板：成本行必显（m00235 修复）。"""


def render(sig, plan: dict, weight_pct: float, cost: float | None,
           critic_text: str, seq: int) -> str:
    if plan["amount"] <= 0:
        return f"【ETF 助手 #{seq}】{sig.date} {sig.symbol}\n资金不足整手，跳过。"
    if cost is None:
        cost_line = "成本：未知，请自查是否免五"
    else:
        cost_line = f"成本：约 {cost:.2f} 元（{cost / plan['amount'] * 100:.2f}%），免五=请自查"
    return f"""【ETF 助手 #{seq}】{sig.date} {sig.symbol}
规则：{sig.rule} → {sig.direction}
{sig.reason}
执行：T+1 开盘手动；计划 {plan['lots']} 手（{plan['qty']} 份，约 {plan['amount']:.0f} 元，占本金 {weight_pct:.1f}%）
{cost_line}
失效：{sig.invalidation}
反方：{critic_text or '（未调用）'}"""
