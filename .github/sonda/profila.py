import cProfile, io, json, os, pstats, sys, time, signal
sys.path.insert(0, os.getcwd())
import estrai_tariffe_tari as e
atti = json.load(open("manifest_tari/2026.json"))["atti"]
da_fare = [a for k, a in atti.items() if k.startswith("D|2026|") and a.get("tributo","").strip().upper()=="TARI" and a.get("link_completi")][:20]
class Lento(Exception): pass
def h(*a): raise Lento()
signal.signal(signal.SIGALRM, h)
for a in da_fare:
    pr = cProfile.Profile(); t = time.time(); esito = "ok"; r = None
    signal.alarm(300)
    try:
        pr.enable(); r = e.elabora_delibera(a); pr.disable()
    except Lento:
        pr.disable(); esito = "OLTRE 300s"
    signal.alarm(0)
    dt = time.time() - t
    n = 1 + sum(1 for i in range(1,4) if a.get(f"url_allegato_at{i}")) + len((a.get("altri_allegati") or "").split())
    print(f"{dt:7.1f}s {esito} file={n} {a['comune']} tariffe={len(r['tariffe']) if r else '-'} metodo={r['metodo'] if r else '-'}", flush=True)
    if dt > 30:
        s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(20); print(s.getvalue()[-3500:], flush=True)
