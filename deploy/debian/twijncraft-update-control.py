#!/usr/bin/env python3
import json
import subprocess
import sys


UPDATE_SERVICE = "update-twijncraft.service"
UPDATE_TIMER = "update-twijncraft.timer"
ALLOWED_ACTIONS = {"status", "start", "auto-enable", "auto-disable"}


def run_command(arguments, check=True):
    result = subprocess.run(
        arguments,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(detail or f"{arguments[0]} failed.")
    return result


def unit_properties(unit):
    result = run_command(
        [
            "/usr/bin/systemctl",
            "show",
            unit,
            "--property=ActiveState",
            "--property=SubState",
            "--property=Result",
            "--property=ExecMainStartTimestamp",
        ]
    )
    return dict(
        line.split("=", 1)
        for line in result.stdout.splitlines()
        if "=" in line
    )


def update_status():
    properties = unit_properties(UPDATE_SERVICE)
    active = properties.get("ActiveState") in {
        "active",
        "activating",
        "deactivating",
    }
    started = bool(properties.get("ExecMainStartTimestamp"))
    result = properties.get("Result", "")
    if active:
        state = "running"
    elif started and result == "success":
        state = "success"
    elif started:
        state = "failed"
    else:
        state = "idle"

    timer = run_command(
        ["/usr/bin/systemctl", "is-enabled", UPDATE_TIMER],
        check=False,
    )
    next_run = run_command(
        [
            "/usr/bin/systemctl",
            "show",
            UPDATE_TIMER,
            "--property=NextElapseUSecRealtime",
            "--value",
        ],
        check=False,
    )
    logs = run_command(
        [
            "/usr/bin/journalctl",
            "--unit",
            UPDATE_SERVICE,
            "--lines=60",
            "--no-pager",
            "--output=cat",
        ]
    )
    next_run_value = next_run.stdout.strip()
    return {
        "state": state,
        "running": active,
        "result": result,
        "startedAt": properties.get("ExecMainStartTimestamp", ""),
        "automatic": timer.stdout.strip() in {"enabled", "enabled-runtime"},
        "nextRun": (
            next_run_value if next_run_value and next_run_value != "n/a" else None
        ),
        "logs": logs.stdout[-12000:],
    }


def perform_action(action):
    if action == "status":
        return update_status()
    if action == "start":
        active = run_command(
            [
                "/usr/bin/systemctl",
                "show",
                UPDATE_SERVICE,
                "--property=ActiveState",
                "--value",
            ],
            check=False,
        )
        if active.stdout.strip() in {"active", "activating", "deactivating"}:
            return {"started": False, "message": "An update is already running."}
        run_command(
            ["/usr/bin/systemctl", "--no-block", "start", UPDATE_SERVICE]
        )
        return {"started": True}
    if action == "auto-enable":
        run_command(
            ["/usr/bin/systemctl", "enable", "--now", UPDATE_TIMER]
        )
        return {"automatic": True}
    if action == "auto-disable":
        run_command(
            ["/usr/bin/systemctl", "disable", "--now", UPDATE_TIMER]
        )
        return {"automatic": False}
    raise ValueError("Unsupported update-control action.")


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ALLOWED_ACTIONS:
        print("Unsupported update-control action.", file=sys.stderr)
        return 2
    try:
        print(json.dumps(perform_action(sys.argv[1])))
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"Update control failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
