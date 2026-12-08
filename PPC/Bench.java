import java.sql.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import java.util.concurrent.locks.LockSupport;

/**
 * Usage:
 *   java -cp .:mysql-connector-j.jar Bench <mode> <p> <threads> <warmupSec> <measureSec>
 *        [maxAttempts=10] [baseBackoffUs=1000] [url] [user] [password]
 *   mode = optimistic | pessimistic | atomic
 *   p    = probability (0..1) of targeting the hot product (id 1)
 *
 * Output: one CSV line (see HEADER).
 */
public class Bench {
    static final String HEADER =
        "mode,p,threads,maxAttempts,backoffUs,thinkUs,commits,failures,retries,throughput,p50_ms,p95_ms,p99_ms,check_ok";
    static final int PRODUCTS = 1000, HOT_ID = 1;
    static final long INITIAL_STOCK = 1_000_000_000L;

    static String mode, url = "jdbc:mysql://localhost:3306/bench?useSSL=false&allowPublicKeyRetrieval=true",
                  user = "root", pass = "";
    static double p;
    static int maxAttempts = 10;
    static long baseBackoffUs = 1000;
    static long thinkUs = 0;   // simulated application work between read and write (optimistic/pessimistic only)

    // global counters (all phases, used for the correctness check)
    static final AtomicLong allCommits = new AtomicLong();

    static class Stats {            // per-thread, no sharing during the run
        long[] lat = new long[1 << 16]; int n = 0;
        long commits, failures, retries;
        void addLatency(long ns) {
            if (n == lat.length) lat = Arrays.copyOf(lat, n * 2);
            lat[n++] = ns;
        }
    }

    public static void main(String[] a) throws Exception {
        mode = a[0]; p = Double.parseDouble(a[1]);
        int threads = Integer.parseInt(a[2]);
        long warmupNs = (long) (Double.parseDouble(a[3]) * 1e9);
        long measureNs = (long) (Double.parseDouble(a[4]) * 1e9);
        if (a.length > 5) maxAttempts = Integer.parseInt(a[5]);
        if (a.length > 6) baseBackoffUs = Long.parseLong(a[6]);
        if (a.length > 7) url = a[7];
        if (a.length > 8) user = a[8];
        if (a.length > 9) pass = a[9];
        if (a.length > 10) thinkUs = Long.parseLong(a[10]);

        resetTable();

        long start = System.nanoTime() + 500_000_000L;   // common start
        long mStart = start + warmupNs, mEnd = mStart + measureNs;
        Stats[] stats = new Stats[threads];
        Thread[] ts = new Thread[threads];
        for (int i = 0; i < threads; i++) {
            final int id = i;
            stats[i] = new Stats();
            ts[i] = new Thread(() -> worker(id, start, mStart, mEnd, stats[id]));
            ts[i].start();
        }
        for (Thread t : ts) t.join();

        long commits = 0, failures = 0, retries = 0, total = 0;
        for (Stats s : stats) { commits += s.commits; failures += s.failures; retries += s.retries; total += s.n; }
        long[] all = new long[(int) total]; int k = 0;
        for (Stats s : stats) { System.arraycopy(s.lat, 0, all, k, s.n); k += s.n; }
        Arrays.sort(all);

        boolean ok = checkStock();
        double thr = commits / (measureNs / 1e9);

        // ---- human-readable summary (stderr), CSV stays on stdout for scripts ----
        long attempted = commits + failures;
        double mean = 0;
        for (long v : all) mean += v;
        mean = all.length == 0 ? Double.NaN : mean / all.length / 1e6;
        double max = all.length == 0 ? Double.NaN : all[all.length - 1] / 1e6;
        System.err.printf(Locale.ROOT,
            "%n=== Configuration ===%n" +
            "approach        : %s%n" +
            "contention p    : %.0f%% of transactions target the hot product%n" +
            "workers         : %d%n" +
            "retry policy    : max %d attempts, base backoff %d us (optimistic only)%n" +
            "window          : %.0f s warm-up + %.0f s measured%n" +
            "%n=== Results (measurement window only) ===%n" +
            "committed       : %d transactions%n" +
            "throughput      : %.1f commits/s%n" +
            "failed          : %d (%.2f%% of attempted; gave up after max attempts)%n" +
            "retries         : %d total, %.2f per committed transaction%n" +
            "latency (ms)    : mean %.2f | p50 %.2f | p95 %.2f | p99 %.2f | max %.2f%n" +
            "                  (per transaction, from first attempt to commit, retries included)%n" +
            "%n=== Correctness ===%n" +
            "final stock check: %s%n%n",
            mode, p * 100, threads, maxAttempts, baseBackoffUs,
            warmupNs / 1e9, measureNs / 1e9,
            commits, thr,
            failures, attempted == 0 ? 0.0 : 100.0 * failures / attempted,
            retries, commits == 0 ? 0.0 : (double) retries / commits,
            mean, pct(all, 50), pct(all, 95), pct(all, 99), max,
            ok ? "OK (stock = initial - commits)" : "MISMATCH, results are invalid");

        System.out.println(HEADER);
        System.out.printf(Locale.ROOT, "%s,%.2f,%d,%d,%d,%d,%d,%d,%d,%.1f,%.3f,%.3f,%.3f,%b%n",
            mode, p, threads, maxAttempts, baseBackoffUs, thinkUs, commits, failures, retries, thr,
            pct(all, 50), pct(all, 95), pct(all, 99), ok);
    }

    static double pct(long[] sorted, double q) {
        if (sorted.length == 0) return Double.NaN;
        int idx = (int) Math.min(sorted.length - 1, Math.ceil(q / 100.0 * sorted.length) - 1);
        return sorted[Math.max(0, idx)] / 1e6;
    }

    static Connection connect() throws SQLException {
        Connection c = DriverManager.getConnection(url, user, pass);
        c.setAutoCommit(false);
        c.setTransactionIsolation(Connection.TRANSACTION_REPEATABLE_READ);
        return c;
    }

    static void resetTable() throws SQLException {
        try (Connection c = connect(); Statement s = c.createStatement()) {
            s.executeUpdate("UPDATE inventory SET stock=" + INITIAL_STOCK + ", version=0");
            c.commit();
        }
    }

    // correctness: total decrements in the DB must equal committed transactions
    static boolean checkStock() throws SQLException {
        try (Connection c = connect(); Statement s = c.createStatement();
             ResultSet r = s.executeQuery("SELECT SUM(stock) FROM inventory")) {
            r.next();
            long expected = INITIAL_STOCK * PRODUCTS - allCommits.get();
            return r.getLong(1) == expected;
        }
    }

    static void worker(int id, long start, long mStart, long mEnd, Stats st) {
        ThreadLocalRandom rnd = ThreadLocalRandom.current();
        try (Connection c = connect()) {
            while (System.nanoTime() < start) Thread.onSpinWait();
            PreparedStatement sel = c.prepareStatement("SELECT stock, version FROM inventory WHERE id=?");
            PreparedStatement selLock = c.prepareStatement("SELECT stock, version FROM inventory WHERE id=? FOR UPDATE");
            PreparedStatement updOpt = c.prepareStatement(
                "UPDATE inventory SET stock=?, version=version+1 WHERE id=? AND version=?");
            PreparedStatement updPes = c.prepareStatement(
                "UPDATE inventory SET stock=?, version=version+1 WHERE id=?");
            PreparedStatement updAtomic = c.prepareStatement(
                "UPDATE inventory SET stock=stock-1 WHERE id=?");

            long now;
            while ((now = System.nanoTime()) < mEnd) {
                int pid = rnd.nextDouble() < p ? HOT_ID : 2 + rnd.nextInt(PRODUCTS - 1);
                long t0 = System.nanoTime();
                int attempts = 0;
                boolean done = false;
                while (!done && attempts < maxAttempts) {
                    attempts++;
                    try {
                        switch (mode) {
                            case "optimistic" -> {
                                sel.setInt(1, pid);
                                long stock, ver;
                                try (ResultSet r = sel.executeQuery()) { r.next(); stock = r.getLong(1); ver = r.getLong(2); }
                                think();
                                updOpt.setLong(1, stock - 1); updOpt.setInt(2, pid); updOpt.setLong(3, ver);
                                if (updOpt.executeUpdate() == 1) { c.commit(); done = true; }
                                else { c.rollback(); backoff(attempts, rnd); }   // new transaction on retry
                            }
                            case "pessimistic" -> {
                                selLock.setInt(1, pid);
                                long stock;
                                try (ResultSet r = selLock.executeQuery()) { r.next(); stock = r.getLong(1); }
                                think();
                                updPes.setLong(1, stock - 1); updPes.setInt(2, pid);
                                updPes.executeUpdate(); c.commit(); done = true;
                            }
                            default -> {   // atomic
                                updAtomic.setInt(1, pid);
                                updAtomic.executeUpdate(); c.commit(); done = true;
                            }
                        }
                    } catch (SQLException e) {   // deadlock (1213) / lock wait timeout (1205)
                        try { c.rollback(); } catch (SQLException ignored) {}
                        if (e.getErrorCode() != 1213 && e.getErrorCode() != 1205) throw e;
                        if (mode.equals("optimistic")) backoff(attempts, rnd);
                    }
                }
                long t1 = System.nanoTime();
                if (done) allCommits.incrementAndGet();
                // count only operations fully inside the measurement window
                if (t0 >= mStart && t1 <= mEnd) {
                    st.retries += attempts - 1;
                    if (done) { st.commits++; st.addLatency(t1 - t0); } else st.failures++;
                }
            }
        } catch (SQLException e) {
            throw new RuntimeException(e);
        }
    }

    // simulated application logic between the read and the write
    static void think() {
        if (thinkUs > 0) LockSupport.parkNanos(thinkUs * 1000);
    }

    // exponential backoff with full jitter
    static void backoff(int attempt, ThreadLocalRandom rnd) {
        if (baseBackoffUs <= 0) return;
        long maxUs = baseBackoffUs << Math.min(attempt - 1, 10);
        LockSupport.parkNanos(rnd.nextLong(maxUs + 1) * 1000);
    }
}