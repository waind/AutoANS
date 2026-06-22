from abc import ABC, abstractmethod
from vcenter.models import VMTemplate, Cluster, Datastore, Network, ResourcePool, DeployParams, DeployResult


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
    def deploy_vm(self, params: DeployParams) -> DeployResult:
        """Clone a template to a new VM. Raises specific exceptions on failure."""

    def post_deploy_hook(self, result: DeployResult) -> None:
        """Phase 2 Ansible hook — intentionally no-op in this build."""
