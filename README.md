# os_containers

**os_containers** is a lightweight Docker Compose environment that automates operating-system deployment on **HPE bare‑metal servers** via their **iLO/Redfish** interfaces.
It **only** uses ISO-over-virtual-media via HPE iLO/Redfish (no PXE), sets one-time boot to virtual CD/DVD, and reboots for unattended installs.

---

## ✨ Features
- Two services: **ISO HTTP server** + **Provisioner** (Python)
- HPE iLO (Redfish) virtual media automation
- One‑time boot override + reset
- Unattended install support (Kickstart / Cloud‑Init)
- Declarative YAML inventory
- Dry‑run (`--plan`), retries, logging

---

## 🧰 Layout

```
os_containers/
├─ docker-compose.yml
├─ .env.example
├─ .gitignore
├─ LICENSE
├─ README.md
├─ Makefile
├─ config/
│  ├─ inventory.yaml
│  └─ secrets.yaml.example
├─ isos/                      # put ISOs here
├─ services/
│  └─ provisioner/
│     ├─ Dockerfile
│     ├─ requirements.txt
│     └─ app.py
└─ templates/
   ├─ kickstart/ks.cfg
   └─ cloud-init/user-data
```

---

## 🚀 Quick start

1. Put your ISO in `./isos` (e.g. `ubuntu-24.04.1-live-server-amd64.iso`).  
2. Edit `config/inventory.yaml` and copy `config/secrets.yaml.example` to `config/secrets.yaml`.  
3. `make up` to start the ISO server.  
4. Dry run: `docker compose run --rm provisioner --plan`  
5. Apply: `docker compose run --rm provisioner --apply`

---

## 🔐 Secrets
Create `config/secrets.yaml`:
```yaml
defaults:
  username: "Administrator"
  password: "super-secret"
overrides:
  lab-hpe-01:
    username: "Administrator"
    password: "another-secret"
```

---

## ⚙️ How it works (HPE iLO / Redfish)

1. **InsertMedia**: POST `/redfish/v1/Managers/1/VirtualMedia/CD1/Actions/VirtualMedia.InsertMedia`
2. **One-time boot = CD**: PATCH `/redfish/v1/Systems/1` (BootSourceOverrideTarget = Cd)
3. **Reset**: POST `/redfish/v1/Systems/1/Actions/ComputerSystem.Reset`

The provisioner handles auth, TLS verify (optional), retries, and logs.

---

## 🧯 Troubleshooting
- If media won’t mount, check iLO firmware and permissions.
- Use `--target <name>` to scope one server.
- Use `--verify-tls` if BMC certs are valid.

---

## 🧾 License
MIT
