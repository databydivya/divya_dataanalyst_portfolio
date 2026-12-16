"""Practice/real packaging of code.zip per SUBMISSION.md.

    python3 code/tools/package_code.py

Stages the contents of code/ in <checkout>/submission-stage/ (so code.zip's root holds README.md,
main.py, agent/, evaluation/evaluation.md ...), leaving out the cache, Python caches, editor files
and any .env. Refuses to zip if a staged file looks like it contains an API key. Builds ../code.zip
with `zip -r ../code.zip .`, lists it, unpacks it into a scratch folder as code/ and runs a
rules-only smoke test (no model calls) against the supplied dataset.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "code"
STAGE = ROOT / "submission-stage"
ZIP = ROOT / "code.zip"
EXCLUDE_DIRS = {"cache", "__pycache__", ".venv", "venv", "node_modules", ".git", ".idea", ".vscode", ".pytest_cache"}
EXCLUDE_FILES = {".env", ".DS_Store"}
KEY = re.compile(rb"AIza[0-9A-Za-z_\-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def main():
    if ZIP.exists():
        aside = ROOT / "code.previous.zip"
        ZIP.replace(aside)
        print(f"moved earlier code.zip aside to {aside.name}")
    if STAGE.exists():
        shutil.rmtree(STAGE)

    def ignore(d, names):
        return [n for n in names if n in EXCLUDE_DIRS or n in EXCLUDE_FILES or n.endswith((".pyc", ".swp"))
                or (n.startswith(".env") and n != ".env.example") or n.endswith(".zip")]

    shutil.copytree(CODE, STAGE, ignore=ignore)
    hits = [p for p in STAGE.rglob("*") if p.is_file() and KEY.search(p.read_bytes())]
    if hits:
        sys.exit(f"refusing to zip: key-like content in {[str(h.relative_to(STAGE)) for h in hits]}")
    subprocess.run(["zip", "-r", "-q", "../code.zip", "."], cwd=STAGE, check=True)
    with zipfile.ZipFile(ZIP) as z:
        names = z.namelist()
    print(f"{ZIP} {ZIP.stat().st_size:,} bytes, {len(names)} entries")
    tops = {}
    for n in names:
        top = n.split("/")[0] + ("/" if "/" in n else "")
        tops[top] = tops.get(top, 0) + 1
    for t, c in sorted(tops.items()):
        print(f"  {t:28s} {c} entr{'y' if c == 1 else 'ies'}")
    must = ["README.md", "main.py", "requirements.txt", ".env.example", "evaluation/evaluation.md",
            "evaluation/usage_report.md", "evaluation/main.py", "agent/llm.py"]
    missing = [m for m in must if m not in names]
    print("required files:", "all present" if not missing else f"MISSING {missing}")
    print("traces/scored:", sum(n.startswith("traces/scored/") and n.endswith(".json") for n in names), "files")
    bad = [n for n in names if n.startswith(("cache/", "dataset/")) or n.endswith(".env") or "__pycache__" in n]
    print("excluded content present:", bad or "none")

    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "code"
        with zipfile.ZipFile(ZIP) as z:
            z.extractall(dest)
        env = dict(os.environ, ORCHESTRATE_DATASET_DIR=str(ROOT / "dataset"), GEMINI_API_KEY="")
        r = subprocess.run([sys.executable, "code/main.py", "--no-ai", "--limit", "5"], cwd=tmp, env=env,
                           capture_output=True, text=True)
        print("smoke test (unpacked copy, rules-only, 5 cases, no calls):",
              "ok" if r.returncode == 0 and "schema check passed" in r.stdout else f"FAILED\n{r.stdout[-800:]}{r.stderr[-800:]}")


if __name__ == "__main__":
    main()
