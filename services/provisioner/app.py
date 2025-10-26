#!/usr/bin/env python3
import os
import sys
import time
import argparse
import requests
from urllib.parse import urlparse
from requests.exceptions import RequestException, SSLError, HTTPError

DEFAULT_TIMEOUT = 15
RETRY_SLEEP = 3
MAX_RETRIES = 5

def die(msg, code=1):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)

def bool_env(name, default=False):
    v = os.getenv(name)
    if v is None:
        return default
    return str(v).lower() in ("1", "true", "yes", "on")

def parse_args():
    p = argparse.ArgumentParser(description="Mount SPP ISO via iLO Redfish Virtual Media, optionally set Boot Once and reboot.")
    p.add_argument("--host", help="iLO hostname or IP (or ILO_HOST)")
    p.add_argument("--user", help="iLO user (or ILO_USER, default Administrator)")
    p.add_argument("--password", help="iLO password (or ILO_PASSWORD)")
    p.add_argument("--iso", help="HTTP(S) URL to ISO (or SPP_ISO_URL)")
    p.add_argument("--insecure", action="store_true", help="Skip TLS verification (or VERIFY_TLS=false)")
    p.add_argument("--boot-once", action="store_true", help="Set BootSourceOverride Once→Cd (or BOOT_ONCE=true)")
    p.add_argument("--reboot", action="store_true", help="Request ForceRestart (or REBOOT=true)")
    p.add_argument("--dry-run", action="store_true", help="Validate only; no changes (or DRY_RUN=true)")
    p.add_argument("--retries", type=int, default=int(os.getenv("RETRIES", MAX_RETRIES)), help="Retry count (default 5)")
    p.add_argument("--retry-sleep", type=int, default=int(os.getenv("RETRY_SLEEP", RETRY_SLEEP)), help="Seconds between retries (default 3)")
    args = p.parse_args()

    # Fill from env if not provided
    args.host      = args.host      or os.getenv("ILO_HOST")
    args.user      = args.user      or os.getenv("ILO_USER", "Administrator")
    args.password  = args.password  or os.getenv("ILO_PASSWORD")
    args.iso       = args.iso       or os.getenv("SPP_ISO_URL")
    verify_tls_env = bool_env("VERIFY_TLS", False)
    boot_once_env  = bool_env("BOOT_ONCE", False)
    reboot_env     = bool_env("REBOOT", False)
    dry_run_env    = bool_env("DRY_RUN", False)

    # Flags override env, env overrides defaults
    args.insecure  = args.insecure or (not verify_tls_env)
    args.boot_once = args.boot_once or boot_once_env
    args.reboot    = args.reboot or reboot_env
    args.dry_run   = args.dry_run or dry_run_env

    missing = [k for k in ("host","password","iso") if not getattr(args,k)]
    if missing:
        die("Missing required: " + ", ".join(missing) + ". Provide via args or env.")

    # Validate ISO URL
    u = urlparse(args.iso)
    if u.scheme not in ("http", "https"):
        die("ISO URL must be http/https accessible to iLO")

    return args

def with_retries(fn, retries, sleep, desc):
    last = None
    for i in range(1, retries+1):
        try:
            return fn()
        except RequestException as e:
            last = e
            if i == retries:
                raise
            time.sleep(sleep)
    # should not reach
    raise last

def rf_get(s, url, timeout):
    return with_retries(lambda: s.get(url, timeout=timeout), s.retries, s.retry_sleep, f"GET {url}")

def rf_post(s, url, json=None, timeout=DEFAULT_TIMEOUT):
    return with_retries(lambda: s.post(url, json=json, timeout=timeout), s.retries, s.retry_sleep, f"POST {url}")

def rf_patch(s, url, json=None, timeout=DEFAULT_TIMEOUT):
    return with_retries(lambda: s.patch(url, json=json, timeout=timeout), s.retries, s.retry_sleep, f"PATCH {url}")

def main():
    args = parse_args()
    base = f"https://{args.host}"
    verify_tls = not args.insecure

    if args.insecure:
        # silence urllib3 warning when user explicitly chose insecure
        requests.packages.urllib3.disable_warnings()  # type: ignore

    try:
        s = requests.Session()
        s.verify = verify_tls
        s.retries = args.retries
        s.retry_sleep = args.retry_sleep

        # --- Login: create Redfish session to get X-Auth-Token ---
        r = s.post(f"{base}/redfish/v1/SessionService/Sessions",
                   json={"UserName": args.user, "Password": args.password},
                   timeout=DEFAULT_TIMEOUT)
        if r.status_code not in (200, 201):
            die(f"Login failed ({r.status_code}): {r.text}")
        token = r.headers.get("X-Auth-Token")
        if not token:
            die("Login succeeded but no X-Auth-Token returned")
        s.headers.update({"X-Auth-Token": token, "Accept": "application/json"})

        # --- Discover Managers → VirtualMedia → a CD/DVD device ---
        mgrs = rf_get(s, f"{base}/redfish/v1/Managers", DEFAULT_TIMEOUT).json()
        members = mgrs.get("Members") or []
        if not members:
            die("No Managers found")
        mgr_uri = members[0]["@odata.id"]  # first manager is fine for iLO
        mgr = rf_get(s, f"{base}{mgr_uri}", DEFAULT_TIMEOUT).json()
        vm_coll_link = (mgr.get("VirtualMedia") or {}).get("@odata.id")
        if not vm_coll_link:
            die("Manager has no VirtualMedia collection")
        vm_coll = rf_get(s, f"{base}{vm_coll_link}", DEFAULT_TIMEOUT).json()
        vm_members = vm_coll.get("Members") or []
        if not vm_members:
            die("No VirtualMedia devices found")

        cd_vm_uri = None
        for m in vm_members:
            v = rf_get(s, f"{base}{m['@odata.id']}", DEFAULT_TIMEOUT).json()
            media_types = set(v.get("MediaTypes") or [])
            if {"CD","DVD"} & media_types:
                cd_vm_uri = v["@odata.id"]
                cd_resource = v
                break
        if not cd_vm_uri:
            die("No VirtualMedia device supports CD/DVD")

        # --- Idempotency: check current state, eject if different ---
        inserted = cd_resource.get("Inserted", False)
        current_image = cd_resource.get("Image")
        actions = cd_resource.get("Actions") or {}
        insert_target = (actions.get("#VirtualMedia.InsertMedia") or {}).get("target")
        eject_target  = (actions.get("#VirtualMedia.EjectMedia") or {}).get("target")
        print(f"Current VM: Inserted={inserted}, Image={current_image}")

        if args.dry_run:
            print("[DRY RUN] Would ensure ISO inserted:", args.iso)
            if args.boot_once:
                print("[DRY RUN] Would set Boot Once → Cd")
            if args.reboot:
                print("[DRY RUN] Would ForceRestart the system")
            return 0

        if inserted and current_image and current_image != args.iso and eject_target:
            print(f"Ejecting different image: {current_image}")
            rf_post(s, f"{base}{eject_target}", timeout=DEFAULT_TIMEOUT)

        # Refresh
        cd_resource = rf_get(s, f"{base}{cd_vm_uri}", DEFAULT_TIMEOUT).json()
        inserted = cd_resource.get("Inserted", False)
        current_image = cd_resource.get("Image")

        if not inserted or current_image != args.iso:
            if not insert_target:
                # Some iLOs don’t include absolute action link; build conventional path
                insert_target = f"{cd_vm_uri}/Actions/VirtualMedia.InsertMedia"
            print(f"Inserting ISO: {args.iso}")
            payload = {"Image": args.iso, "Inserted": True, "WriteProtected": True}
            r = rf_post(s, f"{base}{insert_target}", json=payload, timeout=30)
            if r.status_code not in (200,201,202,204):
                die(f"InsertMedia failed ({r.status_code}): {r.text}")
        else:
            print("Desired ISO already inserted; skipping insert.")

        # --- Optional: Boot Once → Cd ---
        if args.boot_once:
            sys_uri = f"{base}/redfish/v1/Systems/1"
            body = {"Boot": {"BootSourceOverrideTarget": "Cd", "BootSourceOverrideEnabled": "Once"}}
            print("Setting Boot Once → Cd…")
            rf_patch(s, sys_uri, json=body, timeout=DEFAULT_TIMEOUT)

        # --- Optional: Reboot ---
        if args.reboot:
            sys_uri = f"{base}/redfish/v1/Systems/1"
            sys_res = rf_get(s, sys_uri, DEFAULT_TIMEOUT).json()
            reset_target = (sys_res.get("Actions") or {}).get("#ComputerSystem.Reset", {}).get("target")
            if not reset_target:
                die("Reset action not available on system resource")
            print("Issuing ForceRestart…")
            rf_post(s, reset_target, json={"ResetType": "ForceRestart"}, timeout=DEFAULT_TIMEOUT)

        print("✅ Done.")
        return 0

    except SSLError as e:
        die(f"TLS verification failed (self-signed cert?). Use --insecure or install CA. Details: {e}")
    except HTTPError as e:
        try: body = e.response.json()
        except Exception: body = e.response.text
        die(f"HTTP {e.response.status_code}: {body}")
    except RequestException as e:
        die(f"Network/HTTP error: {e}")
    except Exception as e:
        die(f"Unexpected error: {e}")

if __name__ == "__main__":
    sys.exit(main())
