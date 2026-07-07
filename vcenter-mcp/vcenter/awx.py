import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

DEFAULT_DATA = Path(__file__).resolve().parent.parent / "sample_data" / "jobs.json"


class AWXError(Exception):
    """Raised for unknown workflows or job ids."""


class AWXClient(ABC):
    """Interface the real AWX REST client will implement identically."""

    @abstractmethod
    def launch_workflow(self, workflow: str, extra_vars: dict) -> dict:
        """Launch a workflow job template; returns job id, url, status."""

    @abstractmethod
    def get_job(self, job_id: int) -> dict:
        """Return job status, stage progress and output."""


class _SafeVars(dict):
    def __missing__(self, key):
        return "{" + key + "}"


class MockAWX(AWXClient):
    """Demo-mode AWX: canned job stages from sample_data/jobs.json.

    Each get_job poll advances the job one stage, so the demo shows a
    workflow progressing to completion. Jobs live in shared module state.
    """

    _jobs: dict = {}
    _next_id: int = 1042

    def __init__(self, data_path: Optional[Path] = None):
        path = Path(data_path) if data_path else DEFAULT_DATA
        with open(path, encoding="utf-8") as f:
            self._data = json.load(f)

    @classmethod
    def reset(cls) -> None:
        cls._jobs = {}
        cls._next_id = 1042

    def launch_workflow(self, workflow: str, extra_vars: dict) -> dict:
        workflows = self._data["workflows"]
        if workflow not in workflows:
            raise AWXError(f"Unknown workflow '{workflow}'. Available: {', '.join(sorted(workflows))}")
        os_type = extra_vars.get("os_type", "windows")
        if os_type not in workflows[workflow]:
            raise AWXError(f"Workflow '{workflow}' has no {os_type} track.")

        job_id = MockAWX._next_id
        MockAWX._next_id += 1
        MockAWX._jobs[job_id] = {
            "workflow": workflow,
            "stages": workflows[workflow][os_type],
            "extra_vars": extra_vars,
            "cursor": 0,
        }
        return {
            "job_id": job_id,
            "workflow": workflow,
            "status": "pending",
            "url": f"{self._data['awx_url']}/#/jobs/workflow/{job_id}/output",
        }

    def get_job(self, job_id: int) -> dict:
        job = MockAWX._jobs.get(job_id)
        if job is None:
            raise AWXError(f"Unknown job id {job_id}.")

        # Advance one stage per poll until complete.
        if job["cursor"] < len(job["stages"]):
            job["cursor"] += 1

        fmt = _SafeVars(job["extra_vars"])
        if isinstance(fmt.get("features"), list):
            fmt["features"] = ", ".join(fmt["features"]) or "none"

        stages, output = [], []
        for i, stage in enumerate(job["stages"]):
            if i < job["cursor"]:
                stages.append({"stage": stage["stage"], "status": "successful"})
                output.extend(line.format_map(fmt) for line in stage["output"])
            elif i == job["cursor"]:
                stages.append({"stage": stage["stage"], "status": "running"})
            else:
                stages.append({"stage": stage["stage"], "status": "pending"})

        done = job["cursor"] >= len(job["stages"])
        return {
            "job_id": job_id,
            "workflow": job["workflow"],
            "status": "successful" if done else "running",
            "stages": stages,
            "output": output,
            "url": f"{self._data['awx_url']}/#/jobs/workflow/{job_id}/output",
            "extra_vars": dict(job["extra_vars"]),
        }
