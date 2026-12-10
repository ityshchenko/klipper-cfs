import sys
def load(path):
    out = {"<": [], ">": []}; marks = []
    for ln in open(path):
        f = ln.rstrip("\n").split(" ", 4)
        if len(f) < 5 or ln.startswith("#"): continue
        ts = float(f[2])
        if f[3] in out: out[f[3]].append((ts, bytes.fromhex(f[4])))
        elif f[3] == "MARK": marks.append((ts, f[4]))
    return out, marks
d, dm = load(sys.argv[1]); p, pm = load(sys.argv[2])
t0 = max(d["<"][0][0], p["<"][0][0]) - 0.5   # both running
t1 = min(d["<"][-1][0], p["<"][-1][0], d[">"][-1][0], p[">"][-1][0]) + 0.5 if d[">"] and p[">"] else min(d["<"][-1][0], p["<"][-1][0]) + 0.5
for k, name in (("<", "host->CFS"), (">", "CFS->host")):
    a = b"".join(x for t, x in d[k] if t0 <= t <= t1); b = b"".join(x for t, x in p[k] if t0 <= t <= t1)
    print("%-10s dump %6d bytes in %4d chunks | proxy %6d bytes in %4d chunks | equal: %s" % (name, len(a), sum(1 for t,_ in d[k] if t0<=t<=t1), len(b), sum(1 for t,_ in p[k] if t0<=t<=t1), a == b))
    if a != b:
        i = next(i for i in range(min(len(a), len(b))) if a[i] != b[i]) if any(a[i]!=b[i] for i in range(min(len(a),len(b)))) else min(len(a),len(b))
        print("  first difference at byte", i, a[i-8:i+8].hex(), b[i-8:i+8].hex())
lag = [dt - pt for (dt, _), (pt, _) in zip([x for x in d["<"] if t0<=x[0]<=t1], [x for x in p["<"] if t0<=x[0]<=t1])]
print("TX timestamp dump-proxy: min %.1f ms, max %.1f ms" % (min(lag)*1000, max(lag)*1000))
print("dump marks:", [m for _, m in dm]); print("proxy marks:", [m for _, m in pm])
import time; print("window", time.strftime("%H:%M:%S", time.localtime(t0)), "-", time.strftime("%H:%M:%S", time.localtime(t1)))
