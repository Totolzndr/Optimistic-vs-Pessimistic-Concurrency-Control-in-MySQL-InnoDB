"""
Usage:  python3 analyze.py results.csv [--keep-first] [--outdir analysis]

Produces in <outdir>/:
  summary.csv      mean, 95% CI, sd per configuration (throughput) + latency, failure rate, retries/commit
  tests.csv        optimistic vs pessimistic (and vs atomic): Welch t, Mann-Whitney U, Cohen's d, Holm-adjusted p
  throughput.png   throughput vs contention p (rows = flush setting, columns = workers T)
  p99.png          p99 latency vs p
  failures.png     optimistic failure rate and retries per commit vs p

By default the FIRST run of each flush series is dropped (cold-start effect observed in the pilot
grids). Use --keep-first to keep it.

Requires: pandas, numpy, scipy, matplotlib.
"""
import argparse, os
import numpy as np, pandas as pd
from scipy import stats
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

MODES = ["optimistic", "pessimistic", "atomic"]
COLORS = {"optimistic": "tab:red", "pessimistic": "tab:blue", "atomic": "tab:green"}
MARKERS = {"optimistic": "o", "pessimistic": "s", "atomic": "^"}


def ci95(x):
    x = np.asarray(x, float)
    n = len(x)
    return stats.t.ppf(0.975, n - 1) * x.std(ddof=1) / np.sqrt(n) if n > 1 else np.nan


def cohens_d(a, b):
    na, nb = len(a), len(b)
    sp = np.sqrt(((na - 1) * np.var(a, ddof=1) + (nb - 1) * np.var(b, ddof=1)) / (na + nb - 2))
    return (np.mean(a) - np.mean(b)) / sp if sp > 0 else np.nan


def holm(pvals):
    p = np.asarray(pvals, float)
    order = np.argsort(p)
    adj = np.empty_like(p)
    running = 0.0
    m = len(p)
    for rank, idx in enumerate(order):
        running = max(running, (m - rank) * p[idx])
        adj[idx] = min(1.0, running)
    return adj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--keep-first", action="store_true")
    ap.add_argument("--outdir", default="analysis")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)

    df = pd.read_csv(a.csv)
    n0 = len(df)
    bad = df[df.check_ok != True]
    if len(bad):
        print(f"WARNING: {len(bad)} runs failed the stock check and are excluded")
        df = df[df.check_ok == True]
    if not a.keep_first:
        first = df.groupby("flush").head(1).index  # first row of each flush series, in file order
        print("Dropping first run of each flush series:\n",
              df.loc[first, ["flush", "mode", "p", "threads", "rep", "throughput"]].to_string())
        df = df.drop(first)
    print(f"{len(df)} runs used (of {n0})")

    # ---------- summary ----------
    rows = []
    for (fl, mode, p, t), g in df.groupby(["flush", "mode", "p", "threads"]):
        attempted = g.commits.sum() + g.failures.sum()
        rows.append(dict(
            flush=fl, mode=mode, p=p, threads=t, n=len(g),
            thr_mean=g.throughput.mean(), thr_ci95=ci95(g.throughput), thr_sd=g.throughput.std(ddof=1),
            p50_ms=g.p50_ms.mean(), p95_ms=g.p95_ms.mean(), p99_ms=g.p99_ms.mean(),
            fail_pct=100 * g.failures.sum() / attempted if attempted else 0.0,
            retries_per_commit=g.retries.sum() / g.commits.sum() if g.commits.sum() else 0.0))
    S = pd.DataFrame(rows)
    S.round(3).to_csv(f"{a.outdir}/summary.csv", index=False)

    # ---------- tests ----------
    trows = []
    for (fl, p, t), g in df.groupby(["flush", "p", "threads"]):
        opt = g[g["mode"] == "optimistic"].throughput.values
        for other in ["pessimistic", "atomic"]:
            oth = g[g["mode"] == other].throughput.values
            if len(opt) < 2 or len(oth) < 2:
                continue
            w = stats.ttest_ind(opt, oth, equal_var=False)
            u = stats.mannwhitneyu(opt, oth, alternative="two-sided")
            trows.append(dict(flush=fl, p=p, threads=t, comparison=f"optimistic vs {other}",
                              opt_mean=opt.mean(), other_mean=oth.mean(),
                              diff_pct=100 * (opt.mean() - oth.mean()) / oth.mean(),
                              welch_p=w.pvalue, mannwhitney_p=u.pvalue, cohens_d=cohens_d(opt, oth)))
    T = pd.DataFrame(trows)
    T["welch_p_holm"] = holm(T.welch_p.fillna(1.0).values)
    T["significant_0.05_holm"] = T.welch_p_holm < 0.05
    T.round(4).to_csv(f"{a.outdir}/tests.csv", index=False)
    print(f"{len(T)} comparisons; {int(T['significant_0.05_holm'].sum())} significant after Holm correction")

    flushes = sorted(df.flush.unique())
    threads = sorted(df.threads.unique())

    def grid_plot(ycol, errcol, ylabel, fname, logy=False, title=""):
        fig, axes = plt.subplots(len(flushes), len(threads), figsize=(4.2 * len(threads), 3.4 * len(flushes)),
                                 sharex=True, squeeze=False)
        for i, fl in enumerate(flushes):
            for j, t in enumerate(threads):
                ax = axes[i][j]
                for m in MODES:
                    s = S[(S.flush == fl) & (S.threads == t) & (S["mode"] == m)].sort_values("p")
                    if s.empty:
                        continue
                    yerr = s[errcol] if errcol else None
                    ax.errorbar(s.p * 100, s[ycol], yerr=yerr, label=m, color=COLORS[m],
                                marker=MARKERS[m], capsize=3, lw=1.4, ms=5)
                ax.set_title(f"flush={fl}, T={t}", fontsize=10)
                if logy:
                    ax.set_yscale("log")
                if j == 0:
                    ax.set_ylabel(ylabel)
                if i == len(flushes) - 1:
                    ax.set_xlabel("contention p (% of transactions on the hot product)")
                ax.grid(alpha=0.3)
        axes[0][0].legend(fontsize=8)
        if title:
            fig.suptitle(title)
        fig.tight_layout()
        fig.savefig(f"{a.outdir}/{fname}", dpi=160)
        plt.close(fig)

    grid_plot("thr_mean", "thr_ci95", "throughput (commits/s)", "throughput.png",
              title="Throughput (mean, 95% CI)")
    grid_plot("p99_ms", None, "p99 latency (ms, successful transactions)", "p99.png", logy=True,
              title="p99 latency (mean of per-run p99)")

    # failures + retries for the optimistic approach
    fig, axes = plt.subplots(len(flushes), 2, figsize=(9, 3.2 * len(flushes)), sharex=True, squeeze=False)
    for i, fl in enumerate(flushes):
        for t in threads:
            s = S[(S.flush == fl) & (S.threads == t) & (S["mode"] == "optimistic")].sort_values("p")
            axes[i][0].plot(s.p * 100, s.fail_pct, marker="o", label=f"T={t}")
            axes[i][1].plot(s.p * 100, s.retries_per_commit, marker="o", label=f"T={t}")
        axes[i][0].set_ylabel(f"flush={fl}\nfailed transactions (%)")
        axes[i][1].set_ylabel("retries per commit")
        for ax in axes[i]:
            ax.grid(alpha=0.3)
    axes[-1][0].set_xlabel("contention p (%)")
    axes[-1][1].set_xlabel("contention p (%)")
    axes[0][0].legend(fontsize=8)
    fig.suptitle("Optimistic approach: failures and retries")
    fig.tight_layout()
    fig.savefig(f"{a.outdir}/failures.png", dpi=160)
    plt.close(fig)

    print(f"Written to {a.outdir}/: summary.csv, tests.csv, throughput.png, p99.png, failures.png")


if __name__ == "__main__":
    main()