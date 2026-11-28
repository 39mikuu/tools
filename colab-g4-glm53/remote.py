"""Run once on a dedicated Colab VM. Only trusted bootstrap runs as root."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
MODEL = Path("/content/glm53-model")
EDGE = Path("/content/glm53-edge")
CF_URL = "https://github.com/cloudflare/cloudflared/releases/download/2026.11.2/cloudflared-linux-amd64"
CF_SHA = "56f13335143ec0e22772963290683a84a04114a35ec64cbc794a4d39ff9bb8cf"
os.umask(0o077)
PROCS = []

def user(name, home):
    # Fail if reused; this launcher is intentionally single-use per VM.
    subprocess.run(["useradd", "--system", "--home-dir", str(home), "--shell", "/usr/sbin/nologin", name], check=True)
    account = pwd.getpwnam(name)
    home.mkdir(mode=0o700)
    os.chown(home, account.pw_uid, account.pw_gid)
    return account

def install(src, dest, account, mode=0o600):
    shutil.copyfile(src, dest)
    dest.chmod(mode)
    os.chown(dest, account.pw_uid, account.pw_gid)

def write(dest, value, account):
    with dest.open("x", encoding="utf-8") as f:
        f.write(value)
    os.chown(dest, account.pw_uid, account.pw_gid)

def run_as(account, args, extra_env=None, background=False, log=None):
    env = {"HOME": account.pw_dir, "USER": account.pw_name, "LOGNAME": account.pw_name,
           "PATH": "/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin",
           "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
           "HF_HOME": account.pw_dir + "/hf"}
    if extra_env:
        env.update(extra_env)
    def drop():
        os.initgroups(account.pw_name, account.pw_gid)
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)
    if background:
        with log.open("xb") as f:
            process = subprocess.Popen(args, env=env, cwd=account.pw_dir, preexec_fn=drop,
                                       stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True)
        PROCS.append(process)
        return process
    with log.open("xb") as f:
        subprocess.run(args, env=env, cwd=account.pw_dir, preexec_fn=drop,
                       stdin=subprocess.DEVNULL, stdout=f, stderr=f, check=True, timeout=5400)

def wait_ready(port, key, process, timeout=600):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError("Service exited; inspect private VM logs")
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/models", headers={"Authorization": "Bearer " + key})
            with urllib.request.urlopen(req, timeout=3) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(2)
    raise RuntimeError("Service readiness timeout")

def main():
    if os.geteuid() != 0:
        raise RuntimeError("Dedicated Colab root kernel required for privilege separation")
    if ROOT.stat().st_mode & 0o077:
        raise RuntimeError("Upload directory is not private")
    payload = ROOT / "secrets.json"
    secrets = json.loads(payload.read_text(encoding="utf-8"))
    payload.unlink()
    opts = json.loads((ROOT / "options.json").read_text(encoding="utf-8"))
    if opts["tier"] not in ("2.51", "3.05", "4.05") or opts["context"] not in (131072, 262144) or not re.fullmatch("[0-9a-f]{40}", opts["revision"]):
        raise ValueError("Invalid model options")
    for name in ("api_key", "maya_key"):
        if not re.fullmatch("[0-9a-f]{64}", secrets[name]):
            raise ValueError("Invalid API key")
    if not re.fullmatch(r"[A-Za-z0-9_+=/-]{40,8192}", secrets["tunnel_token"]):
        raise ValueError("Invalid tunnel token")
    model = user("glm53model", MODEL)
    edge = user("glm53edge", EDGE)
    install(ROOT / "provision.sh", MODEL / "provision.sh", model)
    if (ROOT / "requirements.lock").is_file():
        install(ROOT / "requirements.lock", MODEL / "requirements.lock", model)
    install(ROOT / "gateway.py", EDGE / "gateway.py", edge)
    write(EDGE / "gateway.json", json.dumps({k: secrets[k] for k in ("api_key", "maya_key")}), edge)
    write(EDGE / "tunnel.token", secrets["tunnel_token"], edge)
    # Download without executing, verify release digest before handing to the edge account.
    binary = ROOT / "cloudflared"
    with urllib.request.urlopen(CF_URL, timeout=120) as response, binary.open("xb") as f:
        shutil.copyfileobj(response, f)
    with binary.open("rb") as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != CF_SHA:
            raise RuntimeError("cloudflared release digest mismatch")
    install(binary, EDGE / "cloudflared", edge, 0o700)
    binary.unlink()
    print("Building pinned inference runtime (unprivileged)...", flush=True)
    run_as(model, ["/bin/bash", str(MODEL / "provision.sh"), str(MODEL), opts["tier"], str(opts["context"]), opts["revision"]],
           log=ROOT / "build.log")
    maya = run_as(model, [str(MODEL / "venv/bin/python"), str(MODEL / "maya/serve/server.py"),
                          "--engine", "maya", "--config", str(MODEL / "maya.json"), "--host", "127.0.0.1", "--port", "8090"],
                  extra_env={"MAYA_API_KEY": secrets["maya_key"]}, background=True, log=ROOT / "maya.log")
    wait_ready(8090, secrets["maya_key"], maya)
    gateway = run_as(edge, ["python3", str(EDGE / "gateway.py"), str(EDGE / "gateway.json")],
                     background=True, log=ROOT / "gateway.log")
    wait_ready(8091, secrets["api_key"], gateway, timeout=30)
    tunnel = run_as(edge, [str(EDGE / "cloudflared"), "tunnel", "--no-autoupdate", "run", "--token-file", str(EDGE / "tunnel.token")],
                    background=True, log=ROOT / "cloudflared.log")
    time.sleep(5)
    if tunnel.poll() is not None:
        raise RuntimeError("Tunnel exited")
    print("Services launched; controller will verify HTTPS authentication.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except BaseException:
        for p in reversed(PROCS):
            if p.poll() is None:
                p.terminate()
        print("Remote startup failed. Private logs are in " + str(ROOT), file=sys.stderr)
        raise SystemExit(1)
