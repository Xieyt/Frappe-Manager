"""Contract test: a failed docker command never carries a credential into the message operators
and CI logs keep. Provisioning containers take their token as `--env NAME=value`, and a CI log
outlives the run that printed it."""

from frappe_manager.docker.docker_exceptions import DockerException
from frappe_manager.docker.subprocess_output import SubprocessOutput

TOKEN = "ghp_0123456789abcdef0123456789abcdef0123"


def _message(command: list[str], stdout: list[str] | None = None, stderr: list[str] | None = None) -> str:
    return str(
        DockerException(
            command,
            SubprocessOutput(stdout=stdout or [], stderr=stderr or [], combined=[], exit_code=1),
        )
    )


def test_a_token_passed_as_an_environment_variable_is_masked():
    msg = _message(["docker", "run", "--env", f"GITHUB_TOKEN={TOKEN}", "image"])

    assert TOKEN not in msg
    assert "GITHUB_TOKEN=***" in msg


def test_a_token_echoed_by_the_failing_command_is_masked():
    msg = _message(["docker", "run", "image"], stderr=[f"fatal: GIT_TOKEN={TOKEN} rejected"])

    assert TOKEN not in msg


def test_the_rest_of_the_command_still_reads_normally():
    msg = _message(["docker", "run", "--env", "DOCKER_HOST=unix:///var/run/docker.sock", "image", "-c", "bench"])

    assert "DOCKER_HOST=unix:///var/run/docker.sock" in msg
    assert "image -c bench" in msg
