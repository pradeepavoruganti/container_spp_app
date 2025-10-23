#!/usr/bin/env python3
import argparse, json, os, sys, time
import requests
from requests.packages.urllib3.exceptions import InsecureRequestWarning

# iLO often uses self-signed certs. Keep verify=False only for testing.
requests.packages.urllib3.disable_warnings(InsecureRequestWarning)

SESSION_FILE = ".redfish_session.json"

# ---------- small utils ----------

def dprint(enabled, *args):
    if enabled:
        print("[DEBUG]", *args)

def redfish_url(host, path):
    return path if path.startswith("http") else f"https://{host}{path}"

def auth_headers(token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["X-Auth-Token"] = token
    return h

def save_session(host, token, session_uri):
    data = {"host": host, "token": token, "session_uri": session_uri, "saved_at": int(time.time())}
    with open(SESSION_FILE, "w") as f:
        json.dump(data, f, indent=2)

def load_session(host):
    if not os.path.exists(SESSION_FILE):
        return None
    try:
        with open(SESSION_FILE) as f:
            data = json.load(f)
        if data.get("host") == host and data.get("token") and data.get("session_uri"):
            return data
    except Exception:
        pass
    return None

def get_json(host, token, path, debug=False):
    url = redfish_url(host, path)
    r = requests.get(url, headers=auth_headers(token), verify=False, timeout=30)
    dprint(debug, "GET", url, "->", r.status_code)
    if r.status_code != 200:
        raise RuntimeError(f"GET {url} -> HTTP {r.status_code}: {r.text}")
    return r.json()

def post_json(host, token, path, payload, expect=(200,201,202,204), debug=False):
    url = redfish_url(host, path)
    dprint(debug, "POST", url, "payload:", payload)
    r = requests.post(url, headers=auth_headers(token), json=payload, verify=False, timeout=30)
    dprint(debug, "POST", url, "->", r.status_code, r.text[:200])
    if r.status_code not in expect:
        raise RuntimeError(f"POST {url} -> HTTP {r.status_code}: {r.text}")
    return r

def patch_json(host, token, path, payload, expect=(200,204), debug=False):
    url = redfish_url(host, path)
    dprint(debug, "PATCH", url, "payload:", payload)
    r = requests.patch(url, headers=auth_headers(token), json=payload, verify=False, timeout=30)
    dprint(debug, "PATCH", url, "->", r.status_code, r.text[:200])
    if r.status_code not in expect:
        raise RuntimeError(f"PATCH {url} -> HTTP {r.status_code}: {r.text}")
    return r

# ---------- auth ----------

def login(host, username, password):
    # Try the standard path first, fall back to legacy alias.
    body = {"UserName": username, "Password": password}
    for path in ("/redfish/v1/SessionService/Sessions", "/redfish/v1/Sessions"):
        url = redfish_url(host, path)
        r = requests.post(url, headers=auth_headers(), json=body, verify=False, timeout=30)
        if r.status_code in (200, 201):
            token = r.headers.get("X-Auth-Token")
            session_uri = r.headers.get("Location")
            if token and session_uri:
                return token, session_uri
            raise RuntimeError(f"Login at {path} succeeded but token or session URI missing.")
    raise RuntimeError(f"Login failed: HTTP {r.status_code} {r.text}")

def check_token(host, token):
    try:
        r = requests.get(redfish_url(host, "/redfish/v1/"), headers=auth_headers(token), verify=False, timeout=15)
        return r.status_code == 200
    except Exception:
        return False

# ---------- discovery ----------

def get_first_member_uri(host, token, collection_path, debug=False):
    data = get_json(host, token, collection_path, debug=debug)
    members = data.get("Members") or []
    if not members:
        raise RuntimeError(f"No Members in {collection_path}")
    return members[0].get("@odata.id") or members[0].get("href")

def system_managed_by_manager(host, token, system_uri, debug=False):
    sysj = get_json(host, token, system_uri, debug=debug)
    links = sysj.get("Links") or {}
    mgrs = links.get("ManagedBy") or []
    if not mgrs:
        return None
    return mgrs[0].get("@odata.id") or mgrs[0].get("href")

def find_cd_virtual_media_for_manager(host, token, manager_uri, debug=False):
    vm_coll = f"{manager_uri}/VirtualMedia"
    coll = get_json(host, token, vm_coll, debug=debug)  # 404 will raise here (e.g., RMC)
    for m in coll.get("Members", []):
        vm_uri = m.get("@odata.id") or m.get("href")
        if not vm_uri:
            continue
        v = get_json(host, token, vm_uri, debug=debug)
        media = [mt.lower() for mt in (v.get("MediaTypes") or [])]
        if any(mt in ("cd","dvd","cdrom","dvdrom") for mt in media):
            return vm_uri
    return None

def find_cd_virtual_media_anywhere(host, token, system_uri, debug=False):
    # Prefer the Manager that manages this System (likely the iLO), avoiding RMC.
    mgr = system_managed_by_manager(host, token, system_uri, debug=debug)
    if mgr:
        dprint(debug, "System ManagedBy ->", mgr)
        try:
            vm = find_cd_virtual_media_for_manager(host, token, mgr, debug=debug)
            if vm:
                return vm
        except RuntimeError as e:
            dprint(debug, "Preferred manager had no VirtualMedia:", e)

    # Fallback: scan every Manager, skipping those without VirtualMedia (e.g., RMC)
    man_coll = "/redfish/v1/Managers"
    coll = get_json(host, token, man_coll, debug=debug)
    for m in coll.get("Members", []):
        m_uri = m.get("@odata.id") or m.get("href")
        try:
            vm = find_cd_virtual_media_for_manager(host, token, m_uri, debug=debug)
            if vm:
                return vm
        except RuntimeError as e:
            dprint(debug, f"Skipping {m_uri}: {e}")
            continue

    # Last-ditch: some vendors place VirtualMedia under Systems
    vm_coll = f"{system_uri}/VirtualMedia"
    try:
        coll = get_json(host, token, vm_coll, debug=debug)
        members = coll.get("Members") or []
        if members:
            return members[0].get("@odata.id") or members[0].get("href")
    except RuntimeError:
        pass

    raise RuntimeError("No VirtualMedia device with CD/DVD support found under any Manager/System.")

# ---------- actions ----------

def eject_media(host, token, vm_uri, debug=False):
    post_json(host, token, f"{vm_uri}/Actions/VirtualMedia.EjectMedia", {}, debug=debug)

def insert_media(host, token, vm_uri, iso_url, debug=False):
    payload = {"Image": iso_url, "Inserted": True, "WriteProtected": True}
    post_json(host, token, f"{vm_uri}/Actions/VirtualMedia.InsertMedia", payload, debug=debug)

def set_one_time_boot_cd_or_usbcd(host, token, system_uri, debug=False):
    try:
        patch_json(host, token, system_uri,
                   {"Boot":{"BootSourceOverrideEnabled":"Once","BootSourceOverrideTarget":"Cd"}},
                   debug=debug)
        return "Cd"
    except RuntimeError as e:
        dprint(debug, "Boot 'Cd' failed, trying 'UsbCd':", e)
        patch_json(host, token, system_uri,
                   {"Boot":{"BootSourceOverrideEnabled":"Once","BootSourceOverrideTarget":"UsbCd"}},
                   debug=debug)
        return "UsbCd"

def reboot_system(host, token, system_uri, debug=False):
    post_json(host, token, f"{system_uri}/Actions/ComputerSystem.Reset",
              {"ResetType": "ForceRestart"}, debug=debug)

# ---------- main ----------

def main():
    p = argparse.ArgumentParser(description="Mount ISO as virtual CD on HPE Superdome Flex (iLO/Redfish) and boot from it.")
    p.add_argument("--host", required=True)
    p.add_argument("--user", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--iso", required=True, help="HTTP(S) URL to ISO reachable by the iLO")
    p.add_argument("--no-reboot", action="store_true")
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    try:
        # Reuse/create session
        sess = load_session(args.host)
        if sess and check_token(args.host, sess["token"]):
            token = sess["token"]
            print(f"Reusing saved session token from {SESSION_FILE}")
        else:
            print("Creating new Redfish session...")
            token, session_uri = login(args.host, args.user, args.password)
            save_session(args.host, token, session_uri)
            print(f"Session created and saved to {SESSION_FILE}")

        # Discover system (PartitionX) and locate correct VirtualMedia (avoid RMC)
        system_uri = get_first_member_uri(args.host, token, "/redfish/v1/Systems", debug=args.debug)
        print(f"System: {system_uri}")

        print("Locating a CD/DVD-capable VirtualMedia device for this System…")
        vm_uri = find_cd_virtual_media_anywhere(args.host, token, system_uri, debug=args.debug)
        print(f"Using VirtualMedia device: {vm_uri}")

        # Eject → Insert ISO
        print("Ejecting any existing media…")
        eject_media(args.host, token, vm_uri, debug=args.debug)

        print(f"Inserting ISO: {args.iso}")
        insert_media(args.host, token, vm_uri, args.iso, debug=args.debug)

        # One-time boot
        print("Setting one-time boot to optical media…")
        target = set_one_time_boot_cd_or_usbcd(args.host, token, system_uri, debug=args.debug)
        print(f"Boot override set to: {target}")

        if args.no_reboot:
            print("Done. ISO inserted and one-time boot set. Not rebooting (--no-reboot).")
        else:
            print("Rebooting the system now…")
            reboot_system(args.host, token, system_uri, debug=args.debug)
            print("Reboot requested. The server should boot from the mounted ISO.")
    except Exception as e:
        print(f"ERROR: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()

