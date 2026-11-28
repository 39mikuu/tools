# GLM-5.3-Flash on Colab G4 — Cloudflare / authenticated edition

Security-focused fork. **Draft: no live GPU or Cloudflare end-to-end test yet.**
Uses the official Google Colab CLI's authenticated Jupyter execution and upload interfaces;
no SSH, SSH keys, ProxyCommand, local tunnel, or shared /tmp state. The remote inference
server and gateway bind only to loopback. Only the gateway is published through a
dedicated, remotely managed Cloudflare Tunnel.

## Cloudflare setup (one-time, manual)

1. Create a dedicated named tunnel in Cloudflare Zero Trust and publish a dedicated
   hostname such as glm.example.com to HTTP origin **http://127.0.0.1:8091** (not 8090).
   Do not reuse a tunnel with unrelated ingress rules. Do not use a Quick Tunnel.
2. Create a self-hosted Access application for the entire hostname with a Service Auth
   policy and service token; enable Protect with Access on the tunnel origin where
   supported. Configure cache bypass for this hostname; optionally configure WAF/rate
   limits. Avoid logging sensitive request headers. Access is strongly recommended;
   the independent gateway key is always required, even if Access is not configured.
3. Save the named tunnel connector token to a local owner-only file (chmod 600);
   do not paste it into a command, chat, repository, or Jupyter cell. If using Access,
   save its client ID and secret in two separate owner-only files. Do not use the
   connector token as an API key. Rotate secrets if disclosed.

## Prerequisites and deployment

Linux/macOS or WSL, Python 3, authenticated official google-colab-cli with new, exec,
upload, status, stop and sessions commands. Use a fresh dedicated Colab G4 runtime;
do not mount Drive, authenticate GCP in the VM, or share this tunnel with other VMs.
Check the current Colab terms and plan restrictions before running a remote inference
service; this project does not bypass quota or liveness limits.

The pinned Maya commit is 05cb382670ff8cd2f8eb122aecb9b4caaa89d9f0.
The cloudflared Linux x86-64 release and SHA-256 are pinned in remote.py.
The drafter is pinned to a Hugging Face commit; specify the exact 40-character
revision of the chosen MikeRoz model (review its Files and versions / commit first).
No moving model branch is accepted. Model contents and native parsers still require trust.

The launcher does not run apt or install floating packages. The Colab image must
already provide git, cmake, ninja, CUDA nvcc and the required Python modules, or pass
a reviewed, complete, hash-locked binary-wheel requirements file with
--requirements-lock. Missing system tools fail closed. The base image and any
preinstalled packages remain trusted; fully reproducible dependency locking and
model file-level checksum verification are not yet provided.

Example (replace hostname, revision and paths with your own):

    ./start.sh 2.51 --session glm53-test --ctx 131072 \
      --hostname glm.example.com \
      --model-revision YOUR_40_HEX_MODEL_COMMIT \
      --token-file "$HOME/.config/cf/glm-tunnel.token" \
      --access-id-file "$HOME/.config/cf/access-id" \
      --access-secret-file "$HOME/.config/cf/access-secret"

Omit both Access arguments only if not using Access. Quant tiers 2.51 / 3.05 / 4.05
and 131072 / 262144 contexts are supported by the configuration, not yet benchmarked
with this fork. Startup is deliberately single-use, does not retry allocation or
reuse an existing session, and attempts to release a newly created VM on failure.
Interruptions or ambiguous allocation/stop errors require checking Colab manually.
The gateway verifies a random 256-bit key and the backend receives a separate key.
The controller tests missing and wrong keys (401), authenticated model listing (200),
and blocked management route (404) via HTTPS before reporting ready.

API key: read the owner-only local api-key file reported by the launcher.
OpenAI base URL: https://YOUR_HOST/v1; Anthropic base URL: https://YOUR_HOST.
Clients must send Authorization: Bearer KEY or x-api-key: KEY. If Access is enabled,
also send CF-Access-Client-Id and CF-Access-Client-Secret using the client's custom
headers feature. Do not disable TLS verification. No Web UI, model management, or
arbitrary proxy paths are exposed. The gateway allows models, chat/completions,
completions, messages, messages/count_tokens and responses. Streaming is supported
by the proxy design but must be tested with your client. The Anthropic beta=true query on the messages endpoints is allowed; other optional
endpoints and query parameters are intentionally not supported.

## Stop and billing

    ./stop.sh --session glm53-test

A failed stop exits nonzero. Always verify the session is absent from the displayed
session list and check usage; a failed local command or disconnected tunnel is not
proof that the GPU stopped billing. ./tunnel.sh --session glm53-test shows status;
cloudflared handles reconnects internally. No keepalive workaround is added.

## Security boundary

A dedicated non-root model user builds and runs Maya; a separate non-root edge user
runs the gateway and cloudflared. Only the trusted bootstrap runs as root. Remote
secrets are uploaded over the official CLI to a private directory, not embedded in
kernel input or command-line arguments. The CLI/Jupyter transport, Colab VM image,
Cloudflare, and reviewed upstream software are still trusted. Cloudflare terminates
HTTPS and may process requests; this is not end-to-end encryption to Maya. Never
send real provider API credentials, production secrets, or sensitive repositories
to an unreviewed model or agent. An inference endpoint can still return malicious
tool calls; keep local agent permissions enabled.

The gateway caps simultaneous connections and request size; use Cloudflare rate
limits for stronger abuse resistance. No assurance is made against all parser bugs,
DNS/edge configuration errors, cloud administrators, or kernel compromise.
This is a draft migration; test with disposable credentials before real use.

## Offline checks

    python3 -m unittest discover -s . -p 'test_*.py'
    bash -n start.sh stop.sh tunnel.sh provision.sh

Original benchmarks and credits: see upstream ales­ha-pro/tools (original README at
f097202af13ba588b4b2decc556a39de8e8e8dd0). No new performance claims.
