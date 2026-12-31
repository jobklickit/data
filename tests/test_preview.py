"""Run the actual Make target against a fake Docker CLI; no daemon is needed."""

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]


def run_preview(tmp_path, *, fail_app=False):
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "with open(os.environ['PREVIEW_CALLS'], 'a') as stream:\n"
        "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if 'up' in sys.argv and sys.argv[-1] == 'app' "
        "and os.environ.get('PREVIEW_FAIL_APP') == '1':\n"
        "    sys.exit(1)\n"
        "if 'logs' in sys.argv:\n"
        "    print('fixture startup failure: missing dependency')\n"
    )
    docker.chmod(0o755)
    calls = tmp_path / "calls.jsonl"
    result = subprocess.run(
        ["make", "--no-print-directory", "preview"],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "PREVIEW_CALLS": str(calls),
            "PREVIEW_FAIL_APP": "1" if fail_app else "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, [json.loads(line) for line in calls.read_text().splitlines()]


def test_preview_refreshes_app_dependencies_before_starting_the_proxy(tmp_path):
    result, calls = run_preview(tmp_path)
    assert result.returncode == 0, result.stderr
    assert [call[-1] for call in calls] == ["db", "frontend", "app", "proxy"]
    app_start = calls[2]
    assert "--build" in app_start and "--no-build" not in app_start
    assert "--wait" in app_start


def test_failed_app_health_check_prints_logs_and_stops_before_proxy(tmp_path):
    result, calls = run_preview(tmp_path, fail_app=True)
    assert result.returncode != 0
    assert "logs" in calls[-1] and calls[-1][-1] == "app"
    assert "fixture startup failure: missing dependency" in result.stdout
    assert not any(call[-1] == "proxy" for call in calls)
