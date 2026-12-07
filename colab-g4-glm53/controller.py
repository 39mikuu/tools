"""Local controller. Secrets are uploaded as files, never inserted into Jupyter code."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
CLI = os.environ.get("COLAB_BIN", "colab")
os.umask(0o077)

def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("State directory must be owned by you, not a symlink, mode 0700: " + str(path))
    return path

def private_read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Secret file must be owned by you, mode 0600")
        return f.read(65536).strip()

def cli(*args, **kwargs):
    return subprocess.run([CLI, *args], check=True, **kwargs)

def session_name(value):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", value):
        raise argparse.ArgumentTypeError("Invalid session name")
    return value

def hostname(value):
    if len(value) > 253 or not re.fullmatch(r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}", value):
        raise argparse.ArgumentTypeError("Use a dedicated DNS hostname, not a URL")
    return value.lower()

def revision(value):
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise argparse.ArgumentTypeError("An exact 40-character Hugging Face commit is required")
    return value

def state_dir(session):
    return private_dir(Path.home() / ".config" / "colab-g4-glm53") / session

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def probe(host, key, access):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    def call(path, headers):
        req = urllib.request.Request("https://" + host + path, headers=headers)
        try:
            with opener.open(req, timeout=15) as response:
                return response.status, response.read(65536), response.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(4096), e.headers
    status, _, _ = call("/v1/models", access)
    if status != 401:
        raise RuntimeError("Gateway did not return 401 for a missing API key")
    status, _, _ = call("/v1/models", {**access, "Authorization": "Bearer " + secrets.token_hex(32)})
    if status != 401:
        raise RuntimeError("Gateway did not reject a wrong API key")
    headers = {**access, "Authorization": "Bearer " + key}
    status, body, _ = call("/v1/models", headers)
    if status != 200 or not isinstance(json.loads(body).get("data"), list):
        raise RuntimeError("Authenticated model listing failed")
    status, _, _ = call("/settings", headers)
    if status != 404:
        raise RuntimeError("Management route was not blocked")

def start(a):
    token = private_read(a.token_file)
    if not re.fullmatch(r"[A-Za-z0-9_+=/-]{40,8192}", token):
        raise ValueError("Invalid named tunnel token")
    access = {}
    if bool(a.access_id_file) != bool(a.access_secret_file):
        raise ValueError("Both Access credential files are required")
    if a.access_id_file:
        access = {"CF-Access-Client-Id": private_read(a.access_id_file),
                  "CF-Access-Client-Secret": private_read(a.access_secret_file)}
        if any(not re.fullmatch(r"[A-Za-z0-9._-]{1,512}", v) for v in access.values()):
            raise ValueError("Invalid Access service credential")
    state = state_dir(a.session)
    state.mkdir(mode=0o700, exist_ok=False)
    key = secrets.token_hex(32)
    with (state / "api-key").open("x", encoding="utf-8") as f:
        f.write(key + "\n")
    remote = "/content/.glm53-" + secrets.token_hex(16)
    with (state / "state.json").open("x", encoding="utf-8") as f:
        json.dump({"session": a.session, "hostname": a.hostname, "remote": remote}, f)
    created = False
    success = False
    try:
        # No auto-reuse or retry. Refuse a session name already known to Colab.
        cli("sessions", stdout=subprocess.DEVNULL)
        existing = subprocess.run([CLI, "status", "-s", a.session],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if existing.returncode == 0:
            raise RuntimeError("Session already exists; choose a new name")
        cli("new", "-s", a.session, "--gpu", "G4", env={**os.environ, "COLAB_CLI_ASSIGN_RETRIES": "0"})
        created = True
        # This code contains only a random path, no credentials.
        cli("exec", "-s", a.session, input="import os\nos.mkdir(" + repr(remote) + ", 0o700)\n", text=True)
        with tempfile.TemporaryDirectory(prefix="glm53-", dir=state) as temp:
            payload = Path(temp) / "secrets.json"
            payload.write_text(json.dumps({"api_key": key, "maya_key": secrets.token_hex(32), "tunnel_token": token}), encoding="utf-8")
            payload.chmod(0o600)
            options = Path(temp) / "options.json"
            options.write_text(json.dumps({"tier": a.tier, "context": a.ctx, "revision": a.model_revision}), encoding="utf-8")
            uploads = [(HERE / n, n) for n in ("remote.py", "provision.sh", "gateway.py")]
            uploads += [(payload, "secrets.json"), (options, "options.json")]
            if a.requirements_lock:
                uploads.append((a.requirements_lock, "requirements.lock"))
            for path, name in uploads:
                cli("upload", "-s", a.session, str(path), remote + "/" + name)
        code = "import subprocess\nsubprocess.run(['python3', " + repr(remote + "/remote.py") + "], check=True)\n"
        cli("exec", "-s", a.session, input=code, text=True)
        for _ in range(30):
            try:
                probe(a.hostname, key, access)
                break
            except (OSError, ValueError, RuntimeError):
                time.sleep(4)
        else:
            raise RuntimeError("External authentication or connectivity check failed")
        success = True
        print("OpenAI base URL: https://" + a.hostname + "/v1")
        print("Anthropic base URL: https://" + a.hostname)
        print("API key file:", state / "api-key")
        print("Stop: ./stop.sh --session " + a.session)
    finally:
        if created and not success:
            print("Startup failed; stopping newly allocated session.", file=sys.stderr)
            try:
                cli("stop", "-s", a.session)
                cli("sessions")
            except (OSError, subprocess.CalledProcessError):
                print("STOP NOT VERIFIED. Check Colab sessions and billing immediately.", file=sys.stderr)
        elif not created and not success:
            print("No successful allocation recorded. If allocation was interrupted, check Colab sessions.", file=sys.stderr)

def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("tier", choices=["2.51", "3.05", "4.05"], default="2.51", nargs="?")
    s.add_argument("--ctx", type=int, choices=[131072, 262144], default=131072)
    s.add_argument("--session", type=session_name, default="glm53-" + secrets.token_hex(4))
    s.add_argument("--hostname", type=hostname, required=True)
    s.add_argument("--model-revision", type=revision, required=True)
    s.add_argument("--token-file", type=Path, required=True)
    s.add_argument("--requirements-lock", type=Path)
    s.add_argument("--access-id-file", type=Path)
    s.add_argument("--access-secret-file", type=Path)
    for cmd in ("stop", "status"):
        q = sub.add_parser(cmd)
        q.add_argument("--session", type=session_name, required=True)
    a = p.parse_args()
    if a.cmd == "start":
        if a.requirements_lock and not a.requirements_lock.is_file():
            p.error("Requirements lock not found")
        start(a)
    elif a.cmd == "stop":
        cli("stop", "-s", a.session)
        cli("sessions")
        cli("usage")
        print("Confirm that the named session is absent from the list above.")
    else:
        cli("status", "-s", a.session)
        cli("usage")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, KeyboardInterrupt) as e:
        print("Operation failed: " + type(e).__name__, file=sys.stderr)
        sys.exit(1)
