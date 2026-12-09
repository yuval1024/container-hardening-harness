"""
Deep functional tests for the telegraf image (hardened AND vanilla).

Run:
    python3 -m pytest test_telegraf_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/telegraf:1.39.1-hardened

All tests pass on both variants; per-variant expectations (PID-1 uid) are
asserted per image rather than skipped (alertmanager precedent).
"""

import contextlib
import io
import os
import tarfile
import time


from conftest import (
    PROM_CONFIG,
    PROM_PORT,
    cleanup,
    is_vanilla,
    scrape,
    start_telegraf,
    telegraf,
    wait_for_exit,
    wait_for_log,
    wait_for_metric,
    write_conf,
)
from test_helpers import image_version

# Pinned helper image for the inputs.http test target (random suffix names,
# private network, zero host ports).
NGINX_IMAGE = "nginx:1.27.5-alpine"


# ---------------------------------------------------------------------------
# Version identity
# ---------------------------------------------------------------------------

def test_version_flag_matches_tag(docker_client, telegraf_image):
    """`--version` (entrypoint prepends `telegraf`) reports the tag version."""
    ver = image_version(telegraf_image)
    assert ver, f"cannot extract version from {telegraf_image}"
    out = docker_client.containers.run(
        telegraf_image, command=["--version"], remove=True,
        name=f"sc-telegraf-test-{time.time_ns()}",
    ).decode()
    assert f"Telegraf {ver} " in out
    # Release stamp shape is identical on both variants: detached tag
    # checkout -> Branch=HEAD, short8 commit.
    assert "(git: HEAD@" in out


def test_version_subcommand(docker_client, telegraf_image):
    """The `version` subcommand reports the tag version on both variants.

    The invocation differs by necessity (TESTING.md Known deltas #5): vanilla's
    official /entrypoint.sh only auto-prepends `telegraf` for FLAG args, so a
    subcommand must carry the explicit `telegraf` token; the hardened distroless
    image is `ENTRYPOINT ["telegraf"]` directly, so the token must NOT be
    repeated (`telegraf telegraf` → "unknown command telegraf")."""
    ver = image_version(telegraf_image)
    cmd = ["telegraf", "version"] if is_vanilla(telegraf_image) else ["version"]
    out = docker_client.containers.run(
        telegraf_image, command=cmd, remove=True,
        name=f"sc-telegraf-test-{time.time_ns()}",
    ).decode()
    assert f"Telegraf {ver} " in out


# ---------------------------------------------------------------------------
# Default config behavior (parity with the official image)
# ---------------------------------------------------------------------------

def test_default_config_exits_no_outputs(docker_client, telegraf_image):
    """The shipped sample config has no active outputs: a bare `docker run`
    exits nonzero with 'no outputs found' — identical on official/vanilla."""
    with telegraf(docker_client, telegraf_image, map_ports=()) as (c, _, _):
        rc = wait_for_exit(c, timeout=30)
        assert rc != 0
        logs = c.logs().decode()
        assert "no outputs found" in logs


def test_shipped_config_files_present(prom_container, telegraf_image,
                                      docker_client):
    """/etc/telegraf/{telegraf.conf.sample,telegraf.d} shipped: sample is
    non-empty with a `[agent]` section, telegraf.d is a directory."""
    container, _ = prom_container
    if is_vanilla(telegraf_image):
        rc, out = container.exec_run(
            ["bash", "-c",
             "test -s /etc/telegraf/telegraf.conf.sample "
             "&& test -d /etc/telegraf/telegraf.d "
             "&& grep -q '^\\[agent\\]' /etc/telegraf/telegraf.conf.sample"])
        assert rc == 0, out.decode()
    else:
        # Hardened runtime is distroless — no shell/coreutils to exec. Read the
        # shipped files straight from the docker archive API (tar stream), which
        # runs in the daemon, not the container (distroless test adaptation).
        bits, _ = docker_client.api.get_archive(
            container.id, "/etc/telegraf/telegraf.conf.sample")
        with tarfile.open(fileobj=io.BytesIO(b"".join(bits))) as tf:
            member = tf.getmembers()[0]
            assert member.size > 0, "telegraf.conf.sample is empty"
            body = tf.extractfile(member).read().decode()
        assert any(ln.startswith("[agent]") for ln in body.splitlines()), \
            "telegraf.conf.sample has no [agent] section"
        bits, _ = docker_client.api.get_archive(
            container.id, "/etc/telegraf/telegraf.d")
        with tarfile.open(fileobj=io.BytesIO(b"".join(bits))) as tf:
            assert tf.getmembers()[0].isdir(), "telegraf.d is not a directory"


def test_config_subcommand_prints_sample(docker_client, telegraf_image):
    """The `config` subcommand prints a full sample config to stdout (both
    variants). Invocation differs per TESTING.md Known deltas #5 (see
    test_version_subcommand): explicit `telegraf` token on vanilla, none on
    the hardened direct-ENTRYPOINT image."""
    cmd = ["telegraf", "config"] if is_vanilla(telegraf_image) else ["config"]
    out = docker_client.containers.run(
        telegraf_image, command=cmd, remove=True,
        name=f"sc-telegraf-test-{time.time_ns()}",
    ).decode()
    assert "[agent]" in out
    assert "outputs" in out


# ---------------------------------------------------------------------------
# Metrics pipeline: inputs.cpu/mem -> outputs.prometheus_client
# ---------------------------------------------------------------------------

def test_prometheus_cpu_mem_metrics(prom_container):
    """cpu + mem metrics exposed in prometheus format on :9273/metrics."""
    _, mapped = prom_container
    body = wait_for_metric(mapped[PROM_PORT], "mem_used_percent")
    assert "cpu_usage_idle" in body
    assert "mem_used_percent" in body
    assert "mem_available" in body
    # prometheus exposition format
    assert "# HELP" in body


def test_metrics_update_over_time(prom_container):
    """The agent keeps gathering: cpu samples change between scrapes."""
    _, mapped = prom_container
    port = mapped[PROM_PORT]
    first = [ln for ln in scrape(port).splitlines()
             if ln.startswith("cpu_usage_")]
    assert first
    time.sleep(2.5)  # > 2 gather intervals (1s)
    second = [ln for ln in scrape(port).splitlines()
              if ln.startswith("cpu_usage_")]
    assert second
    assert first != second, "cpu metrics did not change across 2.5s"


def test_processors_rename_applies(docker_client, telegraf_image):
    """processors.rename rewrites the measurement name end-to-end."""
    config = PROM_CONFIG + """
[[processors.rename]]
  [[processors.rename.replace]]
    measurement = "mem"
    dest = "scmemory"
"""
    with telegraf(docker_client, telegraf_image, config_text=config) as (c, mapped, _):
        body = wait_for_metric(mapped[PROM_PORT], "scmemory_used_percent")
        assert "scmemory_used_percent" in body, "renamed measurement missing"
        assert "\nmem_used_percent" not in body, "original name still present"


def test_config_directory_merge(docker_client, telegraf_image):
    """--config + --config-directory merge: telegraf.d adds inputs.mem."""
    base = """\
[agent]
  interval = "1s"
  flush_interval = "1s"

[[inputs.cpu]]

[[outputs.prometheus_client]]
  listen = ":9273"
"""
    extra_path = write_conf("[[inputs.mem]]\n", suffix=".mem.conf")
    try:
        with telegraf(
            docker_client, telegraf_image, config_text=base,
            command=["--config", "/etc/telegraf/telegraf.conf",
                     "--config-directory", "/etc/telegraf/telegraf.d"],
            volumes={extra_path: {"bind": "/etc/telegraf/telegraf.d/mem.conf",
                                  "mode": "ro"}},
        ) as (c, mapped, _):
            # cpu reports only from its second gather cycle — wait on it, the
            # merged inputs.mem is present from cycle one.
            body = wait_for_metric(mapped[PROM_PORT], "cpu_usage_idle")
            assert "cpu_usage_idle" in body
            assert "mem_used_percent" in body
    finally:
        with contextlib.suppress(OSError):
            os.unlink(extra_path)


# ---------------------------------------------------------------------------
# inputs.http against a local nginx (private network, no host ports on nginx)
# ---------------------------------------------------------------------------

def test_inputs_http_polls_nginx(docker_client, telegraf_image):
    """inputs.http polls JSON from nginx; fields appear as metrics."""
    ns = time.time_ns()
    net = docker_client.networks.create(f"sc-telegraf-testnet-{ns}",
                                        driver="bridge")
    nginx_name = f"sc-telegraf-test-nginx-{ns}"
    # Note: a JSON field literally named "value" is special-cased by the
    # prometheus output (becomes the bare measurement name) — use plain names.
    json_path = write_conf('{"answer": 42, "load": 7.5}\n', suffix=".json")
    nginx = None
    try:
        nginx = docker_client.containers.run(
            NGINX_IMAGE, detach=True, name=nginx_name, network=net.name,
            volumes={json_path: {
                "bind": "/usr/share/nginx/html/data.json", "mode": "ro"}},
        )
        config = f"""\
[agent]
  interval = "1s"
  flush_interval = "1s"

[[inputs.http]]
  urls = ["http://{nginx_name}/data.json"]
  data_format = "json"
  name_override = "scjson"

[[outputs.prometheus_client]]
  listen = ":9273"
"""
        with telegraf(docker_client, telegraf_image, config_text=config,
                      network=net.name) as (c, mapped, _):
            body = wait_for_metric(mapped[PROM_PORT], "scjson_answer")
            answer_lines = [ln for ln in body.splitlines()
                            if ln.startswith("scjson_answer{")]
            assert answer_lines and answer_lines[0].endswith(" 42"), body
            load_lines = [ln for ln in body.splitlines()
                          if ln.startswith("scjson_load{")]
            assert load_lines and load_lines[0].endswith(" 7.5"), body
    finally:
        cleanup(nginx)
        with contextlib.suppress(Exception):
            net.remove()
        with contextlib.suppress(OSError):
            os.unlink(json_path)


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------

def test_config_test_mode(docker_client, telegraf_image):
    """`--test` gathers once, prints line-protocol samples, exits 0."""
    cfg_path = write_conf(PROM_CONFIG)
    try:
        out = docker_client.containers.run(
            telegraf_image, command=["--test"], remove=True,
            name=f"sc-telegraf-test-{time.time_ns()}",
            volumes={cfg_path: {"bind": "/etc/telegraf/telegraf.conf",
                                "mode": "ro"}},
        ).decode()
        assert "> cpu" in out
        assert "> mem" in out
    finally:
        with contextlib.suppress(OSError):
            os.unlink(cfg_path)


def test_bad_config_exits_nonzero(docker_client, telegraf_image):
    """Unparseable config: telegraf exits nonzero."""
    with telegraf(docker_client, telegraf_image,
                  config_text="this is [[[ not valid toml\n",
                  map_ports=()) as (c, _, _):
        rc = wait_for_exit(c, timeout=30)
        assert rc != 0


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------

def test_sigterm_graceful_flush(docker_client, telegraf_image):
    """SIGTERM: flushes cached metrics, stops outputs, exits 0."""
    container, mapped, cfg_path = start_telegraf(
        docker_client, telegraf_image, config_text=PROM_CONFIG)
    try:
        assert wait_for_metric(mapped[PROM_PORT], "cpu_usage_idle")
        container.stop(timeout=20)  # SIGTERM, SIGKILL only after 20s
        container.reload()
        assert container.attrs["State"]["ExitCode"] == 0
        logs = container.logs().decode()
        assert "flushing any cached metrics before shutdown" in logs
    finally:
        cleanup(container)
        if cfg_path:
            with contextlib.suppress(OSError):
                os.unlink(cfg_path)


def test_sighup_hot_reload(docker_client, telegraf_image):
    """SIGHUP reloads the config in place: a new input becomes active."""
    cpu_only = """\
[agent]
  interval = "1s"
  flush_interval = "1s"

[[inputs.cpu]]

[[outputs.prometheus_client]]
  listen = ":9273"
"""
    container, mapped, cfg_path = start_telegraf(
        docker_client, telegraf_image, config_text=cpu_only)
    try:
        port = mapped[PROM_PORT]
        assert wait_for_metric(port, "cpu_usage_idle")
        assert "mem_used_percent" not in scrape(port)

        # Rewrite the bind-mounted file in place (same inode), then SIGHUP.
        with open(cfg_path, "w") as f:
            f.write(PROM_CONFIG)
        container.kill(signal="SIGHUP")

        assert wait_for_log(container, "Reloading Telegraf config"), \
            "no reload log line after SIGHUP"
        body = wait_for_metric(port, "mem_used_percent")
        assert body, "inputs.mem not active after SIGHUP reload"
        container.reload()
        assert container.status == "running"
    finally:
        cleanup(container)
        if cfg_path:
            with contextlib.suppress(OSError):
                os.unlink(cfg_path)


# ---------------------------------------------------------------------------
# Process identity / non-root
# ---------------------------------------------------------------------------

def test_pid1_is_telegraf_nonroot(prom_container, telegraf_image, docker_client):
    """PID 1 is the telegraf agent, running as the expected non-root uid.

    hardened: USER 10001 execs telegraf directly (distroless — no shell).
    vanilla:  root entrypoint drops to telegraf (999) via setpriv.

    Asserted per-variant (no skip). Vanilla (debian bookworm) keeps the
    authoritative `/proc/1/status` read — `id -u` would report the EXEC user,
    not the server's (valkey precedent). Hardened is distroless with no
    cat/grep/shell to exec, so it asserts the declared `Config.User` AND that
    no container process runs as root via the host process table
    (distroless test adaptation: Config.User + docker top).
    """
    container, _ = prom_container
    if is_vanilla(telegraf_image):
        rc, out = container.exec_run(["cat", "/proc/1/comm"])
        assert rc == 0 and out.decode().strip() == "telegraf"
        rc, out = container.exec_run(["grep", "^Uid:", "/proc/1/status"])
        assert rc == 0
        uid = int(out.decode().split()[1])
        assert uid == 999, f"PID1 uid {uid}, expected 999"
    else:
        container.reload()
        assert container.attrs["Config"]["User"] == "10001:10001"
        top = docker_client.api.top(container.id)
        uid_col = top["Titles"].index("UID")
        uids = {row[uid_col] for row in top["Processes"]}
        assert uids and "root" not in uids and "0" not in uids, uids
        # PID 1 is the telegraf agent directly (no shell/entrypoint wrapper).
        cmd_col = top["Titles"].index("CMD")
        cmds = [row[cmd_col] for row in top["Processes"]]
        assert any("telegraf" in c for c in cmds), cmds


def test_healthcheck_policy(docker_client, telegraf_image):
    """HEALTHCHECK policy (TESTING.md Known deltas #3), asserted
    per-variant.

    vanilla:  keeps the process-alive HEALTHCHECK (a bash `/proc/1/comm` probe
              on the official debian base); it reports healthy once the agent
              runs a valid config.
    hardened: defines NONE — the probe was a bash shell command and distroless
              has no shell (healthcheck policy: a shell probe is removed; the
              official image defines none either). Liveness is covered
              functionally: every metrics test proves the agent runs.
    """
    cfg = docker_client.api.inspect_image(telegraf_image)["Config"]
    if is_vanilla(telegraf_image):
        assert cfg.get("Healthcheck"), "vanilla image defines no HEALTHCHECK"
        with telegraf(docker_client, telegraf_image,
                      config_text=PROM_CONFIG) as (c, mapped, _):
            assert wait_for_metric(mapped[PROM_PORT], "cpu_usage_idle")
            # Run the probe directly instead of waiting ~30s for the docker
            # health state machine.
            rc, out = c.exec_run(
                ["bash", "-c", "[ \"$(cat /proc/1/comm)\" = \"telegraf\" ]"])
            assert rc == 0, out.decode()
    else:
        hc = cfg.get("Healthcheck")
        # None, or an explicit disabled probe (["NONE"]) — both mean "none".
        assert not hc or hc.get("Test") in (None, [], ["NONE"]), \
            f"hardened distroless image must define no HEALTHCHECK, got {hc}"
