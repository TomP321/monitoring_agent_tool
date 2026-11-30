# Shells opened in the sandbox (docker exec -it ... bash -l) land inside its desktop session: same display,
# same session bus, same attached accounts as the agents.
_sandbox_env="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/sandbox.env"
[ -r "$_sandbox_env" ] && . "$_sandbox_env"
unset _sandbox_env
