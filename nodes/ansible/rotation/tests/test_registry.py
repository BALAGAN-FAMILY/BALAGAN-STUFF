import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("fail", [False, True])
def test_private_pull_removes_credentials_even_on_failure(tmp_path, fail):
    binary = shutil.which("ansible-playbook")
    if binary is None:
        pytest.skip("Ansible required")
    config = tmp_path / "private.json"
    secret = "synthetic-private-registry-token"
    config.write_text(json.dumps({"auths": {"ghcr.io": {"auth": secret}}}))
    config.chmod(0o600)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib,sys,os,json\n"
        "assert sys.argv[1]=='--config'\n"
        "p=pathlib.Path(sys.argv[2])/'config.json'\n"
        "assert p.stat().st_mode & 0o777 == 0o600\n"
        "assert json.loads(p.read_text())['auths']['ghcr.io']['auth']\n"
        "assert sys.argv[3]=='pull' and '@sha256:' in sys.argv[4]\n"
        "sys.exit(int(os.environ['FAIL_PULL']))\n"
    )
    docker.chmod(0o700)
    tasks = Path(__file__).resolve().parents[1] / "tasks/image.yml"
    work = tmp_path / "candidate"
    document = [{"hosts": "localhost", "gather_facts": False, "vars": {
        "rotation_work_dir": str(work), "rotation_registry_config_file": str(config),
        "rotation_image": {"key": "node_agent", "value": {
            "ref": "ghcr.io/example/agent@sha256:" + "1" * 64}}},
        "tasks": [{"ansible.builtin.include_tasks": str(tasks)}]}]
    play = tmp_path / "play.json"
    play.write_text(json.dumps(document))
    result = subprocess.run(
        [binary, "-i", "localhost,", "-c", "local", str(play)],
        env={**os.environ, "PATH": str(bindir) + os.pathsep + os.environ["PATH"],
             "FAIL_PULL": str(int(fail)), "ANSIBLE_NOCOLOR": "1"},
        capture_output=True, text=True, timeout=60,
    )
    assert (result.returncode != 0) is fail, result.stdout + result.stderr
    assert not (work / "registry-credentials").exists()
    assert config.is_file()
    assert secret not in result.stdout + result.stderr
