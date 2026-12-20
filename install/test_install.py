import json
import os
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
INSTALL_SH = HERE / "install.sh"
UNINSTALL_SH = HERE / "uninstall.sh"
PRESTART_SH = HERE / "prestart.sh"
WATCHDOG_SH = HERE / "watchdog.sh"
COLONY_ADMIN = HERE / "colony-admin"
EXAMPLE_INIT = PROJECT / "tools" / "testdata" / "example_init.c"


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def parse_env(path):
    values = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.fakebin = self.base / "fakebin"
        self.fakebin.mkdir()
        self.systemctl_log = self.base / "systemctl.log"
        self.chown_log = self.base / "chown.log"
        self.active_units = ""
        self.write_fake_commands()

    def write_fake_commands(self):
        uid = os.getuid()
        gid = os.getgid()
        import pwd
        group = pwd.getpwuid(uid).pw_name
        user = pwd.getpwuid(uid).pw_name
        self.write_exec(self.fakebin / "id", f"""#!/bin/bash
case "$1" in
  -u)
    if [[ $# -ge 2 ]]; then echo {uid}; else echo 0; fi ;;
  -g)
    if [[ $# -ge 2 ]]; then echo {gid}; else echo {gid}; fi ;;
  -G) echo {gid} ;;
  -gn)
    if [[ $# -ge 2 ]]; then echo {shlex.quote(group)}; else echo {shlex.quote(group)}; fi ;;
  -un) echo {shlex.quote(user)} ;;
  *) echo 0 ;;
esac
""")
        self.write_exec(self.fakebin / "chown", f"""#!/bin/bash
printf '%s\\n' "$*" >> {shlex.quote(str(self.chown_log))}
exit 0
""")
        self.write_exec(self.fakebin / "runuser", """#!/bin/bash
while [[ $# -gt 0 && "$1" != "--" ]]; do shift; done
if [[ "${1:-}" == "--" ]]; then shift; fi
exec "$@"
""")
        self.write_exec(self.fakebin / "systemctl", f"""#!/bin/bash
echo "$*" >> {shlex.quote(str(self.systemctl_log))}
case "$1" in
  cat)
    unit="$2"
    if [[ -f "$COLONY_ROOT/etc/systemd/system/$unit" ]]; then
      cat "$COLONY_ROOT/etc/systemd/system/$unit"
    else
      exit 1
    fi
    ;;
  show)
    unit="${{@: -1}}"
    prop="$*"
    if [[ " {self.active_units} " == *"$unit"* || " ${{FAKE_ACTIVE_UNITS:-}} " == *" $unit "* ]]; then
      if [[ "$prop" == *SubState* ]]; then echo running; else echo active; fi
    else
      echo inactive
    fi
    ;;
  is-active)
    unit="${{@: -1}}"
    if [[ " ${{FAKE_ACTIVE_UNITS:-}} " == *" $unit "* ]]; then
      echo active
    else
      echo inactive
      exit 3
    fi
    ;;
  *)
    exit 0
    ;;
esac
""")

    def write_exec(self, path, text):
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def setup_numpy_fake(self):
        real_python = sys.executable
        self.write_exec(self.fakebin / "python3", f"""#!/bin/bash
if [[ "$*" == *"import numpy, PIL"* ]]; then
  exit 0
fi
exec {shlex.quote(real_python)} "$@"
""")

    def setup_web_fakes(self):
        if not hasattr(self, "npm_log"):
            self.npm_log = self.base / "npm.log"
        self.write_exec(self.fakebin / "node", """#!/bin/bash
if [[ "$1" == "--version" ]]; then echo v20.11.0; exit 0; fi
if [[ "$*" == *hash-password.mjs* ]]; then
  IFS= read -r pw || true
  echo "ADMIN_PASSWORD_HASH=hash-value"
  echo "SESSION_SECRET=session-value"
  exit 0
fi
exit 0
""")
        self.write_exec(self.fakebin / "npm", f"""#!/bin/bash
echo "$*" >> {shlex.quote(str(self.npm_log))}
if [[ "${{FAKE_NPM_FAIL:-}}" == "1" ]]; then
  echo "npm failure" >&2
  exit 1
fi
mkdir -p node_modules
exit 0
""")

    def env(self, **extra):
        environment = os.environ.copy()
        environment["PATH"] = f"{self.fakebin}:{environment.get('PATH', '')}"
        environment["COLONY_ROOT"] = str(self.root)
        environment.setdefault("FAKE_ACTIVE_UNITS", "")
        for key, value in extra.items():
            environment[key] = str(value)
        return environment

    def run_script(self, script, *args, cwd=None, input_text=None, **env):
        return subprocess.run(
            [str(script), *map(str, args)],
            cwd=cwd or PROJECT,
            env=self.env(**env),
            input=input_text,
            capture_output=True,
            text=True,
        )

    def setup_server(self, wrapper=False, adminlog=True, extra_cfg="", admin_cfg=True,
                     with_be=True, profiles=True):
        self.server = self.base / "server"
        self.mission = self.server / "mpmissions" / "testmission"
        self.mission.mkdir(parents=True, exist_ok=True)
        self.init_path = self.mission / "init.c"
        self.init_path.write_bytes(EXAMPLE_INIT.read_bytes())
        self.original_init = (self.mission / "init.c").read_bytes()
        self.profiles = self.server / "profiles"
        if profiles:
            (self.profiles / "colony").mkdir(parents=True, exist_ok=True)
        self.cfg_path = self.server / "serverDZ.cfg"
        cfg_lines = [
            'template = "testmission";',
            "maxPlayers = 40;",
            'hostname = "My DayZ Server";',
        ]
        if admin_cfg:
            cfg_lines.append("class Missions")
            cfg_lines.append("{")
            cfg_lines.append("};")
        cfg_lines.append(extra_cfg)
        self.cfg_path.write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")
        self.bridge_port = free_port()
        self.rcon_password = "RconSecretValue123"
        self.rcon_port = 2311
        if with_be:
            be_dir = self.server / "battleye"
            be_dir.mkdir(parents=True, exist_ok=True)
            (be_dir / "beserver_x64.cfg").write_text(
                f"RConPassword {self.rcon_password}\nRConPort {self.rcon_port}\n",
                encoding="utf-8",
            )
        args = [
            "-config=serverDZ.cfg",
            "-profiles=profiles",
            "-BEpath=battleye",
        ]
        if adminlog:
            args.append("-adminlog")
        self.unit_dir = self.root / "etc" / "systemd" / "system"
        self.unit_dir.mkdir(parents=True, exist_ok=True)
        if wrapper:
            wrapper_path = self.server / "start.sh"
            wrapper_path.write_text(
                "#!/bin/bash\nexec \"$PWD/DayZServer\" " + " ".join(args) + "\n",
                encoding="utf-8",
            )
            wrapper_path.chmod(0o755)
            exec_start = str(wrapper_path)
        else:
            exec_start = str(self.server / "DayZServer") + " " + " ".join(args)
        unit = (
            "[Service]\n"
            "User=dayz\n"
            f"WorkingDirectory={self.server}\n"
            f"ExecStart={exec_start}\n"
        )
        (self.unit_dir / "dayz.service").write_text(unit, encoding="utf-8")
        return self.server

    def config_path(self):
        return self.root / "etc" / "dayz-colony-admin" / "config.env"

    def lib_dir(self):
        return self.root / "usr" / "local" / "lib" / "dayz-colony-admin"

    def test_direct_detection_install(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(self.rcon_password, result.stdout + result.stderr)

        cfg = parse_env(self.config_path())
        self.assertEqual(cfg["DAYZ_SERVICE"], "dayz.service")
        self.assertEqual(cfg["DAYZ_USER"], "dayz")
        self.assertEqual(cfg["SERVER_DIR"], str(self.server))
        self.assertEqual(cfg["SERVER_CFG"], str(self.cfg_path))
        self.assertEqual(cfg["PROFILES_DIR"], str(self.profiles))
        self.assertEqual(cfg["MISSION_DIR"], str(self.mission))
        self.assertEqual(cfg["MAX_PLAYERS"], "40")
        self.assertEqual(cfg["RCON_PORT"], str(self.rcon_port))
        self.assertEqual(cfg["BRIDGE_PORT"], "8799")

        config_dir = self.root / "etc" / "dayz-colony-admin"
        self.assertEqual(stat.S_IMODE(self.config_path().stat().st_mode), 0o644)
        token = config_dir / "bridge-token"
        rcon = config_dir / "rcon-password"
        self.assertEqual(len(token.read_text().strip()), 64)
        self.assertEqual(rcon.read_text(), self.rcon_password)
        self.assertEqual(stat.S_IMODE(token.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(rcon.stat().st_mode), 0o640)
        self.assertFalse((config_dir / "web-secrets.env").exists())

        lib = self.lib_dir()
        for name in ("bridge.py", "history.py", "items.py", "colony.c", "mapdump.c",
                     "patch_init.py", "render_map.py", "prestart.sh", "watchdog.sh", "VERSION"):
            self.assertTrue((lib / name).exists(), name)
        self.assertFalse((lib / "test_bridge.py").exists())
        self.assertTrue((self.root / "usr" / "local" / "bin" / "colony-admin").exists())

        dropin = self.unit_dir / "dayz.service.d" / "50-colony-admin.conf"
        self.assertTrue(dropin.exists())
        self.assertIn(f"ExecStartPre=-{lib}/prestart.sh", dropin.read_text())
        bridge_unit = self.unit_dir / "dayz-colony-admin-bridge.service"
        self.assertTrue(bridge_unit.exists())
        self.assertIn("EnvironmentFile=", bridge_unit.read_text())
        self.assertTrue((self.unit_dir / "dayz-colony-admin-watchdog.timer").exists())

        backup = self.root / "var" / "lib" / "dayz-colony-admin" / "backup" / "mission-before-install.tar.gz"
        self.assertTrue(backup.exists())

        cfg_text = self.cfg_path.read_text()
        self.assertLess(cfg_text.index("adminLogPlacement = 1;"), cfg_text.index("class Missions"))
        self.assertLess(cfg_text.index("adminLogBuildActions = 1;"), cfg_text.index("class Missions"))
        self.assertTrue((self.cfg_path.parent / "serverDZ.cfg.bak").exists())
        self.assertEqual((self.mission / "init.c").read_bytes(), self.original_init)

        log = self.systemctl_log.read_text()
        self.assertIn("daemon-reload", log)
        self.assertIn("restart dayz-colony-admin-bridge.service", log)
        self.assertNotIn("restart dayz.service", log)
        self.assertIn(f"ExecStartPre=-{lib}/prestart.sh", dropin.read_text())

    def test_wrapper_detection_and_relative_paths(self):
        self.setup_server(wrapper=True)
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = parse_env(self.config_path())
        self.assertEqual(cfg["SERVER_CFG"], str(self.cfg_path))
        self.assertEqual(cfg["PROFILES_DIR"], str(self.profiles))
        self.assertEqual(cfg["MISSION_DIR"], str(self.mission))
        self.assertEqual(cfg["MAX_PLAYERS"], "40")
        self.assertEqual(cfg["RCON_PORT"], str(self.rcon_port))

    def test_missing_values_with_yes_names_key(self):
        self.setup_server()
        unit = (self.unit_dir / "dayz.service").read_text().replace("User=dayz\n", "")
        (self.unit_dir / "dayz.service").write_text(unit)
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DAYZ_USER", result.stderr)

    def test_multiple_services_with_yes_errors(self):
        self.setup_server()
        (self.unit_dir / "dayz2.service").write_text((self.unit_dir / "dayz.service").read_text())
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DAYZ_SERVICE", result.stderr)

    def test_dry_run_changes_nothing(self):
        self.setup_server()
        before_root = {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in sorted(self.root.rglob("*")) if p.is_file()
        }
        before_cfg = self.cfg_path.read_bytes()
        result = self.run_script(INSTALL_SH, "--yes", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[dry-run]", result.stdout)
        after_root = {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in sorted(self.root.rglob("*")) if p.is_file()
        }
        self.assertEqual(after_root, before_root)
        self.assertEqual(self.cfg_path.read_bytes(), before_cfg)

    def test_second_run_keeps_config_and_token(self):
        self.setup_server()
        first = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(first.returncode, 0, first.stderr)
        config_dir = self.root / "etc" / "dayz-colony-admin"
        token_bytes = (config_dir / "bridge-token").read_bytes()
        rcon_bytes = (config_dir / "rcon-password").read_bytes()
        cfg_text = self.config_path().read_text() + "# local note\n"
        self.config_path().write_text(cfg_text, encoding="utf-8")
        cfg_bytes = self.config_path().read_bytes()

        second = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.config_path().read_bytes(), cfg_bytes)
        self.assertEqual((config_dir / "bridge-token").read_bytes(), token_bytes)
        self.assertEqual((config_dir / "rcon-password").read_bytes(), rcon_bytes)
        self.assertNotIn(self.rcon_password, second.stdout + second.stderr)
        self.assertNotIn(token_bytes.decode().strip(), second.stdout + second.stderr)
        log = self.systemctl_log.read_text()
        self.assertGreaterEqual(log.count("restart dayz-colony-admin-bridge.service"), 2)

    def test_server_cfg_edit_idempotent(self):
        self.setup_server(admin_cfg=False)
        self.cfg_path.write_text(
            'template = "testmission";\n'
            "maxPlayers = 40;\n"
            'hostname = "My DayZ Server";\n'
            "adminLogPlacement = 0;\n"
            "class Missions\n"
            "{\n"
            "};\n"
            "difficulty = 1;\n",
            encoding="utf-8",
        )
        before = self.cfg_path.read_text()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.cfg_path.read_text()
        self.assertIn("adminLogPlacement = 1;", after)
        self.assertIn("adminLogBuildActions = 1;", after)
        self.assertLess(after.index("adminLogPlacement = 1;"), after.index("class Missions"))
        self.assertIn('hostname = "My DayZ Server";', after)
        self.assertIn("difficulty = 1;", after)
        self.assertTrue((self.cfg_path.parent / "serverDZ.cfg.bak").exists())
        second = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.cfg_path.read_text(), after)
        self.assertNotEqual(before, after)

    def test_prestart_branches(self):
        self.setup_prestart_fixture()
        # Successful colony install.
        result = self.run_exec(PRESTART_SH)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("added to the mission", result.stdout)
        colony_dir = self.profiles / "colony"
        self.assertTrue((colony_dir / "attempt").exists())
        self.assertFalse((colony_dir / "started.txt").exists())
        self.assertIn(b"// dayz-admin: begin ColonyMission", self.init_path.read_bytes())

        # Failed previous start disables the script and restores init.c.
        result = self.run_exec(PRESTART_SH)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((colony_dir / "disabled").exists())
        self.assertFalse((colony_dir / "attempt").exists())
        self.assertEqual(self.init_path.read_bytes(), self.original_init)
        self.assertIn("disabled", result.stdout.lower())

        # Disabled stays out.
        result = self.run_exec(PRESTART_SH)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("disabled", result.stdout.lower())
        self.assertEqual(self.init_path.read_bytes(), self.original_init)

        # Map dump once.
        (colony_dir / "disabled").unlink()
        (colony_dir / "mapdump").write_text("", encoding="utf-8")
        dump_dir = self.profiles / "mapdump"
        dump_dir.mkdir()
        for name in ("meta.txt", "places.txt", "surfaces.txt", "done.txt",
                     "height_0.txt", "surface_0.txt"):
            (dump_dir / name).write_text("x", encoding="utf-8")
        (dump_dir / "keep.txt").write_text("keep", encoding="utf-8")
        result = self.run_exec(PRESTART_SH)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("map dump", result.stdout.lower())
        self.assertFalse((colony_dir / "mapdump").exists())
        self.assertFalse((colony_dir / "attempt").exists())
        for name in ("meta.txt", "places.txt", "surfaces.txt", "done.txt",
                     "height_0.txt", "surface_0.txt"):
            self.assertFalse((dump_dir / name).exists(), name)
        self.assertTrue((dump_dir / "keep.txt").exists())
        self.assertIn(b"// dayz-admin: begin MapDumpMission", self.init_path.read_bytes())
        result = self.run_exec(PRESTART_SH)
        self.assertIn(b"// dayz-admin: begin ColonyMission", self.init_path.read_bytes())

    def test_prestart_apply_failure_and_no_source(self):
        self.setup_prestart_fixture()
        self.init_path.write_bytes(b"void main()\n{\n}\n")
        marker = self.base / "pwned"
        with self.config_path().open("a", encoding="utf-8") as fh:
            fh.write(f"BAD=$(touch {shlex.quote(str(marker))})\n")
        result = self.run_exec(PRESTART_SH)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.profiles / "colony" / "attempt").exists())
        self.assertEqual(self.init_path.read_bytes(), b"void main()\n{\n}\n")
        self.assertIn("could not be added", result.stdout.lower())
        self.assertFalse(marker.exists())

    def test_watchdog_conditions(self):
        self.setup_prestart_fixture()
        colony_dir = self.profiles / "colony"
        attempt = colony_dir / "attempt"
        attempt.write_text("", encoding="utf-8")
        old = 1
        os.utime(attempt, (old, old))
        active = {"FAKE_ACTIVE_UNITS": "dayz.service"}
        result = self.run_exec(WATCHDOG_SH, **active)
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.systemctl_log.read_text()
        self.assertIn("restart --no-block dayz.service", log)
        self.assertTrue(result.stdout.startswith("<4>"))
        count = log.count("restart --no-block dayz.service")

        # started marker suppresses restart.
        (colony_dir / "started.txt").write_text("started", encoding="utf-8")
        self.run_exec(WATCHDOG_SH, **active)
        self.assertEqual(self.systemctl_log.read_text().count("restart --no-block dayz.service"), count)
        (colony_dir / "started.txt").unlink()

        # disabled suppresses restart.
        (colony_dir / "disabled").write_text("x", encoding="utf-8")
        self.run_exec(WATCHDOG_SH, **active)
        self.assertEqual(self.systemctl_log.read_text().count("restart --no-block dayz.service"), count)
        (colony_dir / "disabled").unlink()

        # Not running suppresses restart.
        self.run_exec(WATCHDOG_SH, FAKE_ACTIVE_UNITS="")
        self.assertEqual(self.systemctl_log.read_text().count("restart --no-block dayz.service"), count)

        # Too young suppresses restart.
        now = int(__import__("time").time())
        os.utime(attempt, (now, now))
        self.run_exec(WATCHDOG_SH, **active)
        self.assertEqual(self.systemctl_log.read_text().count("restart --no-block dayz.service"), count)

    def test_uninstall_restores_init_and_keeps_config(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.run_exec(PRESTART_SH)
        self.assertNotEqual(self.init_path.read_bytes(), self.original_init)
        self.assertIn(b"adminLogPlacement = 1;", self.cfg_path.read_bytes())

        result = self.run_script(UNINSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.init_path.read_bytes(), self.original_init)
        self.assertFalse(self.lib_dir().exists())
        self.assertFalse((self.root / "usr" / "local" / "bin" / "colony-admin").exists())
        self.assertFalse((self.unit_dir / "dayz-colony-admin-bridge.service").exists())
        self.assertFalse((self.unit_dir / "dayz.service.d" / "50-colony-admin.conf").exists())
        self.assertTrue(self.config_path().exists())
        self.assertTrue((self.root / "var" / "lib" / "dayz-colony-admin").exists())
        self.assertIn("adminLogPlacement = 1;", self.cfg_path.read_text())
        self.assertIn("adminLogBuildActions = 1;", self.cfg_path.read_text())
        self.assertIn("adminLogPlacement", result.stdout)
        restart_lines = [
            line for line in self.systemctl_log.read_text().splitlines()
            if line.strip() == "restart dayz.service"
        ]
        self.assertEqual(restart_lines, [])

    def test_colony_admin_status_enable_disable(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        colony_dir = self.profiles / "colony"
        (colony_dir / "state.json").write_text(
            json.dumps({"world": "myworld", "worldSize": 1000.0, "players": []}),
            encoding="utf-8",
        )
        map_dir = self.root / "var" / "lib" / "dayz-colony-admin" / "map"
        map_dir.mkdir(parents=True, exist_ok=True)
        (map_dir / "myworld.webp").write_bytes(b"x")
        result = self.run_script(
            COLONY_ADMIN, "status",
            FAKE_ACTIVE_UNITS="dayz.service dayz-colony-admin-bridge.service",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("World: myworld", result.stdout)
        self.assertIn("Map image: yes", result.stdout)
        self.assertIn("Script: waiting for restart", result.stdout)
        self.assertIn("Bridge service: active", result.stdout)

        (colony_dir / "disabled").write_text("x", encoding="utf-8")
        (colony_dir / "attempt").write_text("", encoding="utf-8")
        result = self.run_script(COLONY_ADMIN, "enable")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((colony_dir / "disabled").exists())
        self.assertFalse((colony_dir / "attempt").exists())
        self.assertIn("restart", result.stdout.lower())

        result = self.run_script(COLONY_ADMIN, "disable")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((colony_dir / "disabled").exists())

        log_before = self.systemctl_log.read_text()
        result = self.run_script(COLONY_ADMIN, "disable", "--restart", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("restart dayz.service", self.systemctl_log.read_text())
        self.assertNotEqual(log_before, self.systemctl_log.read_text())

    def test_config_file_option(self):
        self.setup_server()
        port = free_port()
        given = self.base / "given.env"
        given.write_text(
            f"DAYZ_SERVICE=dayz.service\n"
            f"DAYZ_USER=dayz\n"
            f"BRIDGE_PORT={port}\n"
            f"SERVER_NAME=Custom Server\n",
            encoding="utf-8",
        )
        result = self.run_script(INSTALL_SH, "--yes", "--config", str(given))
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = parse_env(self.config_path())
        self.assertEqual(cfg["BRIDGE_PORT"], str(port))
        self.assertEqual(cfg["SERVER_NAME"], "Custom Server")
        self.assertEqual(cfg["SERVER_DIR"], str(self.server))
        self.assertEqual(cfg["MISSION_DIR"], str(self.mission))

    def test_build_map_timeout_cleans_up(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.setup_numpy_fake()
        colony_dir = self.profiles / "colony"
        mapdump_file = colony_dir / "mapdump"
        patch = subprocess.run(
            [sys.executable, str(self.lib_dir() / "patch_init.py"), "apply",
             str(self.init_path), str(self.lib_dir() / "mapdump.c"), "MapDumpMission"],
            capture_output=True, text=True,
        )
        self.assertEqual(patch.returncode, 0, patch.stderr)
        result = self.run_script(
            COLONY_ADMIN, "build-map", "--yes",
            COLONY_MAP_TIMEOUT="0",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timed out", result.stderr.lower())
        self.assertFalse(mapdump_file.exists())
        log = self.systemctl_log.read_text()
        restarts = [line for line in log.splitlines() if line.strip() == "restart dayz.service"]
        self.assertEqual(len(restarts), 2)

    def test_with_web_install(self):
        self.setup_server()
        self.write_exec(self.fakebin / "node", """#!/bin/bash
if [[ "$1" == "--version" ]]; then echo v20.11.0; exit 0; fi
if [[ "$*" == *hash-password.mjs* ]]; then
  IFS= read -r pw || true
  echo "ADMIN_PASSWORD_HASH=hash-value"
  echo "SESSION_SECRET=session-value"
  exit 0
fi
exit 0
""")
        self.write_exec(self.fakebin / "npm", f"""#!/bin/bash
echo "$*" >> {shlex.quote(str(self.base / 'npm.log'))}
mkdir -p node_modules
exit 0
""")
        web_port = free_port()
        result = self.run_script(INSTALL_SH, "--yes", "--with-web", "--web-port", str(web_port))
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = parse_env(self.config_path())
        self.assertEqual(cfg["WEB_PORT"], str(web_port))
        web_dir = self.lib_dir() / "web"
        self.assertTrue((web_dir / "server.js").exists())
        self.assertFalse((web_dir / "test").exists())
        self.assertFalse((web_dir / "mock-bridge.mjs").exists())
        secrets = self.root / "etc" / "dayz-colony-admin" / "web-secrets.env"
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o600)
        secret_text = secrets.read_text()
        self.assertIn("ADMIN_PASSWORD_HASH=hash-value", secret_text)
        self.assertIn("SESSION_SECRET=session-value", secret_text)
        self.assertIn("BRIDGE_TOKEN=", secret_text)
        self.assertEqual(result.stdout.count("Generated web admin password:"), 1)
        unit = (self.unit_dir / "dayz-colony-admin-web.service").read_text()
        self.assertIn("DynamicUser=yes", unit)
        self.assertIn("web-secrets.env", unit)

    def test_lib_config_get_and_server_name(self):
        self.setup_server()
        text = self.cfg_path.read_text(encoding="utf-8").replace(
            'hostname = "My DayZ Server";',
            r'hostname = "My \| DayZ \# Server";',
        )
        self.cfg_path.write_text(text, encoding="utf-8")
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg_text = self.config_path().read_text(encoding="utf-8")
        self.assertIn('SERVER_NAME="My | DayZ # Server"', cfg_text)
        env = self.env()
        value = subprocess.run(
            ["bash", "-c", 'source "$1"; config_get "$2" SERVER_NAME',
             "_", str(self.lib_dir() / "lib.sh"), str(self.config_path())],
            env=env, capture_output=True, text=True,
        )
        self.assertEqual(value.returncode, 0, value.stderr)
        self.assertEqual(value.stdout, "My | DayZ # Server")
        example = (HERE / "config.env.example").read_text(encoding="utf-8")
        self.assertIn("web-secrets.env", example)
        for key in ("BRIDGE_TOKEN", "ADMIN_PASSWORD_HASH", "SESSION_SECRET"):
            self.assertNotRegex(example, rf"(?m)^{key}=")

    def test_secrets_are_not_copied_to_config(self):
        self.setup_server()
        port = free_port()
        given = self.base / "given-secrets.env"
        given.write_text(
            f"BRIDGE_PORT={port}\n"
            "BRIDGE_TOKEN=secret-token-value\n"
            "ADMIN_PASSWORD_HASH=secret-hash-value\n"
            "SESSION_SECRET=secret-session-value\n",
            encoding="utf-8",
        )
        result = self.run_script(INSTALL_SH, "--yes", "--config", str(given))
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg_text = self.config_path().read_text(encoding="utf-8")
        for secret in ("secret-token-value", "secret-hash-value", "secret-session-value"):
            self.assertNotIn(secret, cfg_text)
        for key in ("BRIDGE_TOKEN=", "ADMIN_PASSWORD_HASH=", "SESSION_SECRET="):
            self.assertNotIn(key, cfg_text)
        with self.config_path().open("a", encoding="utf-8") as fh:
            fh.write("BRIDGE_TOKEN=old-secret\n")
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("old-secret", self.config_path().read_text(encoding="utf-8"))

    def test_rcon_optional_warning(self):
        self.setup_server(with_be=False)
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("rcon_unavailable", result.stderr)
        self.assertIn("beserver_x64", result.stderr)
        self.assertFalse((self.root / "etc" / "dayz-colony-admin" / "rcon-password").exists())

    def test_rcon_incomplete_file_warning(self):
        self.setup_server(with_be=False)
        be_dir = self.server / "battleye"
        be_dir.mkdir(parents=True, exist_ok=True)
        be_file = be_dir / "beserver_x64.cfg"
        be_file.write_text("RConPassword only-password\n", encoding="utf-8")
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("rcon_unavailable", result.stderr)
        self.assertIn(str(be_file), result.stderr)
        self.assertFalse((self.root / "etc" / "dayz-colony-admin" / "rcon-password").exists())

    def test_multiline_execstart(self):
        self.setup_server()
        unit = (
            "[Service]\n"
            "User=dayz\n"
            f"WorkingDirectory={self.server}\n"
            f"ExecStart={self.server}/DayZServer \\\n"
            "  -config=serverDZ.cfg \\\n"
            "  -profiles=profiles \\\n"
            "  -BEpath=battleye \\\n"
            "  -adminlog\n"
        )
        (self.unit_dir / "dayz.service").write_text(unit, encoding="utf-8")
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = parse_env(self.config_path())
        self.assertEqual(cfg["SERVER_CFG"], str(self.cfg_path))
        self.assertEqual(cfg["PROFILES_DIR"], str(self.profiles))
        self.assertNotIn("-adminlog", result.stderr)

    def test_multiline_wrapper_execstart(self):
        self.setup_server(wrapper=True)
        wrapper = self.server / "start.sh"
        wrapper.write_text(
            "#!/bin/bash\n"
            'exec "$PWD/DayZServer" \\\n'
            "  -config=serverDZ.cfg \\\n"
            "  -profiles=profiles \\\n"
            "  -BEpath=battleye \\\n"
            "  -adminlog\n",
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = parse_env(self.config_path())
        self.assertEqual(cfg["SERVER_CFG"], str(self.cfg_path))
        self.assertEqual(cfg["PROFILES_DIR"], str(self.profiles))
        self.assertNotIn("-adminlog", result.stderr)

    def test_detection_skips_non_shebang_file(self):
        self.setup_server()
        binary = self.server / "dockerd-like"
        binary.write_bytes(b"\x7fELF\x00\x00" + b"A" * 100000 + b"DayZServer")
        binary.chmod(0o755)
        other = (
            "[Service]\nUser=dayz\n"
            f"WorkingDirectory={self.server}\n"
            f"ExecStart={binary}\n"
        )
        (self.unit_dir / "other.service").write_text(other, encoding="utf-8")
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(parse_env(self.config_path())["DAYZ_SERVICE"], "dayz.service")
        self.assertNotIn("null byte", result.stderr.lower())

    def test_update_web_without_flag_and_failed_npm(self):
        self.setup_server()
        self.setup_web_fakes()
        web_port = free_port()
        result = self.run_script(INSTALL_SH, "--yes", "--with-web", "--web-port", str(web_port))
        self.assertEqual(result.returncode, 0, result.stderr)
        secrets = self.root / "etc" / "dayz-colony-admin" / "web-secrets.env"
        secrets_bytes = secrets.read_bytes()
        npm_count = self.npm_log.read_text().count("ci --omit=dev")
        web_dir = self.lib_dir() / "web"
        (web_dir / "server.js").write_text("OLD", encoding="utf-8")

        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((web_dir / "server.js").read_bytes(),
                         (PROJECT / "web" / "server.js").read_bytes())
        self.assertEqual(secrets.read_bytes(), secrets_bytes)
        self.assertNotIn("Generated web admin password", result.stdout)
        self.assertGreater(self.npm_log.read_text().count("ci --omit=dev"), npm_count)

        (web_dir / "server.js").write_text("OLD2", encoding="utf-8")
        result = self.run_script(INSTALL_SH, "--yes", FAKE_NPM_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("npm ci failed", result.stderr)
        self.assertEqual((web_dir / "server.js").read_text(encoding="utf-8"), "OLD2")
        self.assertEqual(secrets.read_bytes(), secrets_bytes)

    def test_service_and_host_overrides_stored(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.unit_dir / "dayz2.service").write_text(
            (self.unit_dir / "dayz.service").read_text(), encoding="utf-8"
        )
        web_port = free_port()
        result = self.run_script(
            INSTALL_SH, "--yes", "--service", "dayz2.service",
            "--web-host", "0.0.0.0", "--bridge-host", "127.0.0.2",
            "--web-port", str(web_port),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = parse_env(self.config_path())
        self.assertEqual(cfg["DAYZ_SERVICE"], "dayz2.service")
        self.assertEqual(cfg["WEB_HOST"], "0.0.0.0")
        self.assertEqual(cfg["BRIDGE_HOST"], "127.0.0.2")
        self.assertEqual(cfg["WEB_PORT"], str(web_port))
        self.assertTrue((self.unit_dir / "dayz2.service.d" / "50-colony-admin.conf").exists())

    def test_prestart_missing_lib_exits_zero(self):
        self.setup_prestart_fixture()
        (self.lib_dir() / "lib.sh").unlink()
        solo = self.base / "solo"
        solo.mkdir()
        solo_prestart = solo / "prestart.sh"
        solo_prestart.write_bytes(PRESTART_SH.read_bytes())
        solo_prestart.chmod(0o755)
        result = self.run_script(solo_prestart)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("lib.sh", result.stdout)
        self.assertEqual(self.init_path.read_bytes(), self.original_init)

    def test_mission_mismatch_prestart_and_status(self):
        self.setup_prestart_fixture()
        self.cfg_path.write_text(
            self.cfg_path.read_text(encoding="utf-8").replace(
                'template = "testmission";', 'template = "othermission";'
            ),
            encoding="utf-8",
        )
        result = self.run_script(PRESTART_SH)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("mismatch", result.stdout.lower())
        self.assertIn("MISSION_DIR", result.stdout)
        self.assertFalse((self.profiles / "colony" / "attempt").exists())
        self.assertEqual(self.init_path.read_bytes(), self.original_init)

        result = self.run_script(COLONY_ADMIN, "status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("mismatch", result.stdout.lower())
        self.assertIn("MISSION_DIR", result.stdout)
        self.assertIn("restart the bridge and the server", result.stdout)

    def test_status_map_image_requires_current_world(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        colony_dir = self.profiles / "colony"
        map_dir = self.root / "var" / "lib" / "dayz-colony-admin" / "map"
        (map_dir / "otherworld.webp").write_bytes(b"x")
        (colony_dir / "state.json").write_text(
            json.dumps({"world": "myworld", "worldSize": 1000.0, "players": []}),
            encoding="utf-8",
        )
        result = self.run_script(COLONY_ADMIN, "status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Map image: no", result.stdout)
        (map_dir / "myworld.webp").write_bytes(b"x")
        result = self.run_script(COLONY_ADMIN, "status")
        self.assertIn("Map image: yes", result.stdout)
        (colony_dir / "state.json").unlink()
        result = self.run_script(COLONY_ADMIN, "status")
        self.assertIn("Map image: unknown", result.stdout)
        self.assertIn("otherworld", result.stdout)
        self.assertIn("myworld", result.stdout)

    def test_password_restarts_active_web(self):
        self.setup_server()
        self.setup_web_fakes()
        result = self.run_script(INSTALL_SH, "--yes", "--with-web", "--web-port", str(free_port()))
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_script(
            COLONY_ADMIN, "password",
            input_text="new-password\nnew-password\n",
            FAKE_ACTIVE_UNITS="dayz-colony-admin-web.service",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Restarted dayz-colony-admin-web.service", result.stdout)
        self.assertIn("restart dayz-colony-admin-web.service", self.systemctl_log.read_text())
        self.assertNotIn("new-password", result.stdout + result.stderr)

    def test_build_map_stops_when_init_not_patched(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.setup_numpy_fake()
        result = self.run_script(
            COLONY_ADMIN, "build-map", "--yes",
            COLONY_MAP_TIMEOUT="1200",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MapDumpMission", result.stderr)
        self.assertFalse((self.profiles / "colony" / "mapdump").exists())

    def test_build_map_stops_when_service_inactive(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.setup_numpy_fake()
        patch = subprocess.run(
            [sys.executable, str(self.lib_dir() / "patch_init.py"), "apply",
             str(self.init_path), str(self.lib_dir() / "mapdump.c"), "MapDumpMission"],
            capture_output=True, text=True,
        )
        self.assertEqual(patch.returncode, 0, patch.stderr)
        counter = self.base / "date-counter"
        counter.write_text("1000\n", encoding="utf-8")
        self.write_exec(self.fakebin / "date", f"""#!/bin/bash
if [[ "${{1:-}}" == "+%s" ]]; then
  n=$(cat {shlex.quote(str(counter))})
  echo "$n"
  echo $((n + 100)) > {shlex.quote(str(counter))}
  exit 0
fi
exec /bin/date "$@"
""")
        self.write_exec(self.fakebin / "sleep", "#!/bin/bash\nexit 0\n")
        result = self.run_script(
            COLONY_ADMIN, "build-map", "--yes",
            FAKE_ACTIVE_UNITS="",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not active", result.stderr.lower())
        self.assertFalse((self.profiles / "colony" / "mapdump").exists())

    def test_purge_asks_extra(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_script(UNINSTALL_SH, "--purge", input_text="y\nn\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.config_path().exists())
        self.assertIn("Kept", result.stdout)
        result = self.run_script(UNINSTALL_SH, "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.config_path().exists())
        self.assertFalse((self.root / "var" / "lib" / "dayz-colony-admin").exists())

    def test_watchdog_unit_log_level(self):
        self.setup_server()
        result = self.run_script(INSTALL_SH, "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        unit = (self.unit_dir / "dayz-colony-admin-watchdog.service").read_text()
        self.assertIn("LogLevelMax=notice", unit)

    def setup_prestart_fixture(self):
        self.lib_dir().mkdir(parents=True, exist_ok=True)
        for name in ("patch_init.py", "render_map.py"):
            (self.lib_dir() / name).write_bytes((PROJECT / "tools" / name).read_bytes())
        for name in ("colony.c", "mapdump.c"):
            (self.lib_dir() / name).write_bytes((PROJECT / "script" / name).read_bytes())
        (self.lib_dir() / "prestart.sh").write_bytes(PRESTART_SH.read_bytes())
        (self.lib_dir() / "prestart.sh").chmod(0o755)
        (self.lib_dir() / "lib.sh").write_bytes((HERE / "lib.sh").read_bytes())
        (self.lib_dir() / "watchdog.sh").write_bytes(WATCHDOG_SH.read_bytes())
        (self.lib_dir() / "watchdog.sh").chmod(0o755)
        self.setup_server(admin_cfg=True)
        self.init_path = self.mission / "init.c"
        config_dir = self.root / "etc" / "dayz-colony-admin"
        config_dir.mkdir(parents=True, exist_ok=True)
        self.config_path().write_text(
            f"DAYZ_SERVICE=dayz.service\n"
            f"DAYZ_USER=dayz\n"
            f"PROFILES_DIR={self.profiles}\n"
            f"MISSION_DIR={self.mission}\n"
            f"SERVER_CFG={self.cfg_path}\n"
            f"START_WAIT_SECONDS=60\n",
            encoding="utf-8",
        )
        self.write_exec(self.lib_dir() / "watchdog.sh",
                        (self.lib_dir() / "watchdog.sh").read_text())
        os.chmod(self.lib_dir() / "prestart.sh", 0o755)

    def run_exec(self, script, **env):
        return subprocess.run(
            [str(script)],
            cwd=PROJECT,
            env=self.env(**env),
            capture_output=True,
            text=True,
        )


if __name__ == "__main__":
    unittest.main()
