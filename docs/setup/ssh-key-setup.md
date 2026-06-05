# SSH Key Setup Guide

This document covers all credential and SSH setup required before implementation begins.
Complete these steps once — nothing here needs to be repeated.

---

## Overview

| Credential | Where it lives | You set it when |
|---|---|---|
| Windows → Ubuntu SSH key | Windows SSH agent (memory) | Task 1 below |
| Cisco device SSH password | AWX web UI | During AWX configuration (Phase 4) |
| Cisco enable password | Ansible Vault on Ubuntu | During playbook setup (Phase 3) |
| Ansible Vault password | `/opt/awx/vault-pass` on Ubuntu | During Ubuntu setup (Phase 1) |
| NetBox API token | AWX web UI | Auto-generated — you paste it in |

---

## Task 1 — Windows SSH Key Setup

This allows Claude Code to run commands on your Ubuntu server securely via SSH.
The private key stays in Windows memory (SSH agent) and is never stored in any file
that Claude can read or commit.

### Step 1 — Open PowerShell as your normal user (not Administrator)

```powershell
# Check if OpenSSH client is installed (built into Windows 10/Server 2019+)
Get-WindowsCapability -Online -Name OpenSSH.Client*
```

Expected: `State : Installed`. If not installed:

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0
```

---

### Step 2 — Generate an SSH key pair

```powershell
ssh-keygen -t ed25519 -C "claude-network-automation" -f "$env:USERPROFILE\.ssh\claude_automation"
```

When prompted:
- **Passphrase:** press Enter twice for no passphrase (this key is only used locally by Claude Code — a passphrase would require entering it each session)

Expected output:
```
Your identification has been saved in C:\Users\<you>\.ssh\claude_automation
Your public key has been saved in C:\Users\<you>\.ssh\claude_automation.pub
```

---

### Step 3 — Start the SSH agent and add the key

```powershell
# Start the ssh-agent service and set it to automatic
Get-Service ssh-agent | Set-Service -StartupType Automatic
Start-Service ssh-agent

# Add the key to the agent
ssh-add "$env:USERPROFILE\.ssh\claude_automation"
```

Expected: `Identity added: ...\claude_automation (claude-network-automation)`

---

### Step 4 — Copy the public key to your Ubuntu server

Run this from PowerShell (replace `ubuntu` and `<UBUNTU_IP>` with your actual username and IP):

```powershell
$pubkey = Get-Content "$env:USERPROFILE\.ssh\claude_automation.pub"
ssh ubuntu@<UBUNTU_IP> "mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '$pubkey' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
```

You will be prompted for your Ubuntu SSH password **this one time only**.

---

### Step 5 — Verify passwordless SSH works

```powershell
ssh ubuntu@<UBUNTU_IP> "echo 'SSH key auth working'"
```

Expected output (no password prompt):
```
SSH key auth working
```

If it still prompts for a password, check Step 4 ran correctly:

```powershell
ssh ubuntu@<UBUNTU_IP> "cat ~/.ssh/authorized_keys"
```

Your public key should appear on its own line.

---

### Step 6 — Add Ubuntu host to SSH config (makes commands cleaner)

Create or append to `C:\Users\<you>\.ssh\config`:

```powershell
$sshConfig = @"

Host ubuntu-ansible
    HostName <UBUNTU_IP>
    User ubuntu
    IdentityFile ~/.ssh/claude_automation
    StrictHostKeyChecking accept-new
"@

Add-Content "$env:USERPROFILE\.ssh\config" $sshConfig
```

Test with the alias:

```powershell
ssh ubuntu-ansible "uptime"
```

---

### Step 7 — Tell Claude Code the Ubuntu hostname alias

Once the above is working, tell Claude Code:

> "My Ubuntu server alias is `ubuntu-ansible`"

Claude Code will use `ssh ubuntu-ansible 'command'` for all remote tasks.

---

## Task 2 — Ubuntu: Prepare sudo access for setup commands

Several setup steps require `sudo`. To avoid being prompted for a password during
automated runs, add a temporary passwordless sudo rule on Ubuntu.

SSH into Ubuntu manually and run:

```bash
# Add your user to sudoers for the duration of setup
echo "$USER ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/ansible-setup
sudo chmod 440 /etc/sudoers.d/ansible-setup
```

> **Important:** Once the implementation plan is complete, remove this with:
> ```bash
> sudo rm /etc/sudoers.d/ansible-setup
> ```

---

## Task 3 — Prepare Cisco device credentials (for later)

You will need the following ready to enter into AWX's web UI during Phase 4 of
the implementation plan. Write them down somewhere secure (password manager recommended):

| Item | Notes |
|---|---|
| SSH username | The username used to SSH into your Cisco devices |
| SSH password | The SSH login password |
| Enable password | The `enable` / privileged exec password (can be the same or different) |

These are entered directly into the AWX browser UI and are **never stored on this
Windows machine or in any file in this repository**.

---

## Task 4 — Decide your Ansible Vault password

During Phase 1 of the implementation plan, you will create the file
`/opt/awx/vault-pass` on Ubuntu containing a single password. This password
encrypts the `vault.yml` files that hold your Cisco enable passwords.

Choose a strong password now and store it in your password manager.
You will need it in two places:
1. Typed once into the Ubuntu terminal to create `/opt/awx/vault-pass`
2. Entered into AWX as a **Vault credential** during Phase 4

---

## Checklist Before Starting Implementation

- [ ] SSH key generated on Windows (`claude_automation`)
- [ ] SSH agent running and key loaded (`ssh-add -l` shows the key)
- [ ] Passwordless SSH to Ubuntu works (`ssh ubuntu-ansible "uptime"`)
- [ ] Temporary passwordless sudo configured on Ubuntu
- [ ] Claude Code told the Ubuntu alias (`ubuntu-ansible`)
- [ ] Cisco SSH username/password/enable password saved in password manager
- [ ] Ansible Vault password chosen and saved in password manager

Once all boxes are checked, let Claude Code know and implementation can begin.
