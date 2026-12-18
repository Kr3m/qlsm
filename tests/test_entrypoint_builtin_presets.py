"""entrypoint.sh seeds configs/presets/_builtin from the image on every start.

On a git clone install ./configs is the checkout itself, bind-mounted at
/app/configs, and _builtin is tracked. The containers run as root and the seed
copies with cp -a, so unless the seeded tree is handed back to the owner of
./configs, the next `git pull` as the install user cannot create files in it
and stops halfway through.

The real ownership change needs root, so these tests run the real entrypoint
against a temporary /app with a fake `chown` that records how it was called.
"""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SEEDED_FILE = Path('default-minqlxtended') / 'scripts' / 'match_demos.py'


def test_seeded_builtin_presets_take_the_owner_of_configs(tmp_path):
    app = make_app_dir(tmp_path)

    result = run_entrypoint(tmp_path, app)

    assert result.returncode == 0, result.stdout + result.stderr
    builtin = app / 'configs' / 'presets' / '_builtin'
    assert (builtin / SEEDED_FILE).read_text() == 'image copy\n'
    calls = read_chown_calls(tmp_path)
    assert [args for args, _ in calls] == [
        f'-R --reference={app}/configs {builtin}',
    ]
    # It ran after the copy, over everything the copy put there.
    _, files_at_chown = calls[0]
    assert str(SEEDED_FILE) in files_at_chown
    assert 'default/server.cfg' in files_at_chown


def test_a_failed_chown_does_not_stop_the_container(tmp_path):
    # e.g. ./configs on NFS with root_squash, or a Docker Desktop mount that
    # refuses chown: the seed still worked, so keep starting.
    app = make_app_dir(tmp_path)

    result = run_entrypoint(tmp_path, app, FAKE_CHOWN_EXIT='1')

    assert result.returncode == 0, result.stdout + result.stderr
    assert (app / 'configs' / 'presets' / '_builtin' / SEEDED_FILE).exists()
    assert '[entrypoint] WARNING: could not give' in result.stdout
    assert len(read_chown_calls(tmp_path)) == 1


def make_app_dir(tmp_path):
    """An /app with the image's built-in presets and a git-clone ./configs."""
    app = tmp_path / 'app'
    image_builtin = app / '.image-defaults' / 'presets' / '_builtin'
    write(image_builtin / 'default' / 'server.cfg', 'image copy\n')
    write(image_builtin / SEEDED_FILE, 'image copy\n')
    # A git clone install already has the tracked _builtin folder.
    write(app / 'configs' / 'presets' / '_builtin' / 'default' / 'server.cfg', 'checkout\n')
    (app / 'data').mkdir()
    return app


def run_entrypoint(tmp_path, app, **env_overrides):
    script = (ROOT / 'entrypoint.sh').read_text().replace('/app/', f'{app}/')
    assert '/app/' not in script.replace(f'{app}/', '')
    entrypoint = tmp_path / 'entrypoint.sh'
    entrypoint.write_text(script)

    fakebin = tmp_path / 'fakebin'
    fakebin.mkdir()
    # Logs its arguments, then (after "::") the files under its last argument
    # at the moment it ran.
    write_executable(
        fakebin / 'chown',
        """#!/bin/sh
for target; do :; done
files=$(cd "$target" && find . -type f | sed 's|^\\./||' | sort | tr '\\n' ' ')
printf '%s :: %s\\n' "$*" "$files" >> "$CHOWN_LOG"
exit "${FAKE_CHOWN_EXIT:-0}"
""",
    )

    env = os.environ.copy()
    env.pop('RUN_MIGRATIONS', None)  # the worker/poller/rcon path: seed only
    env.update(env_overrides)
    env['SECRET_KEY'] = 'test'
    env['CHOWN_LOG'] = str(tmp_path / 'chown.log')
    env['PATH'] = f"{fakebin}:{env['PATH']}"

    return subprocess.run(
        ['sh', str(entrypoint), 'true'],
        env=env,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def read_chown_calls(tmp_path):
    log = tmp_path / 'chown.log'
    if not log.exists():
        return []
    calls = []
    for line in log.read_text().splitlines():
        args, _, files = line.partition(' :: ')
        calls.append((args, files.split()))
    return calls


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def write_executable(path, content):
    path.write_text(content)
    path.chmod(0o755)
