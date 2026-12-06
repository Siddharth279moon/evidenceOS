"""OIDC-driven ECS deployment with a one-off migration and service rollback."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, cast

import boto3

SERVICES = ("reranker", "worker", "dispatcher", "api", "web")
REGISTER_KEYS = (
    "family",
    "taskRoleArn",
    "executionRoleArn",
    "networkMode",
    "containerDefinitions",
    "volumes",
    "placementConstraints",
    "requiresCompatibilities",
    "cpu",
    "memory",
    "runtimePlatform",
    "ephemeralStorage",
    "pidMode",
    "ipcMode",
    "proxyConfiguration",
    "inferenceAccelerators",
    "enableFaultInjection",
)
IMAGE = re.compile(r"^[^\s]+@sha256:[0-9a-f]{64}$")


def outputs(stack: str) -> dict[str, str]:
    client = boto3.client("cloudformation")
    stacks = client.describe_stacks(StackName=stack)["Stacks"]
    if len(stacks) != 1 or stacks[0]["StackStatus"] not in {
        "CREATE_COMPLETE",
        "UPDATE_COMPLETE",
        "UPDATE_ROLLBACK_COMPLETE",
    }:
        raise RuntimeError("staging stack is not stable")
    return {item["OutputKey"]: item["OutputValue"] for item in stacks[0]["Outputs"]}


def definition(name: str) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        boto3.client("ecs").describe_task_definition(taskDefinition=f"evidenceos-staging-{name}")[
            "taskDefinition"
        ],
    )


def register(name: str, image: str) -> str:
    previous = definition(name)
    candidate = {key: previous[key] for key in REGISTER_KEYS if key in previous}
    containers = candidate["containerDefinitions"]
    if len(containers) != 1:
        raise RuntimeError("expected one container per EvidenceOS task")
    containers[0]["image"] = image
    return str(
        boto3.client("ecs").register_task_definition(**candidate)["taskDefinition"][
            "taskDefinitionArn"
        ]
    )


def one_off(name: str, image: str, config: dict[str, str]) -> None:
    ecs = boto3.client("ecs")
    task_definition = register(name, image)
    result = ecs.run_task(
        cluster=config["Cluster"],
        taskDefinition=task_definition,
        count=1,
        launchType="FARGATE",
        platformVersion="1.4.0",
        networkConfiguration={
            "awsvpcConfiguration": {
                "subnets": [config["PrivateSubnetA"], config["PrivateSubnetB"]],
                "securityGroups": [config["TaskSecurityGroup"]],
                "assignPublicIp": "DISABLED",
            }
        },
    )
    if result.get("failures") or len(result.get("tasks", [])) != 1:
        raise RuntimeError(f"{name} task could not start")
    arn = result["tasks"][0]["taskArn"]
    ecs.get_waiter("tasks_stopped").wait(
        cluster=config["Cluster"],
        tasks=[arn],
        WaiterConfig={
            "Delay": 10,
            "MaxAttempts": 180 if name == "endpoint-evaluation" else 90,
        },
    )
    stopped = ecs.describe_tasks(cluster=config["Cluster"], tasks=[arn])["tasks"][0]
    containers = stopped.get("containers", [])
    if len(containers) != 1 or containers[0].get("exitCode") != 0:
        raise RuntimeError(f"{name} task failed; check restricted CloudWatch logs")
    print(f"{name} one-off task passed")


def service_state(cluster: str, name: str) -> str:
    result = boto3.client("ecs").describe_services(
        cluster=cluster, services=[f"evidenceos-staging-{name}"]
    )
    services = result.get("services", [])
    if len(services) != 1 or services[0]["status"] != "ACTIVE":
        raise RuntimeError(f"staging {name} service is unavailable")
    return str(services[0]["taskDefinition"])


def update(cluster: str, name: str, task_definition: str) -> None:
    ecs = boto3.client("ecs")
    service_name = f"evidenceos-staging-{name}"
    ecs.update_service(cluster=cluster, service=service_name, taskDefinition=task_definition)
    ecs.get_waiter("services_stable").wait(
        cluster=cluster, services=[service_name], WaiterConfig={"Delay": 15, "MaxAttempts": 60}
    )
    if service_state(cluster, name) != task_definition:
        raise RuntimeError(f"{name} did not stabilize on requested revision")


def rollback(cluster: str, previous: dict[str, str]) -> None:
    failures = []
    for name in reversed(SERVICES):
        try:
            update(cluster, name, previous[name])
        except Exception:
            failures.append(name)
    if failures:
        raise RuntimeError("rollback failed for: " + ", ".join(failures))
    print("previous task definitions restored and stable")


def deploy(args: argparse.Namespace) -> None:
    if not IMAGE.fullmatch(args.app_image) or not IMAGE.fullmatch(args.web_image):
        raise ValueError("deployment requires immutable ECR digest references")
    config = outputs(args.stack)
    if not args.url:
        raise ValueError("staging HTTPS URL is required")
    if config["HttpsUrl"] != args.url or not args.url.startswith("https://"):
        raise ValueError("HTTPS URL must match the staging stack output")
    cluster = config["Cluster"]
    previous = {name: service_state(cluster, name) for name in SERVICES}
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(
        json.dumps({"cluster": cluster, "previous": previous}, indent=2) + "\n", encoding="utf-8"
    )
    one_off("migration", args.app_image, config)
    try:
        for name in SERVICES:
            image = args.web_image if name == "web" else args.app_image
            update(cluster, name, register(name, image))
        import subprocess

        subprocess.run([sys.executable, "scripts/p14_https_smoke.py", args.url], check=True)
        one_off("evaluation", args.app_image, config)
        one_off("endpoint-evaluation", args.app_image, config)
        one_off("provider-smoke", args.app_image, config)
    except Exception:
        rollback(cluster, previous)
        raise
    print(
        "staging deployment, HTTPS, P10 component and endpoint evaluations, "
        "and provider gate passed"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", required=True)
    parser.add_argument("--url")
    parser.add_argument("--app-image")
    parser.add_argument("--web-image")
    parser.add_argument(
        "--manifest", type=Path, default=Path("evaluation/p14/deploy/previous.json")
    )
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--bootstrap-migrate", action="store_true")
    args = parser.parse_args()
    try:
        if args.bootstrap_migrate:
            if not args.app_image or not IMAGE.fullmatch(args.app_image):
                raise ValueError("bootstrap migration requires immutable app image")
            one_off("migration", args.app_image, outputs(args.stack))
        elif args.rollback:
            record = json.loads(args.manifest.read_text(encoding="utf-8"))
            if record["cluster"] != outputs(args.stack)["Cluster"]:
                raise ValueError("rollback manifest targets a different cluster")
            rollback(record["cluster"], record["previous"])
        else:
            deploy(args)
    except Exception:
        print(
            "staging deployment failed; inspect restricted task and service events", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
