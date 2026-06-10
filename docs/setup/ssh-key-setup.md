# SSH Key & Credential Setup Guide

Complete these steps once before implementation begins. Nothing here gets repeated.

---

## Credential Overview

| Credential | Where it lives | When you set it |
|---|---|---|
| Windows → Ubuntu SSH key | Windows SSH agent (memory only) | Task 1 below |
| Cisco device SSH password | AWX web UI | Phase 4 of implementation plan |
| Cisco enable password | Ansible Vault on Ubuntu | Phase 3 of implementation plan |
| Ansible Vault password | `/opt/awx/vault-pass` on Ubuntu | Phase 1 of implementation plan |
| NetBox API token | AWX web UI | Auto-generated — you copy/paste it |

---

## Task 1 — Set up SSH key trust from Windows to Ubuntu

All steps in this task run in **PowerShell on your Windows Server**.
Steps 1–4 require an **Administrator** PowerShell window.
Steps 5–8 use a normal (non-admin) PowerShell window.

---

### Step 1 — Verify OpenSSH client is installed (Admin PowerShell)

```powershell
Get-WindowsCapability -Online -Name OpenSSH.Client*
```

Expected: `State : Installed`

If not installed:
```powershell
Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0
```

---

### Step 2 — Start the SSH agent service and set it to auto-start (Admin PowerShell)

```powershell
Set-Service -Name ssh-agent -StartupType Automatic
Start-Service ssh-agent
Get-Service ssh-agent
```

Expected: `Status: Running`

---

### Step 3 — Generate the SSH key pair (normal PowerShell)

```powershell
ssh-keygen -t ed25519 -C "claude-network-automation" -f "$env:USERPROFILE\.ssh\claude_automation"
```

When prompted for a passphrase — **press Enter twice** (leave it blank).

Expected:
```
Your identification has been saved in C:\Users\dave.wain\.ssh\claude_automation
Your public key has been saved in C:\Users\dave.wain\.ssh\claude_automation.pub
```

---

### Step 4 — Add the key to the SSH agent (normal PowerShell)

```powershell
ssh-add "$env:USERPROFILE\.ssh\claude_automation"
```

Expected: `Identity added: ...\claude_automation (claude-network-automation)`

Verify it loaded:
```powershell
ssh-add -l
```

Expected: One line showing the key fingerprint.

---

### Step 5 — Copy the public key to Ubuntu (normal PowerShell)

Replace `ubuntu` with your Ubuntu username and `<UBUNTU_IP>` with the server IP.
You will be prompted for your Ubuntu password **this one time only**.

```powershell
Get-Content "$env:USERPROFILE\.ssh\claude_automation.pub" | ssh ubuntu@<UBUNTU_IP> "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
```

---

### Step 6 — Verify passwordless SSH works (normal PowerShell)

```powershell
ssh ubuntu@<UBUNTU_IP> "echo 'Key trust working'"
```

Expected (no password prompt):
```
Key trust working
```

If it still asks for a password, check the key was copied:
```powershell
ssh ubuntu@<UBUNTU_IP> "cat ~/.ssh/authorized_keys"
```
Your public key should appear. If the file is empty or missing, re-run Step 5.

---

### Step 7 — Create an SSH config entry (normal PowerShell)

This gives the Ubuntu server a short alias so commands are cleaner.
Replace `ubuntu` and `<UBUNTU_IP>` with your actual values.

```powershell
$entry = @"

Host ubuntu-ansible
    HostName <UBUNTU_IP>
    User ubuntu
    IdentityFile ~/.ssh/claude_automation
    StrictHostKeyChecking accept-new
"@
Add-Content "$env:USERPROFILE\.ssh\config" $entry
```

Test the alias:
```powershell
ssh ubuntu-ansible "uptime"
```

Expected (no password prompt): output like `12:00:00 up 5 days, ...`

---

### Step 8 — Tell Claude Code your alias

Once the above works, tell Claude Code:

> "My Ubuntu server alias is `ubuntu-ansible`"

---

## Task 2 — Allow passwordless sudo on Ubuntu (temporary)

Some setup steps require `sudo`. This avoids password prompts during automated runs.

SSH into Ubuntu and run:

```bash
echo "$USER ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/ansible-setup
sudo chmod 440 /etc/sudoers.d/ansible-setup
```

**Remove this when implementation is complete:**
```bash
sudo rm /etc/sudoers.d/ansible-setup
```

---

## Task 3 — Gather Cisco device credentials

Have these ready in your password manager before Phase 4 starts.
They are entered into the AWX web UI only — never into any file or this repository.

| Item | Notes |
|---|---|
| SSH username | Login username for your Cisco devices |
| SSH password | SSH login password |
| Enable password | Privileged exec password (may be the same as SSH password) |

---

## Task 4 — Choose your Ansible Vault password

During Phase 1, you will run:
```bash
echo 'YourVaultPassword' | sudo tee /opt/awx/vault-pass
```

This password encrypts the Cisco enable passwords stored in the playbook repo.

Store it in your password manager now — you will need it in two places:
1. Creating `/opt/awx/vault-pass` on Ubuntu (Phase 1)
2. Entering it as the AWX Vault credential in the web UI (Phase 4)

---

## Pre-Implementation Checklist

- [ ] OpenSSH client installed on Windows Server
- [ ] SSH agent service running and set to Automatic
- [ ] Key pair generated (`claude_automation` + `claude_automation.pub` in `~\.ssh\`)
- [ ] Key loaded in agent (`ssh-add -l` shows it)
- [ ] Passwordless SSH to Ubuntu confirmed (`ssh ubuntu-ansible "uptime"` — no password prompt)
- [ ] Passwordless sudo configured on Ubuntu
- [ ] Claude Code told the alias: `ubuntu-ansible`
- [ ] Cisco SSH username / password / enable password in password manager
- [ ] Ansible Vault password chosen and in password manager
