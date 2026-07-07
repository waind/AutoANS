class VCenterConnectionError(Exception):
    """Raised when pyVmomi cannot connect to vCenter."""


class AuthenticationError(Exception):
    """Raised when vCenter rejects credentials."""


class TemplateNotFoundError(Exception):
    def __init__(self, name: str, available: list[str]):
        self.name = name
        self.available = available
        super().__init__(f"Template '{name}' not found. Available: {', '.join(available)}")


class DatastoreFullError(Exception):
    def __init__(self, name: str, free_gb: float, required_gb: float):
        super().__init__(
            f"Datastore '{name}' has {free_gb:.1f} GB free but {required_gb:.1f} GB is required."
        )


class VMAlreadyExistsError(Exception):
    def __init__(self, name: str):
        super().__init__(f"A VM named '{name}' already exists in vCenter.")


class ClusterNotFoundError(Exception):
    def __init__(self, name: str):
        super().__init__(f"Cluster '{name}' not found.")


class ResourceNotFoundError(Exception):
    def __init__(self, resource_type: str, name: str):
        super().__init__(f"{resource_type} '{name}' not found.")


class InsufficientMemoryError(Exception):
    def __init__(self, cluster: str, best_available_mb: int, required_mb: int):
        super().__init__(
            f"No host in cluster '{cluster}' has enough free memory. "
            f"Best available: {best_available_mb} MB, required: {required_mb} MB."
        )


class VCenterTaskError(Exception):
    """Raised when a vCenter async task fails."""
