# skyard 0.28: bin/skyard is a loader for lib/skyard/*.py (one namespace); parts must be root's when run as root
import os, shutil, subprocess, sys, tempfile
here = os.path.dirname(os.path.abspath(sys.argv[0]))
repo = os.path.dirname(here)
from importlib.machinery import SourceFileLoader
A = SourceFileLoader("skyard", os.path.join(repo, "bin", "skyard")).load_module()
print("parts:", len(A.PARTS), "| every part exists:", all(os.path.isfile(os.path.join(repo, "lib", "skyard", p + ".py")) for p in A.PARTS))
print("no stray parts:", sorted(f[:-3] for f in os.listdir(os.path.join(repo, "lib", "skyard")) if f.endswith(".py")) == sorted(A.PARTS))
print("one namespace:", all(hasattr(A, n) for n in ("load_config", "run_deploy", "SkyardUI", "build_parser", "main")))
print("deploy engine in deploy.py:", A.run_deploy.__code__.co_filename.endswith("lib/skyard/deploy.py"),
      "| start_service too:", A.start_service.__code__.co_filename.endswith("deploy.py"))
if os.geteuid() != 0:
    print("(not root: the ownership check is skipped)")
else:
    d = tempfile.mkdtemp()
    shutil.copytree(os.path.join(repo, "bin"), f"{d}/bin"); shutil.copytree(os.path.join(repo, "lib"), f"{d}/lib")
    for root, dirs, files in os.walk(d):
        for n in dirs + files:
            os.chown(os.path.join(root, n), 0, 0)
    os.chmod(d, 0o755)
    ok = subprocess.run([sys.executable, "-I", f"{d}/bin/skyard", "--version"], capture_output=True, text=True)
    print("root-owned parts run:", ok.returncode == 0, ok.stdout.strip() == f"skyard {A.VERSION}")
    os.chmod(f"{d}/lib/skyard/deploy.py", 0o664)
    bad = subprocess.run([sys.executable, "-I", f"{d}/bin/skyard", "--version"], capture_output=True, text=True)
    print("group-writable part refused:", bad.returncode != 0, "refusing to run" in bad.stderr)
    os.chmod(f"{d}/lib/skyard/deploy.py", 0o644); os.chown(f"{d}/lib/skyard/cli.py", 1000, 1000)
    bad = subprocess.run([sys.executable, "-I", f"{d}/bin/skyard", "--version"], capture_output=True, text=True)
    print("part of another user refused:", bad.returncode != 0)
    os.chown(f"{d}/lib/skyard/cli.py", 0, 0); os.chmod(f"{d}/lib/skyard", 0o777)
    bad = subprocess.run([sys.executable, "-I", f"{d}/bin/skyard", "--version"], capture_output=True, text=True)
    print("writable folder refused:", bad.returncode != 0)
    shutil.rmtree(d)
