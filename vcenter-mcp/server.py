import json
import dataclasses
from typing import Optional
from mcp.server.fastmcp import FastMCP
from vcenter.config import VCenterConfig
from vcenter.providers.vcenter import VCenterProvider
from vcenter.models import DeployParams
from vcenter.exceptions import (
    TemplateNotFoundError, VMAlreadyExistsError, ClusterNotFoundError,
    ResourceNotFoundError, VCenterTaskError, VCenterConnectionError, AuthenticationError,
    DatastoreFullError,
)

mcp = FastMCP("vcenter-mcp")


def get_provider() -> VCenterProvider:
    return VCenterProvider(VCenterConfig.from_env())


def _to_json(obj) -> str:
    if dataclasses.is_dataclass(obj):
        return json.dumps(dataclasses.asdict(obj), indent=2)
    if isinstance(obj, list):
        return json.dumps([dataclasses.asdict(o) if dataclasses.is_dataclass(o) else o for o in obj], indent=2)
    return json.dumps(obj, indent=2)


def _dispatch(tool_name: str, arguments: dict) -> str:
    """Internal dispatcher used by tests and the tool handlers."""
    provider = get_provider()
    try:
        with provider:
            if tool_name == "list_templates":
                return _to_json(provider.list_templates())
            elif tool_name == "list_clusters":
                return _to_json(provider.list_clusters())
            elif tool_name == "list_datastores":
                return _to_json(provider.list_datastores(arguments["cluster"]))
            elif tool_name == "list_networks":
                return _to_json(provider.list_networks(arguments["cluster"]))
            elif tool_name == "list_resource_pools":
                return _to_json(provider.list_resource_pools(arguments["cluster"]))
            elif tool_name == "deploy_vm":
                params = DeployParams(
                    template_name=arguments["template_name"],
                    vm_name=arguments["vm_name"],
                    cluster=arguments["cluster"],
                    datastore=arguments["datastore"],
                    network=arguments["network"],
                    resource_pool=arguments.get("resource_pool", "Resources"),
                    cpu_count=arguments.get("cpu_count"),
                    memory_mb=arguments.get("memory_mb"),
                    power_on=arguments.get("power_on", True),
                )
                return _to_json(provider.deploy_vm(params))
    except TemplateNotFoundError as e:
        return json.dumps({"error": str(e), "available_templates": e.available})
    except VMAlreadyExistsError as e:
        return json.dumps({"error": str(e), "hint": "Choose a different vm_name."})
    except ClusterNotFoundError as e:
        return json.dumps({"error": str(e), "hint": "Use list_clusters to see available clusters."})
    except ResourceNotFoundError as e:
        return json.dumps({"error": str(e)})
    except DatastoreFullError as e:
        return json.dumps({"error": str(e), "hint": "Use list_datastores to find a datastore with more free space."})
    except AuthenticationError as e:
        return json.dumps({"error": str(e), "hint": "Check VCENTER_USER and VCENTER_PASSWORD."})
    except VCenterConnectionError as e:
        return json.dumps({"error": str(e)})
    except VCenterTaskError as e:
        return json.dumps({"error": f"vCenter task failed: {e}"})
    return json.dumps({"error": f"Unknown tool: {tool_name}"})


@mcp.tool()
def list_templates() -> str:
    """List all traditional VM templates in the vCenter inventory."""
    return _dispatch("list_templates", {})


@mcp.tool()
def list_clusters() -> str:
    """List all compute clusters with CPU and RAM utilisation for placement decisions."""
    return _dispatch("list_clusters", {})


@mcp.tool()
def list_datastores(cluster: str) -> str:
    """List datastores accessible from a cluster, sorted by free space descending."""
    return _dispatch("list_datastores", {"cluster": cluster})


@mcp.tool()
def list_networks(cluster: str) -> str:
    """List portgroups (standard and distributed) accessible from a cluster."""
    return _dispatch("list_networks", {"cluster": cluster})


@mcp.tool()
def list_resource_pools(cluster: str) -> str:
    """List resource pools within a cluster, including the root pool 'Resources'."""
    return _dispatch("list_resource_pools", {"cluster": cluster})


@mcp.tool()
def deploy_vm(
    template_name: str,
    vm_name: str,
    cluster: str,
    datastore: str,
    network: str,
    resource_pool: str = "Resources",
    cpu_count: Optional[int] = None,
    memory_mb: Optional[int] = None,
    power_on: bool = True,
) -> str:
    """Deploy a VM from a traditional vSphere template using CloneVM_Task.

    Call list_templates, list_clusters, list_datastores, list_networks, and
    list_resource_pools first to discover valid values for each parameter.
    """
    return _dispatch("deploy_vm", {
        "template_name": template_name,
        "vm_name": vm_name,
        "cluster": cluster,
        "datastore": datastore,
        "network": network,
        "resource_pool": resource_pool,
        "cpu_count": cpu_count,
        "memory_mb": memory_mb,
        "power_on": power_on,
    })


if __name__ == "__main__":
    mcp.run()
