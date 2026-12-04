import subprocess, sys, os
os.chdir(r"D:\ai_legal_clean")
log_path = r"D:\ai_legal_clean\output\run_8396_live.log"
with open(log_path, "w", encoding="utf-8", errors="replace") as log:
    log.write("starting pipeline\n"); log.flush()
    p = subprocess.Popen(
        [sys.executable, "-u", "run_scrutiny_pipeline.py",
         "--doc", "8396", "--year", "2022",
         "--sro", "Trichy Joint 1", "--sro_id", "20445:1", "--no_browser"],
        stdout=log, stderr=subprocess.STDOUT, cwd=r"D:\ai_legal_clean",
        env={**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"},
    )
    rc = p.wait()
    log.write("\n[wrapper exit %s]\n" % rc)
    sys.exit(rc)
