from pathlib import Path
from typing import Any, Dict
import yaml
import argparse
import os
import sys
def parse_args():
    p = argparse.ArgumentParser(description="Run app.py for each server in an inventory YAML.")
    p.add_argument(
        "inventory",
        nargs="?",
        default=os.getenv("INVENTORY_FILE", "/app/inventory.yaml"),
        help="Path to inventory YAML (default: $INVENTORY_FILE or /app/inventory.yaml)",
    )
    return p.parse_args()
def load_inventory(path: Path) -> Dict[str, Dict[str, Any]]:
    """
    Loads a YAML inventory file and returns a dictionary like:
      {
        "Server1": {"ilo_host": "10.17.68.186", "user": "admin", ...},
        "Server2": {"ilo_host": "10.17.68.187", ...}
      }
    """
    if not path.exists():
        raise FileNotFoundError(f"Inventory file not found: {path}")

    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML: {e}")

    # Ensure it's a dict of servers
    if not isinstance(raw, dict):
        raise ValueError("Inventory YAML must be a mapping of servers")

    return raw

def run_app_for_server(server_name: str, cfg: Dict[str, Any]) -> int:
    """
    Step-by-step:
      1) Start from current environment
      2) Extract required fields from cfg
      3) Validate required fields
      4) Build child process environment
      5) Launch app.py
      6) Stream output with a server prefix
      7) Return exit code
    """
    import os
    import sys
    import subprocess

    # 1) start from the current environment so PATH, proxies, etc. are preserved
    env = dict(os.environ)

    # 2) pull values from this server's config (cfg)
    ilo_host = str(cfg.get("ilo_host", "") or "")
    ilo_user = str(cfg.get("user", "") or "")
    ilo_password = str(cfg.get("password", "") or "")
    iso_url = str(cfg.get("iso_url", "") or "")

    # 3) validate required fields (do it verbosely; no list comprehensions)
    missing = []
    if not ilo_host:
        missing.append("ILO_HOST")
    if not ilo_user:
        missing.append("ILO_USER")
    if not ilo_password:
        missing.append("ILO_PASSWORD")

    if missing:
        # print which fields are missing and stop this server's run
        print(f"[{server_name}] Missing required fields in inventory: {', '.join(missing)}", file=sys.stderr)
        return 2

    # 4) build the environment for the child process (app.py)
    env["SERVER_NAME"] = server_name
    env["ILO_HOST"] = ilo_host
    env["ILO_USER"] = ilo_user
    env["ILO_PASSWORD"] = ilo_password
    env["SPP_ISO_URL"]=iso_url

    # 5) launch app.py using the current Python interpreter
    print(f"[{server_name}] Launching app.py (host={ilo_host}, user={ilo_user})")
    try:
        proc = subprocess.Popen(
            [sys.executable, "app.py"],   # command
            env=env,                      # child env
            stdout=subprocess.PIPE,       # capture stdout
            stderr=subprocess.STDOUT,     # merge stderr into stdout
            text=True,                    # decode to text lines
            bufsize=1,                    # line-buffered
        )
    except FileNotFoundError as e:
        # app.py not found or python missing (inside container this would be unusual)
        print(f"[{server_name}] ERROR launching app.py: {e}", file=sys.stderr)
        return 127
    except Exception as e:
        print(f"[{server_name}] ERROR launching app.py: {e}", file=sys.stderr)
        return 1

    # 6) stream output line-by-line, prefixing with the server name
    assert proc.stdout is not None  # for type checkers
    for line in proc.stdout:
        print(f"[{server_name}] {line}", end="")

    # wait for process to finish and collect exit code
    proc.wait()
    rc = proc.returncode if proc.returncode is not None else 1
    print(f"[{server_name}] Exit code: {rc}")

    # 7) return exit code to the caller (main loop will aggregate)
    return rc
def main():
    args = parse_args()
    inv_path = Path(args.inventory)
    try:
        inv = load_inventory(inv_path)
    except Exception as e:
        print(f"Failed to load inventory: {e}", file=sys.stderr)
        sys.exit(1)

    overall = 0
    for name, cfg in inv.items():
        rc = run_app_for_server(name, cfg)
        if rc != 0:
            overall = rc
    sys.exit(overall)
# ✅ Example usage
if __name__ == "__main__":
    main()
