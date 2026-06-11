# Network Patching Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy AWX on Ubuntu (k3s + AWX Operator) to automate Cisco IOS/IOS-XE and NX-OS firmware upgrades, with device inventory sourced from the Oxidized REST API on a scheduled sync.

**Architecture:** AWX caches device inventory from the Oxidized API into its internal postgres database on a nightly schedule (and manually after change control). Patching jobs run against this cached inventory — Oxidized does not need to be reachable at patch time. The `oxidized.py` dynamic inventory script lives in the playbook git repo and is called by AWX at sync time with credentials injected as env vars from the AWX credential vault. All playbooks run inside the AWX task pod via k3s.

**Tech Stack:** Ubuntu 22.04 LTS, k3s (lightweight Kubernetes), AWX Operator, Ansible collections: `cisco.ios`, `cisco.nxos`, `ansible.netcommon`, `ansible.utils`. Python 3 (stdlib only) for the inventory script. pytest for inventory script tests.

**Replaces:** `docs/superpowers/plans/2026-06-05-ansible-network-patching.md` — NetBox removed, Oxidized inventory added.

**Execution context:** Unless noted, all shell commands run **on the Ubuntu server** (`ssh ubuntu-ansible` from Windows). Tasks 4–10 create files **in this repo** on your Windows machine.

---

## File Map

Files created/modified in this repo:

```
playbooks/network-patching/
├── inventory/
│   └── oxidized.py                  # NEW — Oxidized dynamic inventory script
├── collections/
│   └── requirements.yml             # MODIFIED — netbox.netbox removed
├── group_vars/
│   ├── ios/
│   │   ├── vars.yml                 # NEW
│   │   └── vault.yml                # NEW (created encrypted on Ubuntu)
│   └── nxos/
│       ├── vars.yml                 # NEW
│       └── vault.yml                # NEW (created encrypted on Ubuntu)
├── preflight_check.yml              # NEW
├── upgrade_ios.yml                  # NEW
├── upgrade_nxos.yml                 # NEW
└── site.yml                         # NEW
tests/
└── inventory/
    └── test_oxidized.py             # NEW — pytest unit tests for oxidized.py
```

Files created on Ubuntu server:

```
/opt/firmware/ios/                   # Cisco IOS/IOS-XE .bin images (placed manually)
/opt/firmware/nxos/                  # Cisco NX-OS .bin images (placed manually)
/opt/awx/vault-pass                  # mode 600 — Ansible Vault password
/opt/git/network-patching.git/       # bare git repo (served via git daemon)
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

Expected: at least 6 GB RAM, 40 GB+ free on `/`. Resolve before continuing if below.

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

- [ ] **Step 7: Add your user to the docker group**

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

Expected: `Docker version 24+`, `Docker Compose version v2+`, `Hello from Docker!`

- [ ] **Step 9: Enable Docker to start on boot**

```bash
sudo systemctl enable docker
sudo systemctl enable containerd
```

---

### Task 2: Install k3s (lightweight Kubernetes for AWX)

**Files:** none (Ubuntu shell commands only)

- [ ] **Step 1: Install k3s**

```bash
curl -sfL https://get.k3s.io | sh -
```

Expected: k3s installs and starts. Takes 1–2 minutes.

- [ ] **Step 2: Verify k3s is running**

```bash
sudo k3s kubectl get nodes
```

Expected:
```
NAME     STATUS   ROLES                  AGE   VERSION
ubuntu   Ready    control-plane,master   1m    v1.x.x+k3s1
```

- [ ] **Step 3: Set KUBECONFIG so kubectl works without sudo**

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

Expected: same output as Step 2.

- [ ] **Step 5: Install kustomize**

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

Write down this password — you need it when encrypting vault.yml files in Task 6.

- [ ] **Step 3: Verify permissions**

```bash
ls -la /opt/awx/vault-pass
```

Expected: `-rw------- 1 root root`

---

## Phase 2 — Playbook Repository

> These tasks create files **in this repo on your Windows machine**. Push to Ubuntu after Task 10.

### Task 4: Initialise git repo on Ubuntu and scaffold project structure

**Files:**
- Create: `playbooks/network-patching/collections/requirements.yml`
- Ubuntu: `/opt/git/network-patching.git` (bare repo + git daemon)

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

- [ ] **Step 4: Create a working clone on Ubuntu to bootstrap the repo**

```bash
cd ~
git clone /opt/git/network-patching.git network-patching-work
cd network-patching-work
mkdir -p playbooks/network-patching/collections
mkdir -p playbooks/network-patching/inventory
mkdir -p playbooks/network-patching/group_vars/ios
mkdir -p playbooks/network-patching/group_vars/nxos
mkdir -p tests/inventory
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
git push -u origin HEAD:main
```

---

### Task 5: Create the Oxidized dynamic inventory script

**Files:**
- Create: `playbooks/network-patching/inventory/oxidized.py`
- Create: `tests/inventory/test_oxidized.py`

This task uses TDD: write the tests first, verify they fail, then write the implementation.

- [ ] **Step 1: Create `tests/inventory/test_oxidized.py`**

Create this file in the repo on your Windows machine at `tests/inventory/test_oxidized.py`:

```python
"""Tests for the Oxidized dynamic inventory script."""
import json
import os
import sys
import pytest
from unittest.mock import patch, MagicMock

sys.path.insert(
    0,
    os.path.join(os.path.dirname(__file__), "../../playbooks/network-patching/inventory"),
)
import oxidized


def test_build_inventory_groups_ios_models():
    nodes = [
        {"name": "sw-01", "ip": "10.0.0.1", "model": "ios"},
        {"name": "sw-02", "ip": "10.0.0.2", "model": "iosxe"},
    ]
    inv = oxidized.build_inventory(nodes)
    assert "sw-01" in inv["ios"]["hosts"]
    assert "sw-02" in inv["ios"]["hosts"]
    assert inv["_meta"]["hostvars"]["sw-01"]["ansible_host"] == "10.0.0.1"
    assert inv["_meta"]["hostvars"]["sw-02"]["ansible_host"] == "10.0.0.2"


def test_build_inventory_groups_nxos():
    nodes = [{"name": "nx-01", "ip": "10.0.1.1", "model": "nxos"}]
    inv = oxidized.build_inventory(nodes)
    assert "nx-01" in inv["nxos"]["hosts"]
    assert "nx-01" not in inv["ios"]["hosts"]
    assert "nx-01" not in inv["asa"]["hosts"]


def test_build_inventory_groups_asa():
    nodes = [{"name": "asa-01", "ip": "10.0.2.1", "model": "asa"}]
    inv = oxidized.build_inventory(nodes)
    assert "asa-01" in inv["asa"]["hosts"]
    assert "asa-01" not in inv["ios"]["hosts"]
    assert "asa-01" not in inv["nxos"]["hosts"]


def test_build_inventory_skips_firepower_and_warns(capsys):
    nodes = [{"name": "fw-01", "ip": "10.0.3.1", "model": "firepower"}]
    inv = oxidized.build_inventory(nodes)
    all_hosts = inv["ios"]["hosts"] + inv["nxos"]["hosts"] + inv["asa"]["hosts"]
    assert "fw-01" not in all_hosts
    assert "skipping" in capsys.readouterr().err


def test_build_inventory_skips_unknown_model_and_warns(capsys):
    nodes = [{"name": "unknown-01", "ip": "10.0.4.1", "model": "junos"}]
    inv = oxidized.build_inventory(nodes)
    all_hosts = inv["ios"]["hosts"] + inv["nxos"]["hosts"] + inv["asa"]["hosts"]
    assert "unknown-01" not in all_hosts
    assert "skipping" in capsys.readouterr().err


def test_build_inventory_falls_back_to_name_when_ip_none():
    nodes = [{"name": "sw-dns-01", "ip": None, "model": "ios"}]
    inv = oxidized.build_inventory(nodes)
    assert inv["_meta"]["hostvars"]["sw-dns-01"]["ansible_host"] == "sw-dns-01"


def test_build_inventory_all_children_present():
    inv = oxidized.build_inventory([])
    assert set(inv["all"]["children"]) == {"ios", "nxos", "asa"}


def test_fetch_nodes_sends_basic_auth_header():
    mock_response = MagicMock()
    mock_response.read.return_value = json.dumps(
        [{"name": "sw-01", "ip": "10.0.0.1", "model": "ios"}]
    ).encode()
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = MagicMock(return_value=False)

    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open:
        result = oxidized.fetch_nodes("https://oxidized.example.com", "user", "pass")

    req = mock_open.call_args[0][0]
    assert req.headers.get("Authorization", "").startswith("Basic ")
    assert result[0]["name"] == "sw-01"
```

- [ ] **Step 2: Install pytest and run tests — verify they fail**

```bash
pip install pytest
pytest tests/inventory/test_oxidized.py -v
```

Expected: `ModuleNotFoundError: No module named 'oxidized'` — correct, the script doesn't exist yet.

- [ ] **Step 3: Create `playbooks/network-patching/inventory/oxidized.py`**

```python
#!/usr/bin/env python3
"""Ansible dynamic inventory sourced from the Oxidized REST API.

Called by AWX automatically:
  oxidized.py --list        returns full inventory JSON
  oxidized.py --host NAME   returns empty dict (hostvars are in _meta)

Required env vars (injected by AWX credential):
  OXIDIZED_URL   base URL of Oxidized instance, e.g. https://oxidized.example.com
  OXIDIZED_USER  Oxidized API username
  OXIDIZED_PASS  Oxidized API password
"""
import base64
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

MODEL_GROUP_MAP = {
    "ios": "ios",
    "iosxe": "ios",
    "nxos": "nxos",
    "asa": "asa",
}


def fetch_nodes(url, user, password):
    """Fetch device list from Oxidized REST API. Returns list of node dicts."""
    credentials = base64.b64encode(f"{user}:{password}".encode()).decode()
    req = urllib.request.Request(
        f"{url}/nodes",
        headers={
            "Authorization": f"Basic {credentials}",
            "Accept": "application/json",
        },
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, context=ctx) as resp:
        return json.loads(resp.read())


def build_inventory(nodes):
    """Convert a list of Oxidized node dicts to Ansible inventory JSON."""
    inventory = {
        "_meta": {"hostvars": {}},
        "all": {"children": ["ios", "nxos", "asa"]},
        "ios": {"hosts": []},
        "nxos": {"hosts": []},
        "asa": {"hosts": []},
    }

    for node in nodes:
        name = node.get("name") or node.get("full_name", "")
        ip = node.get("ip") or name  # fall back to name for DNS-resolved devices
        model = (node.get("model") or "").lower()

        group = MODEL_GROUP_MAP.get(model)
        if group is None:
            print(
                f"WARNING: skipping {name!r} — unknown model {model!r}",
                file=sys.stderr,
            )
            continue

        inventory[group]["hosts"].append(name)
        inventory["_meta"]["hostvars"][name] = {"ansible_host": ip}

    return inventory


def main():
    if "--host" in sys.argv:
        print(json.dumps({}))
        return

    missing = [
        v
        for v in ("OXIDIZED_URL", "OXIDIZED_USER", "OXIDIZED_PASS")
        if not os.environ.get(v)
    ]
    if missing:
        print(f"ERROR: missing env vars: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    try:
        nodes = fetch_nodes(
            os.environ["OXIDIZED_URL"].rstrip("/"),
            os.environ["OXIDIZED_USER"],
            os.environ["OXIDIZED_PASS"],
        )
        print(json.dumps(build_inventory(nodes), indent=2))
    except urllib.error.URLError as exc:
        print(f"ERROR: Oxidized API unreachable: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests — verify they all pass**

```bash
pytest tests/inventory/test_oxidized.py -v
```

Expected:
```
test_oxidized.py::test_build_inventory_groups_ios_models PASSED
test_oxidized.py::test_build_inventory_groups_nxos PASSED
test_oxidized.py::test_build_inventory_groups_asa PASSED
test_oxidized.py::test_build_inventory_skips_firepower_and_warns PASSED
test_oxidized.py::test_build_inventory_skips_unknown_model_and_warns PASSED
test_oxidized.py::test_build_inventory_falls_back_to_name_when_ip_none PASSED
test_oxidized.py::test_build_inventory_all_children_present PASSED
test_oxidized.py::test_fetch_nodes_sends_basic_auth_header PASSED
8 passed
```

- [ ] **Step 5: Make the script executable and commit**

On Ubuntu (in `~/network-patching-work`):

```bash
# Copy the files from your Windows repo (or create them directly on Ubuntu)
chmod +x ~/network-patching-work/playbooks/network-patching/inventory/oxidized.py
cd ~/network-patching-work
git add playbooks/network-patching/inventory/oxidized.py
git add tests/inventory/test_oxidized.py
git commit -m "feat: add Oxidized dynamic inventory script with tests"
git push origin main
```

---

### Task 6: Create group_vars for IOS and NX-OS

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
ansible_connection: network_cli
ansible_network_os: cisco.ios.ios
ansible_become: true
ansible_become_method: enable
ansible_become_password: "{{ vault_enable_password }}"

# Update these before each upgrade job
target_version: "17.09.04a"
target_image: "cat9k_iosxe.17.09.04a.SPA.bin"
expected_md5: ""           # set per-upgrade; leave blank to skip MD5 check
reload_delay_minutes: 5    # minutes before reload (0 = immediate)
min_flash_free_mb: 1024    # minimum free flash in MB required before copy
EOF
```

- [ ] **Step 3: Create `group_vars/ios/vault.yml` (encrypted)**

```bash
ansible-vault create \
  --vault-password-file /opt/awx/vault-pass \
  ~/network-patching-work/playbooks/network-patching/group_vars/ios/vault.yml
```

When the editor opens, enter the following content, then save and exit (`:wq` in vi, Ctrl+X in nano):

```yaml
---
vault_enable_password: "YourDeviceEnablePassword"
```

- [ ] **Step 4: Create `group_vars/nxos/vars.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/group_vars/nxos/vars.yml << 'EOF'
---
ansible_connection: network_cli
ansible_network_os: cisco.nxos.nxos
ansible_become: false

# Update these before each upgrade job
target_version: "10.3(5)M"
target_image: "nxos64-cs.10.3.5.M.bin"
expected_md5: ""
reload_delay_minutes: 5
min_flash_free_mb: 2048
EOF
```

- [ ] **Step 5: Create `group_vars/nxos/vault.yml` (encrypted)**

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

### Task 7: Create preflight_check.yml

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

    - name: Validate flash space
      ansible.builtin.assert:
        that:
          - (flash_info.stdout[0] | regex_search('(\d+) bytes free', '\1') | first | int) >= (min_flash_free_mb * 1024 * 1024)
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
          - (bootflash_info.stdout[0] | regex_search('(\d+) bytes free', '\1') | first | int) >= (min_flash_free_mb * 1024 * 1024)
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

### Task 8: Create upgrade_ios.yml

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
          Need {{ min_flash_free_mb }} MB, found: {{ flash_info.stdout[0] }}
      when: >
        (flash_info.stdout[0] | regex_search('(\d+) bytes free', '\1') | first | int)
        < (min_flash_free_mb * 1024 * 1024)

    - name: Copy firmware image to device flash via SCP
      ansible.netcommon.net_put:
        src: "/opt/firmware/ios/{{ target_image }}"
        dest: "flash:/{{ target_image }}"
        protocol: scp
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

### Task 9: Create upgrade_nxos.yml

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

### Task 10: Create site.yml and verify the bare repo

**Files:**
- Create: `playbooks/network-patching/site.yml`

- [ ] **Step 1: Create `site.yml`**

```bash
cat > ~/network-patching-work/playbooks/network-patching/site.yml << 'EOF'
---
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

- [ ] **Step 3: Verify the bare repo has all commits**

```bash
git -C /opt/git/network-patching.git log --oneline
```

Expected: 6 commits visible (scaffold, oxidized.py, group_vars, preflight, upgrade_ios, upgrade_nxos, site.yml).

---

## Phase 3 — AWX Deployment

### Task 11: Deploy AWX Operator and AWX instance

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
cat > /opt/awx/kustomization/awx-instance.yaml << 'EOF'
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
    - name: vault-pass
      hostPath:
        path: /opt/awx/vault-pass
        type: File
  task_extra_volume_mounts: |
    - name: firmware
      mountPath: /opt/firmware
    - name: vault-pass
      mountPath: /opt/awx/vault-pass
      readOnly: true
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

- [ ] **Step 6: Wait for all AWX pods to reach Running state**

```bash
kubectl -n awx get pods -w
```

Wait until all four pods show `Running`. This takes 5–10 minutes. Press Ctrl+C when ready.

- [ ] **Step 7: Verify all AWX pods are running**

```bash
kubectl -n awx get pods
```

Expected (all `Running`):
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

Save this password.

- [ ] **Step 9: Verify AWX web UI is accessible**

From your Windows browser: `http://<UBUNTU_IP>:30080`

Log in with `admin` and the password from Step 8.

---

### Task 12: Install Ansible collections in AWX task pod

**Files:** none (kubectl exec commands)

- [ ] **Step 1: Find the awx-task pod name**

```bash
AWX_TASK_POD=$(kubectl -n awx get pods -l app.kubernetes.io/component=awx -o jsonpath='{.items[0].metadata.name}')
echo $AWX_TASK_POD
```

- [ ] **Step 2: Install collections inside the awx-task pod**

```bash
kubectl -n awx exec -it $AWX_TASK_POD -c awx-task -- \
  ansible-galaxy collection install \
    cisco.ios \
    cisco.nxos \
    ansible.netcommon \
    ansible.utils \
    -p /var/lib/awx/venv/awx/lib/python3.*/site-packages/
```

Expected: each collection shows `was installed successfully`.

- [ ] **Step 3: Verify collections are installed**

```bash
kubectl -n awx exec $AWX_TASK_POD -c awx-task -- \
  ansible-galaxy collection list | grep -E "cisco\.(ios|nxos)|netcommon|utils"
```

Expected: four collections listed with version numbers.

---

## Phase 4 — AWX Configuration & End-to-End Test

### Task 13: Create AWX credentials

Open AWX at `http://<UBUNTU_IP>:30080` and log in as `admin`.

- [ ] **Step 1: Create the Oxidized API custom credential type**

Navigate to **Credential Types → Add**:

- Name: `Oxidized API`
- Input configuration:

```yaml
fields:
  - id: oxidized_url
    type: string
    label: Oxidized Base URL
  - id: oxidized_username
    type: string
    label: Oxidized Username
  - id: oxidized_password
    type: string
    label: Oxidized Password
    secret: true
required:
  - oxidized_url
  - oxidized_username
  - oxidized_password
```

- Injector configuration:

```yaml
env:
  OXIDIZED_URL: "{{ oxidized_url }}"
  OXIDIZED_USER: "{{ oxidized_username }}"
  OXIDIZED_PASS: "{{ oxidized_password }}"
```

- Click **Save**.

- [ ] **Step 2: Create the Oxidized Login credential**

Navigate to **Credentials → Add**:

- Name: `Oxidized Login`
- Credential Type: `Oxidized API`
- Oxidized Base URL: `https://<YOUR_OXIDIZED_HOST>` (base URL only, no `/nodes`)
- Oxidized Username: `<your Oxidized username>`
- Oxidized Password: `<your Oxidized password>`
- Click **Save**.

- [ ] **Step 3: Add SSH credential for Cisco devices**

Navigate to **Credentials → Add**:

- Name: `Cisco Device SSH`
- Credential Type: `Machine`
- Username: `<SSH username for devices>`
- Password: `<SSH password>`
- Click **Save**.

- [ ] **Step 4: Add Vault credential**

Navigate to **Credentials → Add**:

- Name: `Ansible Vault`
- Credential Type: `Vault`
- Vault Password: `<paste the password from /opt/awx/vault-pass>`
- Click **Save**.

---

### Task 14: Create AWX project and inventory source

- [ ] **Step 1: Create the AWX project**

Navigate to **Projects → Add**:

- Name: `Network Patching`
- SCM Type: `Git`
- SCM URL: `git://<UBUNTU_IP>/network-patching`
- SCM Branch/Tag/Commit: `main`
- SCM Update Options: check **Update Revision on Launch**
- Click **Save**.

AWX will sync the project. Wait for the green icon before continuing.

- [ ] **Step 2: Verify the project synced successfully**

Navigate to **Projects**. The `Network Patching` row should show a green cloud icon.

If it shows red: click the status icon to see the sync log. Common issue: git daemon not running — check `sudo systemctl status git-daemon` on Ubuntu.

- [ ] **Step 3: Create the Network Inventory**

Navigate to **Inventories → Add → Inventory**:

- Name: `Network Inventory`
- Click **Save**.

- [ ] **Step 4: Add the Oxidized inventory source**

Navigate to the `Network Inventory` → **Sources** tab → **Add**:

- Name: `Oxidized`
- Source: `Sourced from a Project`
- Project: `Network Patching`
- Inventory file: `playbooks/network-patching/inventory/oxidized.py`
- Credentials: select `Oxidized Login`
- Update options: check **Update on Launch**
- Click **Save**.

- [ ] **Step 5: Add a nightly refresh schedule**

Still on the `Oxidized` source → **Schedules** tab → **Add**:

- Name: `Nightly Refresh`
- Start date/time: tomorrow at 02:00
- Frequency: Every 1 day
- Click **Save**.

- [ ] **Step 6: Manually sync the inventory and verify devices appear**

Navigate to **Inventories → Network Inventory → Sources → Oxidized → Sync** (cloud icon).

Wait for the green icon, then navigate to **Hosts**.

Expected: your Cisco devices appear grouped under `ios`, `nxos`, and `asa`.

If the sync fails: click the status icon for the error log. Common issues:
- SSL cert error — add `verify_certs: false` logic to `oxidized.py` if the Oxidized server uses a self-signed cert (see note below)
- Auth failure — re-check the credentials in the `Oxidized Login` credential

> **SSL note:** If Oxidized uses a self-signed cert and the sync fails with an SSL error, update `fetch_nodes` in `playbooks/network-patching/inventory/oxidized.py` — replace the `ctx = ssl.create_default_context()` line with:
> ```python
> ctx = ssl.create_default_context()
> ctx.check_hostname = False
> ctx.verify_mode = ssl.CERT_NONE
> ```
> Commit and push, then re-sync the AWX project and retry the inventory sync.

---

### Task 15: Create AWX job templates

- [ ] **Step 1: Create the Preflight Check job template**

Navigate to **Templates → Add → Job Template**:

- Name: `Preflight Check — All Devices`
- Job Type: `Run`
- Inventory: `Network Inventory`
- Project: `Network Patching`
- Playbook: `playbooks/network-patching/preflight_check.yml`
- Credentials: add `Cisco Device SSH` and `Ansible Vault`
- Click **Save**.

- [ ] **Step 2: Create the IOS Upgrade job template**

Navigate to **Templates → Add → Job Template**:

- Name: `Upgrade IOS Devices`
- Job Type: `Run`
- Inventory: `Network Inventory`
- Project: `Network Patching`
- Playbook: `playbooks/network-patching/upgrade_ios.yml`
- Credentials: add `Cisco Device SSH` and `Ansible Vault`
- Limit: `ios`
- Click **Save**.

- [ ] **Step 3: Create the NX-OS Upgrade job template**

Navigate to **Templates → Add → Job Template**:

- Name: `Upgrade NX-OS Devices`
- Job Type: `Run`
- Inventory: `Network Inventory`
- Project: `Network Patching`
- Playbook: `playbooks/network-patching/upgrade_nxos.yml`
- Credentials: add `Cisco Device SSH` and `Ansible Vault`
- Limit: `nxos`
- Click **Save**.

---

### Task 16: End-to-end test — inventory sync and preflight check

- [ ] **Step 1: Confirm inventory is populated**

Navigate to **Inventories → Network Inventory → Hosts**.

Expected: devices are listed with correct groups (`ios`, `nxos`, `asa`). Click a host and confirm `ansible_host` is set to the device IP.

- [ ] **Step 2: Run the Preflight Check job template**

Navigate to **Templates → Preflight Check — All Devices → Launch**.

Click **Launch** without changing settings.

- [ ] **Step 3: Monitor the job output**

AWX streams output in real time. Verify:

- Each device reports its current OS version and upgrade status (`SKIP` or `UPGRADE REQUIRED`)
- Flash space check passes (or fails with a clear message, not a Python traceback)
- No connection errors unrelated to the device itself

- [ ] **Step 4: Verify job result**

Navigate to **Jobs**. The completed job shows:

- Green: all devices responded and checks passed
- Red: at least one device had an issue — click the job to see which task failed and why

- [ ] **Step 5: Verify inventory updates when Oxidized changes**

In AWX, navigate to **Inventories → Network Inventory → Sources → Oxidized → Sync**.

After sync completes, confirm the host count matches what Oxidized reports. This confirms the live sync path works end-to-end.

---

## Operational Notes

**Placing firmware images on Ubuntu:**

```bash
scp your-image.bin ubuntu-ansible:/opt/firmware/ios/
# or
scp your-image.bin ubuntu-ansible:/opt/firmware/nxos/
```

**Updating target version before an upgrade:**

Edit `group_vars/ios/vars.yml` (or `nxos/vars.yml`), update `target_version`, `target_image`, and optionally `expected_md5`. Commit and push — AWX auto-syncs on next job launch.

**Triggering an inventory refresh after change control:**

AWX → **Inventories → Network Inventory → Sources → Oxidized → Sync** (cloud icon). Takes ~5 seconds.

**Rebooting Ubuntu without losing AWX:**

k3s starts on boot. AWX pods restart automatically via k3s. No manual intervention needed.

**Future: migrating to NetBox (when IPAM is needed):**

Export Oxidized device list to CSV, bulk-import into NetBox, swap the inventory source in AWX from `oxidized.py` to the `netbox.netbox.nb_inventory` plugin. The playbooks do not need to change.
