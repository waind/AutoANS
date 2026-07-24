from abc import ABC, abstractmethod
from vcenter.models import VMTemplate, Cluster, Datastore, Network, ResourcePool, Folder, DeployParams, DeployResult


class HypervisorProvider(ABC):

    @abstractmethod
    def list_templates(self) -> list[VMTemplate]:
        """Return all VM templates available in the inventory."""

    @abstractmethod
    def list_clusters(self) -> list[Cluster]:
        """Return all compute clusters with CPU and RAM utilisation."""

    @abstractmethod
    def list_datastores(self, cluster: str) -> list[Datastore]:
        """Return datastores accessible from the cluster, sorted by free space descending."""

    @abstractmethod
    def list_networks(self, cluster: str) -> list[Network]:
        """Return portgroups accessible from the cluster."""

    @abstractmethod
    def list_resource_pools(self, cluster: str) -> list[ResourcePool]:
        """Return resource pools within the cluster, including the root pool."""

    @abstractmethod
    def list_folders(self, cluster: str) -> list[Folder]:
        """Return VM/template folders in the cluster's datacenter, as full paths
        (e.g. "Customers/BAP") for use as deploy_vm's folder parameter."""

    @abstractmethod
    def deploy_vm(self, params: DeployParams) -> DeployResult:
        """Clone a template to a new VM. Raises specific exceptions on failure."""

    def post_deploy_hook(self, result: DeployResult) -> None:
        """Phase 2 Ansible hook — intentionally no-op in this build."""

    # --- Template lifecycle (Phase 2) ---
    # Defaults raise NotImplementedError so providers that predate the
    # template-refresh workflow remain valid; "template" means golden image
    # in hypervisor-neutral terms (vSphere template, Hyper-V/SCVMM template).

    def list_vm_names(self) -> list[str]:
        """Return the names of all VMs and templates, for uniqueness checks."""
        raise NotImplementedError

    def convert_template_to_vm(self, template_name: str) -> dict:
        """Mark a template as a regular VM so it can be powered on and updated."""
        raise NotImplementedError

    def convert_vm_to_template(self, vm_name: str) -> dict:
        """Mark a powered-off VM back into a template."""
        raise NotImplementedError

    def snapshot_vm(self, vm_name: str, snapshot_name: str) -> dict:
        """Create a named snapshot."""
        raise NotImplementedError

    def revert_snapshot(self, vm_name: str, snapshot_name: str) -> dict:
        """Revert the VM to a named snapshot."""
        raise NotImplementedError

    def delete_snapshot(self, vm_name: str, snapshot_name: str) -> dict:
        """Remove a named snapshot."""
        raise NotImplementedError

    def power_on_vm(self, vm_name: str) -> dict:
        """Power on a VM."""
        raise NotImplementedError

    def shutdown_vm(self, vm_name: str) -> dict:
        """Cleanly shut down the guest OS via tools integration."""
        raise NotImplementedError

    def get_guest_ip(self, vm_name: str) -> dict:
        """Return the guest's primary IP as reported by tools integration."""
        raise NotImplementedError
