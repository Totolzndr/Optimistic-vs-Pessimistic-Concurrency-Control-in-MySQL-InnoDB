"""
Usage: python3 analyze_think.py results_think.csv [--keep-first] [--outdir analysis_think]
Plots throughput and failure rate versus simulated think time, optimistic vs pessimistic,
one panel per contention level p (mean, 95% CI). Also writes think_summary.csv.
"""
import argparse, os
import numpy as np, pandas as pd
from scipy import stats
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt

ap = argparse.ArgumentParser()
ap.add_argument("csv"); ap.add_argument("--keep-first", action="store_true")
ap.add_argument("--outdir", default="analysis_think")
a = ap.parse_args(); os.makedirs(a.outdir, exist_ok=True)

df = pd.read_csv(a.csv)
df = df[df.check_ok == True]
if not a.keep_first:
    df = df.drop(df.groupby("flush").head(1).index)

def ci(x):
    x = np.asarray(x, float)
    return stats.t.ppf(.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x)) if len(x) > 1 else np.nan

rows = []
for (fl, m, p, t, th), g in df.groupby(["flush", "mode", "p", "threads", "thinkUs"]):
    att = g.commits.sum() + g.failures.sum()
    rows.append(dict(flush=fl, mode=m, p=p, threads=t, think_ms=th / 1000, n=len(g),
                     thr=g.throughput.mean(), ci95=ci(g.throughput), p99_ms=g.p99_ms.mean(),
                     fail_pct=100 * g.failures.sum() / att if att else 0,
                     retries_per_commit=g.retries.sum() / g.commits.sum()))
S = pd.DataFrame(rows); S.round(3).to_csv(f"{a.outdir}/think_summary.csv", index=False)

C = {"optimistic": "tab:red", "pessimistic": "tab:blue", "atomic": "tab:green"}
ps = sorted(S.p.unique())
for fl in sorted(S.flush.unique()):
    for t in sorted(S.threads.unique()):
        fig, axes = plt.subplots(2, len(ps), figsize=(3.6 * len(ps), 5.6), squeeze=False)
        for j, p in enumerate(ps):
            for m in ["optimistic", "pessimistic"]:
                s = S[(S.flush == fl) & (S.threads == t) & (S.p == p) & (S["mode"] == m)].sort_values("think_ms")
                if s.empty: continue
                axes[0][j].errorbar(s.think_ms, s.thr, yerr=s.ci95, color=C[m], marker="o", capsize=3, label=m)
                if m == "optimistic":
                    axes[1][j].plot(s.think_ms, s.fail_pct, color=C[m], marker="o")
            axes[0][j].set_title(f"p={p*100:.0f}%, T={t}, flush={fl}", fontsize=10)
            axes[1][j].set_xlabel("think time between read and write (ms)")
            axes[0][j].grid(alpha=.3); axes[1][j].grid(alpha=.3)
        axes[0][0].set_ylabel("throughput (commits/s)"); axes[1][0].set_ylabel("optimistic failed (%)")
        axes[0][0].legend(fontsize=8)
        fig.tight_layout(); fig.savefig(f"{a.outdir}/think_T{t}_flush{fl}.png", dpi=160); plt.close(fig)
print("written to", a.outdir)