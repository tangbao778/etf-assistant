import sys
sys.path.insert(0, ".")
from src import fetch

for n in (1023, 1500, 2000, 3000):
    try:
        r = fetch.fetch_sina("510300", datalen=n)
        print(n, len(r), r[0]["trade_date"], r[-1]["trade_date"])
    except Exception as e:
        print(n, "ERR", type(e).__name__, str(e)[:100])
