#!/usr/bin/env python3
import argparse
import sys
import requests
from requests.exceptions import RequestException

def die(msg, code=1):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)

def main():
    p = argparse.ArgumentParser(description="Mount (insert) a CD/DVD ISO via Redfish Virtual Media on HPE ProLiant (iLO).")
    p.add_argument("--host", required=True, help="iLO hostname or IP (e.g., 10.0.0.5)")
    p.add_argument("--user", required=True, help="iLO username")
    p.add_argument("--password", required=True, help="iLO password")
    p.add_argument("--iso", required=True, help="URL to ISO to mount (http/https)")
    p.add_argument("--insecure", action="store_true", help="Skip TLS verification for self-signed iLO certs")
    args = p.parse_args()

    base = f"https://{args.host}"
    verify_tls = not args.insecure

    # Quiet the InsecureRequestWarning if user chose --insecure
    if args.insecure:
        requests.packages.urllib3.disable_warnings()  # type: ignore

    try:
        with requests.Session() as s:
            # Create Redfish session (X-Auth-Token)
            resp = s.post(
                f"{base}/redfish/v1/SessionService/Sessions",
                json={"UserName": args.user, "Password": args.password},
                verify=verify_tls,
                timeout=15,
            )
            if resp.status_code not in (200, 201):
                die(f"Login failed ({resp.status_code}): {resp.text}")

            token = resp.headers.get("X-Auth-Token")
            if not token:
                die("No X-Auth-Token received from iLO")

            s.headers.update({"X-Auth-Token": token})

            # Find a Manager
            mgrs = s.get(f"{base}/redfish/v1/Managers", verify=verify_tls, timeout=15).json()
            members = mgrs.get("Members") or []
            if not members:
                die("No Managers found in Redfish")

            # Use the first Manager
            mgr_id = members[0]["@odata.id"]
            mgr = s.get(f"{base}{mgr_id}", verify=verify_tls, timeout=15).json()

            # Follow link to VirtualMedia collection
            vm_coll_link = (mgr.get("VirtualMedia") or {}).get("@odata.id")
            if not vm_coll_link:
                die("Manager has no VirtualMedia collection")

            vm_coll = s.get(f"{base}{vm_coll_link}", verify=verify_tls, timeout=15).json()
            vm_members = vm_coll.get("Members") or []
            if not vm_members:
                die("No VirtualMedia devices found")

            # Find the first device that supports CD or DVD
            cd_vm_link = None
            for m in vm_members:
                v = s.get(f"{base}{m['@odata.id']}", verify=verify_tls, timeout=15).json()
                media_types = set((v.get("MediaTypes") or []))
                if {"CD", "DVD"} & media_types:
                    cd_vm_link = v["@odata.id"]
                    break

            if not cd_vm_link:
                die("No VirtualMedia device found that supports CD/DVD")

            # Call InsertMedia action
            insert_action = f"{base}{cd_vm_link}/Actions/VirtualMedia.InsertMedia"
            payload = {
                "Image": args.iso,
                "Inserted": True,
                "WriteProtected": True
                # For some iLOs you can also include:
                # "TransferMethod": "Stream" or "Upload",
                # "Oem": {"Hpe": {"BootOnNextServerReset": True}}
            }
            r = s.post(insert_action, json=payload, verify=verify_tls, timeout=30)
            if r.status_code not in (200, 201, 202, 204):
                die(f"InsertMedia failed ({r.status_code}): {r.text}")

            print("✅ ISO mounted to Virtual Media successfully.")
            # Optional: set one-time boot to CD/DVD (uncomment if you need it)
            # sys_uri = f"{base}/redfish/v1/Systems/1"
            # s.patch(sys_uri, json={"Boot": {"BootSourceOverrideTarget": "Cd", "BootSourceOverrideEnabled": "Once"}},
            #         verify=verify_tls, timeout=15)

            # Optional: to unmount later:
            # eject_action = f"{base}{cd_vm_link}/Actions/VirtualMedia.EjectMedia"
            # s.post(eject_action, verify=verify_tls, timeout=15)

    except RequestException as e:
        die(f"Network/HTTP error: {e}")
    except Exception as e:
        die(f"Unexpected error: {e}")

if __name__ == "__main__":
    main()

