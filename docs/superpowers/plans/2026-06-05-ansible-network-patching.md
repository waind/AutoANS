# Ansible Network Patching Server — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy AWX and NetBox on an Ubuntu server to automate Cisco IOS/IOS-XE and NX-OS firmware upgrades via SSH, with live device inventory from NetBox.

**Architecture:** NetBox (Docker Compose) is the device source of truth and provides dynamic inventory to AWX. AWX (k3s + AWX Operator) runs Ansible playbooks that SSH into Cisco devices, SCP firmware images, and manage the full upgrade lifecycle including pre-flight checks, MD5 verification, boot statement update, reload, and post-upgrade confirmation. Playbooks live in a local Git repository on Ubuntu and are cloned by AWX automatically.

**Tech Stack:** Ubuntu 22.04 LTS, Docker 24+ / Docker Compose v2, k3s (lightweight Kubernetes), AWX Operator, netbox-community/netbox-docker, Ansible collections: `cisco.ios`, `cisco.nxos`, `netbox.netbox`, `ansible.netcommon`, `ansible.utils`. Ansible Vault for secrets.

**Execution context:** Unless noted, all shell commands run **on the Ubuntu server** (SSH in from Windows first: `ssh ubuntu@<UBUNTU_IP>`). Tasks 7–13 involve writing files **in this repository** on your Windows machine (or directly on Ubuntu).

---

## File Map

Files created in this repository (deploy to Ubuntu via git):

```
playbooks/network-patching/
├── site.yml
├── upgrade_ios.yml
├── upgrade_nxos.yml
├── preflight_check.yml
├── collections/
│   └── requirements.yml
├── inventory/
│   └── netbox.yml
└── group_vars/
    ├── ios/
    │   ├── vars.yml
    │   └── vault.yml          # ansible-vault encrypted
    └── nxos/
        ├── vars.yml
        └── vault.yml          # ansible-vault encrypted
```

Files created on Ubuntu server:

```
/opt/netbox/                   # netbox-docker clone
/opt/awx/
├── vault-pass                 # mode 600, Ansible Vault password
└── kustomization/             # AWX Operator kustomize config
/opt/firmware/
├── ios/                       # Cisco IOS/IOS-XE .bin images
└── nxos/                      # Cisco NX-OS .bin images
/opt/git/
└── network-patching.git/      # bare git repo (served via git daemon)
```

---

## Phase 1 — Ubuntu Prerequisites

### Task 1: Verify system requirements and install Docker

**Files:** none (Ubuntu shell commands only)

- [ ] **Step 1: Verify RAM and disk**

```bash
free -h
df -h /
```

Expected: At least 8 GB RAM, 40 GB+ free on `/`. If less, resolve before continuing.

- [ ] **Step 2: Verify Ubuntu version**

```bash
lsb_release -a
```

Expected: `Ubuntu 22.04 LTS`. If 20.04, the plan still works but package names may differ.

- [ ] **Step 3: Update package index**

```bash
sudo apt-get update -y
```

- [ ] **Step 4: Install Docker prerequisites**

```bash
sudo apt-get install -y ca-certificates curl gnupg lsb-release git
```

- [ ] **Step 5: Add Docker GPG key and repository**

```bash
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
```

- [ ] **Step 6: Install Docker Engine and Compose plugin**

```bash
sudo apt-get update -y
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

- [ ] **Step 7: Add your user to the docker group (avoids sudo for docker commands)**

```bash
sudo usermod -aG docker $USER
newgrp docker
```

- [ ] **Step 8: Verify Docker is running**

```bash
docker --version
docker compose version
docker run --rm hello-world
```

Expected output includes: `Docker version 24+`, `Docker Compose version v2+`, and `Hello from Docker!`

- [ ] **Step 9: Enable Docker to start on boot**

```bash
sudo systemctl enable docker
sudo systemctl enable containerd
```

- [ ] **Step 10: Commit nothing (no repo changes yet)**

---

### Task 2: Install k3s (lightweight Kubernetes for AWX)

**Files:** none (Ubuntu shell commands only)

- [ ] **Step 1: Install k3s**

```bash
curl -sfL https://get.k3s.io | sh -
```

Expected: k3s installs and starts automatically. Takes 1–2 minutes.

- [ ] **Step 2: Verify k3s is running**

```bash
sudo k3s kubectl get nodes
```

Expected:
```
NAME       STATUS   ROLES                  AGE   VERSION
ubuntu     Ready    control-plane,master   1m    v1.x.x+k3s1
```

- [ ] **Step 3: Set KUBECONFIG so you don't need sudo for kubectl**

```bash
mkdir -p ~/.kube
sudo cp /etc/rancher/k3s/k3s.yaml ~/.kube/config
sudo chown $USER:$USER ~/.kube/config
echo 'export KUBECONFIG=~/.kube/config' >> ~/.bashrc
source ~/.bashrc
```

- [ ] **Step 4: Verify kubectl works without sudo**

```bash
kubectl get nodes
```

Expected: Same output as Step 2.

- [ ] **Step 5: Install kustomize (used to deploy AWX Operator)**

```bash
curl -s "https://raw.githubusercontent.com/kubernetes-sigs/kustomize/master/hack/install_kustomize.sh" | bash
sudo mv kustomize /usr/local/bin/
kustomize version
```

Expected: `v5.x.x`

---

### Task 3: Create directory structure and Vault password file

**Files:** none (Ubuntu shell commands only)

- [ ] **Step 1: Create all required directories**

```bash
sudo mkdir -p /opt/firmware/ios /opt/firmware/nxos
sudo mkdir -p /opt/git
sudo mkdir -p /opt/awx/kustomization
sudo chown -R $USER:$USER /opt/firmware /opt/git /opt/awx
```

- [ ] **Step 2: Create the Ansible Vault password file**

```bash
# Replace 'YourStrongVaultPassword' with a real password (no spaces)
echo 'YourStrongVaultPassword' | sudo tee /opt/awx/vault-pass > /dev/null
sudo chmod 600 /opt/awx/vault-pass
sudo chown root:root /opt/awx/vault-pass
```

Write down this password — you will need it when running `ansible-vault` to encrypt/decrypt vault.yml files.

- [ ] **Step 3: Verify permissions**

```bash
ls -la /opt/awx/vault-pass
```

Expected: `-rw------- 1 root root`

---

## Phase 2 — NetBox

### Task 4: Deploy NetBox via Docker Compose

**Files:** `/opt/netbox/` on Ubuntu

- [ ] **Step 1: Clone the netbox-docker repository**

```bash
cd /opt
git clone -b release https://github.com/netbox-community/netbox-docker.git netbox
cd /opt/netbox
```

- [ ] **Step 2: Create the docker-compose override file to set your local port**

```bash
cat > /opt/netbox/docker-compose.override.yml << 'EOF'
services:
  netbox:
    ports:
      - "8000:8080"
EOF
```

- [ ] **Step 3: Generate a random SECRET_KEY for NetBox**

```bash
cat /dev/urandom | tr -dc 'a-zA-Z0-9' | fold -w 50 | head -n 1
```

Copy this value — you'll need it in the next step.

- [ ] **Step 4: Create the NetBox environment file**

```bash
cp /opt/netbox/env/netbox.env.example /opt/netbox/env/netbox.env
```

Edit `/opt/netbox/env/netbox.env` and set at minimum:

```bash
# Edit with nano or vi:
sudo nano /opt/netbox/env/netbox.env
```

Set these values:
```
SECRET_KEY=<paste the key from Step 3>
SUPERUSER_NAME=admin
SUPERUSER_EMAIL=admin@example.com
SUPERUSER_PASSWORD=NetboxAdmin123!
SUPERUSER_API_TOKEN=<generate a 40-char hex string: openssl rand -hex 20>
```

Generate the API token:
```bash
openssl rand -hex 20
```

- [ ] **Step 5: Start the NetBox stack**

```bash
cd /opt/netbox
docker compose up -d
```

- [ ] **Step 6: Wait for NetBox to become healthy (takes 2–3 minutes)**

```bash
docker compose ps
```

Wait until `netbox` shows `healthy`. Re-run until it does:

```bash
watch docker compose ps
```

Press Ctrl+C when all services show `healthy` or `running`.

- [ ] **Step 7: Verify NetBox API is responding**

```bash
curl -s http://localhost:8000/api/ | python3 -m json.tool | head -20
```

Expected: JSON listing API endpoints like `"dcim"`, `"ipam"`, `"extras"`.

- [ ] **Step 8: Enable NetBox to restart on boot**

```bash
cd /opt/netbox
docker compose up -d
# Docker already restarts containers with restart: unless-stopped (netbox-docker default)
```

---

### Task 5: Configure NetBox — platforms and initial setup

**Files:** none (NetBox web UI or API calls)

- [ ] **Step 1: Open NetBox in your browser**

From your Windows machine, navigate to: `http://<UBUNTU_IP>:8000`

Log in with `admin` / `NetboxAdmin123!` (set in Task 4).

- [ ] **Step 2: Create the IOS platform via API**

Run on Ubuntu:

```bash
NETBOX_TOKEN=$(grep SUPERUSER_API_TOKEN /opt/netbox/env/netbox.env | cut -d= -f2)
NETBOX_URL="http://localhost:8000"

curl -s -X POST "$NETBOX_URL/api/dcim/platforms/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "IOS", "slug": "ios"}' | python3 -m json.tool
```

Expected: JSON with `"id"` field — note this ID.

- [ ] **Step 3: Create the NX-OS platform**

```bash
curl -s -X POST "$NETBOX_URL/api/dcim/platforms/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "NX-OS", "slug": "nxos"}' | python3 -m json.tool
```

- [ ] **Step 4: Create a site**

```bash
curl -s -X POST "$NETBOX_URL/api/dcim/sites/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "Site A", "slug": "site-a", "status": "active"}' | python3 -m json.tool
```

Note the returned site `"id"`.

- [ ] **Step 5: Create a device role**

```bash
curl -s -X POST "$NETBOX_URL/api/dcim/device-roles/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "Network Switch", "slug": "network-switch", "color": "0000ff"}' | python3 -m json.tool
```

Note the returned role `"id"`.

- [ ] **Step 6: Create a device type (manufacturer first)**

```bash
# Create Cisco manufacturer
curl -s -X POST "$NETBOX_URL/api/dcim/manufacturers/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "Cisco", "slug": "cisco"}' | python3 -m json.tool

# Create a generic device type — replace MANUFACTURER_ID with the id from above
MANUFACTURER_ID=1  # adjust if different
curl -s -X POST "$NETBOX_URL/api/dcim/device-types/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"manufacturer\": $MANUFACTURER_ID, \"model\": \"Catalyst 9300\", \"slug\": \"catalyst-9300\"}" | python3 -m json.tool
```

---

### Task 6: Add devices to NetBox

**Files:** none (API calls)

For each Cisco device you want to manage, run the following. Replace values with your real device details.

- [ ] **Step 1: Add an IOS device (repeat for each IOS device)**

```bash
# Adjust IDs to match what was returned in Task 5
SITE_ID=1
ROLE_ID=1
DEVICE_TYPE_ID=1
IOS_PLATFORM_ID=1   # from Task 5 Step 2

curl -s -X POST "$NETBOX_URL/api/dcim/devices/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{
    \"name\": \"sw-access-01\",
    \"device_type\": $DEVICE_TYPE_ID,
    \"role\": $ROLE_ID,
    \"site\": $SITE_ID,
    \"platform\": $IOS_PLATFORM_ID,
    \"status\": \"active\"
  }" | python3 -m json.tool
```

Note the returned device `"id"`.

- [ ] **Step 2: Add a primary IP for the device**

```bash
DEVICE_ID=1   # from Step 1

# Create the IP address
curl -s -X POST "$NETBOX_URL/api/ipam/ip-addresses/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{
    \"address\": \"192.168.1.10/24\",
    \"status\": \"active\",
    \"assigned_object_type\": \"dcim.device\",
    \"assigned_object_id\": $DEVICE_ID
  }" | python3 -m json.tool
```

Note the returned IP `"id"`.

- [ ] **Step 3: Set the IP as the device's primary IPv4**

```bash
IP_ID=1   # from Step 2

curl -s -X PATCH "$NETBOX_URL/api/dcim/devices/$DEVICE_ID/" \
  -H "Authorization: Token $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"primary_ip4\": $IP_ID}" | python3 -m json.tool
```

- [ ] **Step 4: Repeat Steps 1–3 for each additional device**

For NX-OS devices, use `NXOS_PLATFORM_ID` instead of `IOS_PLATFORM_ID`.

- [ ] **Step 5: Verify devices appear in the inventory API**

```bash
curl -s "$NETBOX_URL/api/dcim/devices/?platform=ios" \
  -H "Authorization: Token $NETBOX_TOKEN" | python3 -m json.tool | grep '"name"'
```

Expected: Your IOS device names appear in the output.

---

## Phase 3 — Ansible Playbooks

> These tasks create files **in this repository** (on your Windows machine or Ubuntu). After completing Task 13, push to the Ubuntu git repo.

### Task 7: Create git repo on Ubuntu and Ansible collections config

**Files:**
- Create: `playbooks/network-patching/collections/requirements.yml`
- Ubuntu: `/opt/git/network-patching.git` (bare repo)
- Ubuntu: systemd unit for git daemon

- [ ] **Step 1: Initialise the bare git repo on Ubuntu**

```bash
cd /opt/git
git init --bare network-patching.git
```

- [ ] **Step 2: Create a systemd unit to serve the repo via git daemon**

```bash
sudo tee /etc/systemd/system/git-daemon.service << 'EOF'
[Unit]
Description=Git Daemon
After=network.target

[Service]
ExecStart=/usr/bin/git daemon \
  --reuseaddr \
  --base-path=/opt/git \
  --export-all \
  --verbose
Restart=on-failure
User=nobody
Group=nogroup

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now git-daemon
```

- [ ] **Step 3: Verify git daemon is running**

```bash
sudo systemctl status git-daemon
```

Expected: `active (running)`

- [ ] **Step 4: On your Windows machine (or Ubuntu), initialise a local working clone**

```bash
# On Ubuntu (or clone locally then push later)
cd ~
git clone /opt/git/network-patching.git network-patching-work
cd network-patching-work
mkdir -p playbooks/network-patching/collections
mkdir -p playbooks/network-patching/inventory
mkdir -p playbooks/network-patching/group_vars/ios
mkdir -p playbooks/network-patching/group_vars/nxos
```

- [ ] **Step 5: Create `collections/requirements.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/collections/requirements.yml << 'EOF'
---
collections:
  - name: cisco.ios
    version: ">=5.0.0"
  - name: cisco.nxos
    version: ">=5.0.0"
  - name: netbox.netbox
    version: ">=3.19.0"
  - name: ansible.netcommon
    version: ">=6.0.0"
  - name: ansible.utils
    version: ">=4.0.0"
EOF
```

- [ ] **Step 6: Commit**

```bash
cd ~/network-patching-work
git add playbooks/
git commit -m "feat: scaffold playbook project structure with collections"
git push origin main
```

If `git push` fails with "no branch 'main'", run: `git push -u origin HEAD:main`

---

### Task 8: Create NetBox dynamic inventory config

**Files:**
- Create: `playbooks/network-patching/inventory/netbox.yml`

- [ ] **Step 1: Get your Ubuntu server IP**

```bash
hostname -I | awk '{print $1}'
```

Note this — replace `<UBUNTU_IP>` below.

- [ ] **Step 2: Create `inventory/netbox.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/inventory/netbox.yml << 'EOF'
---
plugin: netbox.netbox.nb_inventory
api_endpoint: http://<UBUNTU_IP>:8000
token: "{{ lookup('env', 'NETBOX_TOKEN') }}"
validate_certs: false
config_context: false
interfaces: false
services: false
fetch_all: false
device_query_filters:
  - status: "active"
keyed_groups:
  - key: platform.slug
    prefix: ""
    separator: ""
compose:
  ansible_host: primary_ip4.address | ansible.utils.ipaddr('address')
EOF
```

Replace `<UBUNTU_IP>` with the actual IP from Step 1.

- [ ] **Step 3: Commit**

```bash
cd ~/network-patching-work
git add playbooks/network-patching/inventory/netbox.yml
git commit -m "feat: add NetBox dynamic inventory config"
git push origin main
```

---

### Task 9: Create group_vars for IOS and NX-OS

**Files:**
- Create: `playbooks/network-patching/group_vars/ios/vars.yml`
- Create: `playbooks/network-patching/group_vars/ios/vault.yml` (encrypted)
- Create: `playbooks/network-patching/group_vars/nxos/vars.yml`
- Create: `playbooks/network-patching/group_vars/nxos/vault.yml` (encrypted)

- [ ] **Step 1: Install ansible on Ubuntu (needed for ansible-vault)**

```bash
sudo apt-get install -y ansible
```

- [ ] **Step 2: Create `group_vars/ios/vars.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/group_vars/ios/vars.yml << 'EOF'
---
# Connection settings
ansible_connection: network_cli
ansible_network_os: cisco.ios.ios
ansible_become: true
ansible_become_method: enable
ansible_become_password: "{{ vault_enable_password }}"

# Upgrade settings — update these before each upgrade job
target_version: "17.09.04a"
target_image: "cat9k_iosxe.17.09.04a.SPA.bin"
expected_md5: ""           # set per-upgrade; leave blank to skip MD5 check
reload_delay_minutes: 5    # minutes before reload (0 = immediate)
min_flash_free_mb: 1024    # minimum free flash in MB required before copy
EOF
```

- [ ] **Step 3: Create `group_vars/ios/vault.yml` (encrypted)**

```bash
# This prompts for a vault password — use the same password in /opt/awx/vault-pass
ansible-vault create \
  --vault-password-file /opt/awx/vault-pass \
  ~/network-patching-work/playbooks/network-patching/group_vars/ios/vault.yml
```

The editor opens. Enter this content, then save and exit (`:wq` in vi, Ctrl+X in nano):

```yaml
---
vault_enable_password: "YourDeviceEnablePassword"
```

- [ ] **Step 4: Create `group_vars/nxos/vars.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/group_vars/nxos/vars.yml << 'EOF'
---
# Connection settings
ansible_connection: network_cli
ansible_network_os: cisco.nxos.nxos
ansible_become: false

# Upgrade settings
target_version: "10.3(5)M"
target_image: "nxos64-cs.10.3.5.M.bin"
expected_md5: ""
reload_delay_minutes: 5
min_flash_free_mb: 2048
EOF
```

- [ ] **Step 5: Create `group_vars/nxos/vault.yml`**

```bash
ansible-vault create \
  --vault-password-file /opt/awx/vault-pass \
  ~/network-patching-work/playbooks/network-patching/group_vars/nxos/vault.yml
```

Enter:

```yaml
---
vault_enable_password: ""
```

- [ ] **Step 6: Commit**

```bash
cd ~/network-patching-work
git add playbooks/network-patching/group_vars/
git commit -m "feat: add group_vars for ios and nxos (vault files encrypted)"
git push origin main
```

---

### Task 10: Create preflight_check.yml

**Files:**
- Create: `playbooks/network-patching/preflight_check.yml`

- [ ] **Step 1: Create `preflight_check.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/preflight_check.yml << 'EOF'
---
- name: Pre-upgrade preflight check — IOS/IOS-XE
  hosts: ios
  gather_facts: false

  tasks:
    - name: Gather IOS hardware facts
      cisco.ios.ios_facts:
        gather_subset:
          - hardware
      register: ios_facts

    - name: Report current version
      ansible.builtin.debug:
        msg: >
          {{ inventory_hostname }}:
          current={{ ios_facts.ansible_facts.ansible_net_version }},
          target={{ target_version }},
          action={{ 'SKIP (already on target)' if ios_facts.ansible_facts.ansible_net_version == target_version else 'UPGRADE REQUIRED' }}

    - name: Check available flash space
      cisco.ios.ios_command:
        commands:
          - "show flash: | include bytes free"
      register: flash_info

    - name: Parse and validate flash space
      ansible.builtin.assert:
        that:
          - (flash_info.stdout[0] | regex_search('(\\d+) bytes free', '\\1') | first | int) >= (min_flash_free_mb * 1024 * 1024)
        fail_msg: >
          {{ inventory_hostname }}: Insufficient flash space.
          Need {{ min_flash_free_mb }} MB free.
          Raw: {{ flash_info.stdout[0] }}
        success_msg: "{{ inventory_hostname }}: Flash space OK"

- name: Pre-upgrade preflight check — NX-OS
  hosts: nxos
  gather_facts: false

  tasks:
    - name: Gather NX-OS hardware facts
      cisco.nxos.nxos_facts:
        gather_subset:
          - hardware
      register: nxos_facts

    - name: Report current version
      ansible.builtin.debug:
        msg: >
          {{ inventory_hostname }}:
          current={{ nxos_facts.ansible_facts.ansible_net_version }},
          target={{ target_version }},
          action={{ 'SKIP (already on target)' if nxos_facts.ansible_facts.ansible_net_version == target_version else 'UPGRADE REQUIRED' }}

    - name: Check available bootflash space
      cisco.nxos.nxos_command:
        commands:
          - "dir bootflash: | include bytes free"
      register: bootflash_info

    - name: Validate bootflash space
      ansible.builtin.assert:
        that:
          - (bootflash_info.stdout[0] | regex_search('(\\d+) bytes free', '\\1') | first | int) >= (min_flash_free_mb * 1024 * 1024)
        fail_msg: "{{ inventory_hostname }}: Insufficient bootflash space. Need {{ min_flash_free_mb }} MB free."
        success_msg: "{{ inventory_hostname }}: Bootflash space OK"
EOF
```

- [ ] **Step 2: Commit**

```bash
cd ~/network-patching-work
git add playbooks/network-patching/preflight_check.yml
git commit -m "feat: add preflight_check playbook for IOS and NX-OS"
git push origin main
```

---

### Task 11: Create upgrade_ios.yml

**Files:**
- Create: `playbooks/network-patching/upgrade_ios.yml`

- [ ] **Step 1: Create `upgrade_ios.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/upgrade_ios.yml << 'EOF'
---
- name: Upgrade Cisco IOS / IOS-XE
  hosts: ios
  gather_facts: false
  serial: 1

  tasks:
    - name: Gather hardware facts
      cisco.ios.ios_facts:
        gather_subset:
          - hardware
      register: pre_facts

    - name: Skip if already on target version
      ansible.builtin.meta: end_host
      when: pre_facts.ansible_facts.ansible_net_version == target_version

    - name: Check flash space
      cisco.ios.ios_command:
        commands:
          - "show flash: | include bytes free"
      register: flash_info

    - name: Fail if insufficient flash space
      ansible.builtin.fail:
        msg: >
          {{ inventory_hostname }}: Insufficient flash space.
          Need {{ min_flash_free_mb }} MB, found:
          {{ flash_info.stdout[0] }}
      when: >
        (flash_info.stdout[0] | regex_search('(\d+) bytes free', '\1') | first | int)
        < (min_flash_free_mb * 1024 * 1024)

    - name: Copy firmware image to device flash via SCP
      ansible.netcommon.net_put:
        src: "/opt/firmware/ios/{{ target_image }}"
        dest: "flash:/{{ target_image }}"
        protocol: scp
      register: scp_result
      retries: 1
      delay: 30

    - name: Verify image MD5 on device
      cisco.ios.ios_command:
        commands:
          - "verify /md5 flash:/{{ target_image }} {{ expected_md5 }}"
        wait_for:
          - result[0] contains Verified
        retries: 3
        interval: 10
      when: expected_md5 | length > 0
      register: md5_result

    - name: Remove image and fail if MD5 mismatch
      block:
        - name: Delete corrupt image
          cisco.ios.ios_command:
            commands:
              - "delete /force flash:/{{ target_image }}"
        - name: Fail the task
          ansible.builtin.fail:
            msg: "{{ inventory_hostname }}: MD5 verification failed. Image deleted."
      when:
        - expected_md5 | length > 0
        - md5_result is defined
        - "'Verified' not in (md5_result.stdout[0] | default(''))"

    - name: Set boot variable to new image
      cisco.ios.ios_config:
        lines:
          - "no boot system"
          - "boot system flash:/{{ target_image }}"
        save_when: always

    - name: Schedule reload (delayed)
      cisco.ios.ios_command:
        commands:
          - "reload in {{ reload_delay_minutes }}\n\n"
      when: reload_delay_minutes | int > 0

    - name: Immediate reload
      cisco.ios.ios_command:
        commands:
          - "reload\n\n"
      when: reload_delay_minutes | int == 0
      ignore_errors: true

    - name: Wait for device to come back online
      ansible.builtin.wait_for:
        host: "{{ ansible_host }}"
        port: 22
        delay: "{{ (reload_delay_minutes | int * 60) + 30 }}"
        timeout: 600
        state: started
      delegate_to: localhost

    - name: Gather facts post-upgrade
      cisco.ios.ios_facts:
        gather_subset:
          - hardware
      register: post_facts

    - name: Assert new version matches target
      ansible.builtin.assert:
        that:
          - post_facts.ansible_facts.ansible_net_version == target_version
        fail_msg: >
          {{ inventory_hostname }}: Version mismatch after upgrade.
          Expected {{ target_version }},
          got {{ post_facts.ansible_facts.ansible_net_version }}.
          Device is running but may need investigation.
        success_msg: >
          {{ inventory_hostname }}: Successfully upgraded to {{ target_version }}.
EOF
```

- [ ] **Step 2: Commit**

```bash
cd ~/network-patching-work
git add playbooks/network-patching/upgrade_ios.yml
git commit -m "feat: add IOS/IOS-XE upgrade playbook"
git push origin main
```

---

### Task 12: Create upgrade_nxos.yml

**Files:**
- Create: `playbooks/network-patching/upgrade_nxos.yml`

- [ ] **Step 1: Create `upgrade_nxos.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/upgrade_nxos.yml << 'EOF'
---
- name: Upgrade Cisco NX-OS
  hosts: nxos
  gather_facts: false
  serial: 1

  tasks:
    - name: Gather NX-OS hardware facts
      cisco.nxos.nxos_facts:
        gather_subset:
          - hardware
      register: pre_facts

    - name: Skip if already on target version
      ansible.builtin.meta: end_host
      when: pre_facts.ansible_facts.ansible_net_version == target_version

    - name: Check bootflash space
      cisco.nxos.nxos_command:
        commands:
          - "dir bootflash: | include bytes free"
      register: bootflash_info

    - name: Fail if insufficient bootflash space
      ansible.builtin.fail:
        msg: >
          {{ inventory_hostname }}: Insufficient bootflash.
          Need {{ min_flash_free_mb }} MB.
      when: >
        (bootflash_info.stdout[0] | regex_search('(\d+) bytes free', '\1') | first | int)
        < (min_flash_free_mb * 1024 * 1024)

    - name: Copy firmware to device bootflash via SCP
      ansible.netcommon.net_put:
        src: "/opt/firmware/nxos/{{ target_image }}"
        dest: "bootflash:/{{ target_image }}"
        protocol: scp
      retries: 1
      delay: 30

    - name: Verify MD5 on device
      cisco.nxos.nxos_command:
        commands:
          - "show file bootflash:{{ target_image }} md5sum"
      when: expected_md5 | length > 0
      register: md5_result

    - name: Remove image and fail if MD5 mismatch
      block:
        - name: Delete corrupt image
          cisco.nxos.nxos_command:
            commands:
              - "delete bootflash:{{ target_image }} no-prompt"
        - name: Fail
          ansible.builtin.fail:
            msg: "{{ inventory_hostname }}: MD5 mismatch. Image deleted."
      when:
        - expected_md5 | length > 0
        - md5_result is defined
        - expected_md5 not in (md5_result.stdout[0] | default(''))

    - name: Set boot variable to new image
      cisco.nxos.nxos_config:
        lines:
          - "boot nxos bootflash:/{{ target_image }}"
        save_when: always

    - name: Reload device (delayed)
      cisco.nxos.nxos_command:
        commands:
          - "reload in {{ reload_delay_minutes }}"
        prompt: 'This command will reboot the system'
        answer: 'y'
      when: reload_delay_minutes | int > 0

    - name: Reload device (immediate)
      cisco.nxos.nxos_command:
        commands:
          - "reload"
        prompt: 'This command will reboot the system'
        answer: 'y'
      when: reload_delay_minutes | int == 0
      ignore_errors: true

    - name: Wait for device to come back
      ansible.builtin.wait_for:
        host: "{{ ansible_host }}"
        port: 22
        delay: "{{ (reload_delay_minutes | int * 60) + 60 }}"
        timeout: 900
        state: started
      delegate_to: localhost

    - name: Gather facts post-upgrade
      cisco.nxos.nxos_facts:
        gather_subset:
          - hardware
      register: post_facts

    - name: Assert new version matches target
      ansible.builtin.assert:
        that:
          - post_facts.ansible_facts.ansible_net_version == target_version
        fail_msg: >
          {{ inventory_hostname }}: Version mismatch after upgrade.
          Expected {{ target_version }},
          got {{ post_facts.ansible_facts.ansible_net_version }}.
        success_msg: >
          {{ inventory_hostname }}: Successfully upgraded to {{ target_version }}.
EOF
```

- [ ] **Step 2: Commit**

```bash
cd ~/network-patching-work
git add playbooks/network-patching/upgrade_nxos.yml
git commit -m "feat: add NX-OS upgrade playbook"
git push origin main
```

---

### Task 13: Create site.yml and push all playbooks to bare repo

**Files:**
- Create: `playbooks/network-patching/site.yml`

- [ ] **Step 1: Create `site.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/site.yml << 'EOF'
---
# Top-level entry point — import only the platform relevant to the job template
- import_playbook: preflight_check.yml
- import_playbook: upgrade_ios.yml
- import_playbook: upgrade_nxos.yml
EOF
```

- [ ] **Step 2: Commit and push everything**

```bash
cd ~/network-patching-work
git add playbooks/network-patching/site.yml
git commit -m "feat: add site.yml top-level entry point"
git push origin main
```

- [ ] **Step 3: Verify the bare repo received all commits**

```bash
git -C /opt/git/network-patching.git log --oneline
```

Expected: 5 commits visible.

---

## Phase 4 — AWX Deployment

### Task 14: Deploy AWX Operator and AWX instance

**Files:** `/opt/awx/kustomization/` on Ubuntu

- [ ] **Step 1: Find the latest AWX Operator release**

```bash
OPERATOR_VERSION=$(curl -s https://api.github.com/repos/ansible/awx-operator/releases/latest | grep '"tag_name"' | cut -d '"' -f 4)
echo "Latest operator version: $OPERATOR_VERSION"
```

- [ ] **Step 2: Create the AWX namespace**

```bash
kubectl create namespace awx
```

- [ ] **Step 3: Create the kustomization file**

```bash
cat > /opt/awx/kustomization/kustomization.yaml << EOF
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - github.com/ansible/awx-operator/config/default?ref=${OPERATOR_VERSION}
  - awx-instance.yaml
images:
  - name: quay.io/ansible/awx-operator
    newTag: ${OPERATOR_VERSION}
namespace: awx
EOF
```

- [ ] **Step 4: Create the AWX instance manifest**

```bash
UBUNTU_IP=$(hostname -I | awk '{print $1}')

cat > /opt/awx/kustomization/awx-instance.yaml << EOF
apiVersion: awx.ansible.com/v1beta1
kind: AWX
metadata:
  name: awx
  namespace: awx
spec:
  service_type: nodeport
  nodeport_port: 30080
  projects_persistence: true
  projects_storage_size: 8Gi
  extra_volumes: |
    - name: firmware
      hostPath:
        path: /opt/firmware
        type: Directory
  task_extra_volume_mounts: |
    - name: firmware
      mountPath: /opt/firmware
  extra_settings:
    - setting: AWX_TASK_TIMEOUT
      value: "3600"
EOF
```

- [ ] **Step 5: Deploy the operator and AWX instance**

```bash
cd /opt/awx/kustomization
kustomize build . | kubectl apply -f -
```

- [ ] **Step 6: Wait for the operator to be ready**

```bash
kubectl -n awx get pods -w
```

Wait until `awx-operator-controller-manager-*` shows `Running`. Then wait for `awx-web-*` and `awx-task-*` pods to appear and reach `Running`. This takes 5–10 minutes. Press Ctrl+C when all AWX pods are Running.

- [ ] **Step 7: Verify all AWX pods are running**

```bash
kubectl -n awx get pods
```

Expected (all should show `Running`):
```
awx-operator-controller-manager-xxx   2/2   Running
awx-postgres-xxx                       1/1   Running
awx-task-xxx                          4/4   Running
awx-web-xxx                           3/3   Running
```

- [ ] **Step 8: Get the initial admin password**

```bash
kubectl -n awx get secret awx-admin-password -o jsonpath='{.data.password}' | base64 -d && echo
```

Save this password — it's your AWX admin password.

- [ ] **Step 9: Verify AWX web UI is accessible**

From your Windows browser: `http://<UBUNTU_IP>:30080`

Log in with username `admin` and the password from Step 8.

---

### Task 15: Install Ansible collections in AWX task pod

**Files:** none (kubectl exec commands)

- [ ] **Step 1: Find the awx-task pod name**

```bash
kubectl -n awx get pods -l app.kubernetes.io/component=awx
```

Note the full name of the `awx-task-xxx` pod.

- [ ] **Step 2: Install collections inside the awx-task pod**

```bash
AWX_TASK_POD=$(kubectl -n awx get pods -l app.kubernetes.io/component=awx -o jsonpath='{.items[0].metadata.name}')

kubectl -n awx exec -it $AWX_TASK_POD -c awx-task -- \
  ansible-galaxy collection install \
    cisco.ios \
    cisco.nxos \
    netbox.netbox \
    ansible.netcommon \
    ansible.utils \
    -p /var/lib/awx/venv/awx/lib/python3.*/site-packages/
```

Expected: Each collection shows `Installing...` then `cisco.ios... was installed successfully`

- [ ] **Step 3: Verify collections are installed**

```bash
kubectl -n awx exec $AWX_TASK_POD -c awx-task -- \
  ansible-galaxy collection list | grep -E "cisco|netbox|netcommon|utils"
```

Expected: All 5 collections listed with version numbers.

---

### Task 16: Configure AWX — credentials, project, and inventory source

**Files:** none (AWX web UI or API)

Open AWX at `http://<UBUNTU_IP>:30080` and log in as `admin`.

- [ ] **Step 1: Add SSH credential for network devices**

Navigate to **Credentials → Add**:
- Name: `Cisco Device SSH`
- Credential Type: `Machine`
- Username: `<your SSH username for devices>`
- Password: `<your SSH password>`
- Click **Save**

- [ ] **Step 2: Add NetBox API token credential**

Navigate to **Credentials → Add**:
- Name: `NetBox API Token`
- Credential Type: `Custom` — first create a custom credential type:

Navigate to **Credential Types → Add**:
- Name: `NetBox Token`
- Input configuration:
```yaml
fields:
  - id: netbox_token
    type: string
    label: NetBox API Token
    secret: true
required:
  - netbox_token
```
- Injector configuration:
```yaml
env:
  NETBOX_TOKEN: "{{ netbox_token }}"
```
- Save, then go back to **Credentials → Add**:
  - Name: `NetBox API Token`
  - Credential Type: `NetBox Token`
  - NetBox API Token: `<paste the token from /opt/netbox/env/netbox.env>`
  - Save

- [ ] **Step 3: Add Vault credential**

Navigate to **Credentials → Add**:
- Name: `Ansible Vault`
- Credential Type: `Vault`
- Vault Password: `<paste the password from /opt/awx/vault-pass>`
- Save

- [ ] **Step 4: Create the AWX project pointing to the local git repo**

Navigate to **Projects → Add**:
- Name: `Network Patching`
- SCM Type: `Git`
- SCM URL: `git://<UBUNTU_IP>/network-patching`
- SCM Branch/Tag/Commit: `main`
- SCM Update Options: check **Update Revision on Launch**
- Click **Save**

AWX will sync the project. Wait for the sync to complete (green icon).

- [ ] **Step 5: Create the dynamic inventory**

Navigate to **Inventories → Add → Inventory**:
- Name: `NetBox Inventory`
- Save

Then navigate to the inventory's **Sources** tab → **Add**:
- Name: `NetBox`
- Source: `Sourced from a Project`
- Project: `Network Patching`
- Inventory file: `playbooks/network-patching/inventory/netbox.yml`
- Credentials: select `NetBox API Token`
- Update options: check **Update on Launch**
- Save, then click **Sync** and wait for the green icon.

- [ ] **Step 6: Verify devices appear in the inventory**

Navigate to **Inventories → NetBox Inventory → Hosts**.

Expected: Your devices from NetBox appear, grouped under `ios` and `nxos` groups.

---

### Task 17: Create AWX job templates

**Files:** none (AWX web UI)

- [ ] **Step 1: Create the Preflight Check job template**

Navigate to **Templates → Add → Job Template**:
- Name: `Preflight Check — All Devices`
- Job Type: `Run`
- Inventory: `NetBox Inventory`
- Project: `Network Patching`
- Playbook: `playbooks/network-patching/preflight_check.yml`
- Credentials: add `Cisco Device SSH` and `Ansible Vault`
- Save

- [ ] **Step 2: Create the IOS Upgrade job template**

Navigate to **Templates → Add → Job Template**:
- Name: `Upgrade IOS Devices`
- Job Type: `Run`
- Inventory: `NetBox Inventory`
- Project: `Network Patching`
- Playbook: `playbooks/network-patching/upgrade_ios.yml`
- Credentials: add `Cisco Device SSH` and `Ansible Vault`
- Limit: `ios` (restricts to IOS group only)
- Save

- [ ] **Step 3: Create the NX-OS Upgrade job template**

Navigate to **Templates → Add → Job Template**:
- Name: `Upgrade NX-OS Devices`
- Job Type: `Run`
- Inventory: `NetBox Inventory`
- Project: `Network Patching`
- Playbook: `playbooks/network-patching/upgrade_nxos.yml`
- Credentials: add `Cisco Device SSH` and `Ansible Vault`
- Limit: `nxos`
- Save

---

### Task 18: End-to-end test — run preflight against a real device

**Files:** none (AWX UI + device verification)

- [ ] **Step 1: Place a test firmware image in the firmware store**

```bash
# On Ubuntu — copy a real image or create a placeholder for testing
ls /opt/firmware/ios/
# Place your actual .bin file here via scp from Windows:
# scp C:\path\to\image.bin ubuntu@<UBUNTU_IP>:/opt/firmware/ios/
```

- [ ] **Step 2: Run the Preflight Check job template**

Navigate to **Templates → Preflight Check — All Devices → Launch**.

Do not change any settings — click **Launch**.

- [ ] **Step 3: Monitor the job output**

AWX streams the job output in real time. Verify:
- Each device shows its current version and upgrade status
- Flash space check passes (or fails with a clear message)
- No connection errors (if a device is unreachable, the error message should say `Connection refused` or `timed out`, not a Python traceback)

- [ ] **Step 4: Verify job result in AWX**

Navigate to **Jobs**. The completed job should show:
- Green (pass): all devices responded and flash checks passed
- Red (fail): at least one device had an issue — click the job to see which task failed and why

- [ ] **Step 5: Confirm inventory is dynamic (add a test device to NetBox and re-sync)**

In NetBox, add a new device (platform: `ios`, active status, with a primary IP).

In AWX, navigate to **Inventories → NetBox Inventory → Sources → NetBox → Sync**.

After sync, navigate to **Hosts** — the new device should appear without any AWX configuration changes.

---

## Operational Notes

**Updating target version for an upgrade:**

Edit `group_vars/ios/vars.yml` (or `nxos`), update `target_version`, `target_image`, and optionally `expected_md5`. Commit and push — AWX auto-syncs on next job launch.

**Adding new devices:**

Add them in NetBox with the correct platform (`ios` or `nxos`) and a primary IPv4. AWX inventory auto-updates on next job.

**Placing firmware images:**

```bash
scp your-image.bin ubuntu@<UBUNTU_IP>:/opt/firmware/ios/
# or
scp your-image.bin ubuntu@<UBUNTU_IP>:/opt/firmware/nxos/
```

**Rebooting Ubuntu without losing AWX:**

k3s and Docker both start on boot. NetBox auto-restarts. AWX pods restart via k3s. No manual intervention needed.
