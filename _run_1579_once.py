import subprocess, sys, os
os.chdir(r"D:\ai_legal_clean")
os.makedirs(r"D:\ai_legal_clean\output", exist_ok=True)
log_path = r"D:\ai_legal_clean\output\run_1579_live.log"
with open(log_path, "w", encoding="utf-8", errors="replace") as log:
    log.write("starting pipeline\n")
    log.flush()
    p = subprocess.Popen(
        [sys.executable, "-u", "run_scrutiny_pipeline.py",
         "--doc", "1579", "--year", "2021",
         "--sro", "Trichy Joint 1", "--sro_id", "20445:1", "--plot", "26"],
        stdout=log,
        stderr=subprocess.STDOUT,
        cwd=r"D:\ai_legal_clean",
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    rc = p.wait()
    log.write("\n[wrapper exit %s]\n" % rc)
    sys.exit(rc)
