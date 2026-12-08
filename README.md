# Optimistic-vs-Pessimistic-Concurrency-Control-in-MySQL-InnoDB
## How to run

### 1. Database setup

Start MySQL and create the database and table:

```bash
mysql -u root -p < schema.sql
```

### 2. Run the benchmark

The Java benchmark can be launched directly:

```bash
java -cp .:mysql-connector-j.jar Bench <mode> <p> <threads> <warmup> <measurement> <max_attempts> <backoff_us> "<database_url>" <user> <password>
```

For example:

```bash
java -cp .:mysql-connector-j.jar Bench atomic 0.5 4 5 10 10 1000 "jdbc:mysql://localhost:3306/bench?useSSL=false&allowPublicKeyRetrieval=true" bench bench

java -cp .:mysql-connector-j.jar Bench optimistic 0.5 4 5 10 10 1000 "jdbc:mysql://localhost:3306/bench?useSSL=false&allowPublicKeyRetrieval=true" bench bench
```

Available modes:
- `optimistic`
- `pessimistic`
- `atomic`

### 3. Run the experiment grid

Example: run the benchmark with flush setting 1, using 1, 4 and 8 workers:

```bash
nohup systemd-inhibit --what=sleep:idle python3 run_grid.py --flush 1 --threads 1 4 8 --reps 5 --warmup 10 --measure 30 > grid.log 2>&1 &
```

The command runs in the background and saves its output to `grid.log`.

### 4. Run individual tests

Example pilot tests with 16 workers and full contention:

```bash
python3 run_grid.py --reps 1 --warmup 5 --measure 10 --threads 16 --ps 1.0 --flush 2 --seed 7 --out pilot4.csv

python3 run_grid.py --reps 1 --warmup 5 --measure 10 --threads 16 --ps 1.0 --flush 1 --seed 7 --out pilot3.csv
```


### 5. Analyze the results

```bash
python3 analyze.py results.csv
```

The analysis scripts generate summary tables and plots from the benchmark CSV files.

## 6. Repository Structure

- `README.md`: Project description and instructions to reproduce the experiments.
- `Final_PPC.pdf`: Final PDF of the paper.
- `PPC/`: Experimental code and supporting files, including:
  - Source code and benchmark scripts.
  - CSV files containing experimental results.
  - Log files from benchmark executions.
  - Figures generated from the experimental data.

The CSV files contain the raw experimental measurements used to produce the figures presented in the paper. The log files provide additional information about individual benchmark runs.
