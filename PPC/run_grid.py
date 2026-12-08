"""
Runs the benchmark grid in random order and appends one row per run to a CSV file.
Resumable: configurations already present in the output file are skipped.

One-time setup (lets the 'bench' user change the flush setting):
  sudo mysql -e "GRANT SYSTEM_VARIABLES_ADMIN ON *.* TO 'bench'@'localhost';"

Run it from the folder containing Bench.class and mysql-connector-j.jar.

Examples:
  # main grid
  python3 run_grid.py --flush 1 --threads 1 4 8 --reps 5 --warmup 10 --measure 30

  # think-time experiment (simulated application logic between read and write, in microseconds)
  python3 run_grid.py --modes optimistic pessimistic --ps 0.1 0.5 0.9 --threads 8 --flush 2 \
      --think 0 2000 10000 --reps 5 --warmup 10 --measure 30 --out results_think.csv

NOTE: results written by this version have an extra column 'thinkUs'. Use a NEW output file
for it (e.g. results_think.csv); do not append to the old results.csv.
"""
import argparse, csv, itertools, os, random, subprocess, sys, time

URL = "jdbc:mysql://localhost:3306/bench?useSSL=false&allowPublicKeyRetrieval=true"
DB_USER, DB_PASS = "bench", "bench"
HEADER = ["flush", "rep", "mode", "p", "threads", "maxAttempts", "backoffUs", "thinkUs", "commits",
          "failures", "retries", "throughput", "p50_ms", "p95_ms", "p99_ms", "check_ok"]


def set_flush(v):
    subprocess.run(["mysql", "-u", DB_USER, f"-p{DB_PASS}", "-e",
                    f"SET GLOBAL innodb_flush_log_at_trx_commit={v};"],
                   check=True, stderr=subprocess.DEVNULL)


def run_one(a, mode, p, t, attempts, backoff, think):
    cmd = ["java", "-cp", ".:mysql-connector-j.jar", "Bench", mode, str(p), str(t),
           str(a.warmup), str(a.measure), str(attempts), str(backoff), URL, DB_USER, DB_PASS, str(think)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr, file=sys.stderr)
        return None
    return r.stdout.strip().splitlines()[-1].split(",")


def row_key(row):
    return (str(row["flush"]), str(row["rep"]), row["mode"], f'{float(row["p"]):.2f}',
            str(row["threads"]), str(row["maxAttempts"]), str(row["backoffUs"]), str(row["thinkUs"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", nargs="+", default=["optimistic", "pessimistic", "atomic"])
    ap.add_argument("--ps", nargs="+", type=float, default=[0, 0.1, 0.5, 0.9, 1.0])
    ap.add_argument("--threads", nargs="+", type=int, default=[1, 4, 16])
    ap.add_argument("--flush", nargs="+", type=int, default=[1])
    ap.add_argument("--attempts", nargs="+", type=int, default=[10])
    ap.add_argument("--backoff", nargs="+", type=int, default=[1000])
    ap.add_argument("--think", nargs="+", type=int, default=[0],
                    help="microseconds of simulated work between read and write")
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--warmup", type=float, default=10)
    ap.add_argument("--measure", type=float, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="results.csv")
    a = ap.parse_args()

    configs = []
    for fl, rep, mode, p, t, att, bo, th in itertools.product(
            a.flush, range(1, a.reps + 1), a.modes, a.ps, a.threads, a.attempts, a.backoff, a.think):
        if mode != "optimistic" and (att != a.attempts[0] or bo != a.backoff[0]):
            continue  # attempts/backoff only matter for the optimistic mode
        if mode == "atomic" and th != a.think[0]:
            continue  # the atomic update has no gap between read and write
        configs.append((fl, rep, mode, p, t, att, bo, th))
    random.Random(a.seed).shuffle(configs)

    done = set()
    if os.path.exists(a.out):
        with open(a.out) as f:
            rd = csv.DictReader(f)
            if "thinkUs" not in (rd.fieldnames or []):
                sys.exit(f"{a.out} has no 'thinkUs' column (old format). Use a new --out file.")
            done = {row_key(r) for r in rd}
    new_file = not os.path.exists(a.out)

    todo = [c for c in configs
            if (str(c[0]), str(c[1]), c[2], f"{c[3]:.2f}", str(c[4]), str(c[5]), str(c[6]), str(c[7])) not in done]
    est = len(todo) * (a.warmup + a.measure + 3) / 3600
    print(f"{len(todo)} runs to do ({len(configs) - len(todo)} already done), about {est:.1f} h")

    with open(a.out, "a", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(HEADER)
        t0 = time.time()
        for i, (fl, rep, mode, p, t, att, bo, th) in enumerate(todo, 1):
            set_flush(fl)
            res = run_one(a, mode, p, t, att, bo, th)
            if res is None:
                print("run failed, skipping:", mode, p, t); continue
            # Java CSV: mode,p,threads,maxAttempts,backoffUs,thinkUs,commits,failures,retries,thr,p50,p95,p99,check
            w.writerow([fl, rep] + res); f.flush()
            ok = res[-1]
            print(f"[{i}/{len(todo)}] flush={fl} rep={rep} {mode} p={p} T={t} think={th}us "
                  f"-> {res[9]} commits/s, p99={res[12]} ms, check={ok}"
                  f"{'   <-- INVALID' if ok != 'true' else ''}")
    set_flush(1)  # restore default
    print(f"done in {(time.time() - t0) / 3600:.2f} h")


if __name__ == "__main__":
    main()