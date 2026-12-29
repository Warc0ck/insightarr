"""Run disposable browser stacks from the checkout. No host ports or external test network."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import secrets
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
SUITES = ("tables091", "service091", "schedule091", "users081", "ui092", "alerts093")


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def stack(args, engine, suite):
    name = "ia-test-" + secrets.token_hex(8)
    with ExitStack() as cleanup:
        docker("network", "create", "--internal", name)
        cleanup.callback(docker, "network", "rm", name)
        for volume in (name, name+"-artifacts"):
            docker("volume", "create", volume)
            cleanup.callback(docker, "volume", "rm", volume)
        common = ("--pull=never", "--network", name)
        service = ("run", "-d", *common, "--read-only", "--cap-drop=ALL", "--tmpfs", "/tmp")
        fixture = docker(*service, "--network-alias", "fixtures", "--no-healthcheck",
                         "-v", f"{ROOT}/tests/fixture.py:/fixture.py:ro", args.image, "python", "/fixture.py")
        cleanup.callback(docker, "rm", "-f", fixture)
        stages = [("seed", args.image)]
        if suite == "upgrade100":
            stages = [("seed", args.previous), ("upgrade", args.image),
                      ("rollback", args.previous), ("return", args.image)]
        for stage, image in stages:
            app = docker(*service, "--network-alias", "insightarr", "-e", "TZ=Europe/Helsinki",
                         "-v", name+":/config", image)
            try:
                for _ in range(60):
                    if docker("inspect", "-f", "{{.State.Health.Status}}", app) == "healthy":
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError("Application did not become healthy")
                script = [f"/work/tests/{suite}.cjs"]
                if suite == "upgrade100":
                    script.append(stage)
                print(suite, stage, engine, flush=True)
                subprocess.run(["docker", "run", "--rm", *common, "--shm-size=256m",
                                "-e", "NODE_PATH=/work/node_modules", "-v", name+":/inspect:ro",
                                "-v", name+"-artifacts:/artifacts", "-v", f"{ROOT}/tests:/work/tests:ro",
                                args.browser, "node", *script, engine], check=True)
            finally:
                docker("stop", app)
                docker("rm", app)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="insightarr:local")
    parser.add_argument("--browser", default="insightarr-browser:local")
    parser.add_argument("--previous", help="Local 0.9.3 image for an additional four-stage upgrade test")
    parser.add_argument("--engine", choices=("chromium", "webkit"))
    parser.add_argument("--suite", choices=(*SUITES, "upgrade100"))
    args = parser.parse_args()
    if args.suite == "upgrade100" and not args.previous:
        parser.error("upgrade100 requires --previous")
    suites = (args.suite,) if args.suite else (*SUITES, *(("upgrade100",) if args.previous else ()))
    for engine in ([args.engine] if args.engine else ["chromium", "webkit"]):
        for suite in suites:
            stack(args, engine, suite)
